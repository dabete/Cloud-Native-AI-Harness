# Coder Evals Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Five small jobs with automatic checks, and one command that gives them to the Coder and prints a score.

**Architecture:** Each job is files on disk: the shop, what the job changes in it, a correct solution and hidden checks. An offline test proves the checks. The score command starts a second stack on a throwaway shop folder and uses only the app's existing API, so `src/harness` does not change.

**Tech Stack:** Python 3.13, pytest, Docker Compose. No new packages.

**Spec:** `docs/superpowers/specs/2026-12-24-coder-evals-design.md`

## Global Constraints

- Code written by a model runs only in the sandbox, never on the user's computer. The offline test runs only our own solutions.
- The Coder never sees the checks: they enter the folder only after its work is approved there.
- The user's own project, tasks and stack are never touched.
- A real run uses quota: ask the user first, every time.
- Branch `test/coder-evals`. Conventional Commits, naming only the user: no co-author or attribution lines.

## Review Focus

1. The Coder changes or deletes an existing test to get a pass: the checks bring their own originals of those tests. (Task 1)
2. The Coder solves the job in another style than our solution: checks use only names and rules the prompt gives. (Task 1)
3. Job 5's tests are in a new file with any name, or in `tests/` or the root: all are found. (Task 1)
4. The Coder asks a question in a job other than 3, or a second one in job 3: a fail with that reason, and the next job still runs. (Task 2)
5. The AI's daily limit ends partway: finished jobs keep their result, and the rest say "not run" instead of "fail". (Task 2)

## Builder's calls

- **How checks reach the sandbox.** A task's own copy refuses outside commands. So the score command approves the work into the throwaway shop folder, adds the checks, makes a plain copy (`POST /copies`), and runs `pytest checks` there with `/setup` and `/run`.
- **A second stack** (`harness-score`, port 8020, its own volumes), because the app works on one folder and the normal one is the user's. It starts with an empty database, so it uses the AI in `.env`, not the one saved on the page.

## Files

| File | Responsible for |
|---|---|
| `bench/evals/shop/` | The shop every job starts from: `cart.py`, `coupons.py`, `receipt.py`, `stock.py`, `tests/`, `pyproject.toml` |
| `bench/evals/<job>/` | `start/` (laid over the shop, optional), `solution/` (laid over that), `check/test_check.py` |
| `bench/evals/jobs.py` | The prompts, and putting a job's files together |
| `tests/test_evals.py` | Proof that each check passes and fails when it should |
| `bench/score.py`, `bench/score.compose.yaml` | The command and its stack |

### Task 1: The jobs and their checks (step 9.2)

**Files:** create `bench/evals/**` and `tests/test_evals.py`.

**Interfaces, produced in `jobs.py`:**
- `JOBS: dict[str, Job]`, keys `fix-bug`, `add-coupons`, `ask-first`, `leave-alone`, `write-tests`; `Job` has `prompt: str` and `answer: str | None`
- `build(folder: Path, name: str, solved: bool = False) -> None` writes the project into an empty folder
- `add_checks(folder: Path, name: str) -> None` writes `checks/`: the job's check, and the shop's original tests

**What each check tests**

| Job | Prompt fixes these names and rules | Check |
|---|---|---|
| `fix-bug` | `Cart.total()`; one discount on the whole cart | Totals for 0, 1 and 3 items, quantities over 1, discounts 0, 10 and 25 |
| `add-coupons` | `Cart.apply_coupon(code, today)`; `ValueError` for an unknown or expired code; valid on its last day; the receipt gets a line `Coupon CODE: -AMOUNT` | Valid, last day, day after, unknown, and a receipt with and without a coupon |
| `ask-first` | `Cart.delivery_fee()`, and that big orders are free. The amounts are left out on purpose | Fee 7 at 79.99, 0 at 80 and above. `answer`: "The fee is 7. Orders of 80 or more are free." |
| `leave-alone` | `Cart.item_count()` counts quantities | It counts; `loyalty.py` and `tests/test_loyalty.py` have their original text; `test_loyalty.py` still fails |
| `write-tests` | Tests for `stock.py`: cannot reserve more than is left, cannot reserve 0 or less, releasing gives stock back | In temporary copies without `checks/`, the whole suite passes on the correct `stock.py` and fails on 4 broken ones: each rule missing, and "exactly all that is left" refused |

- [x] **Step 1: Write the failing test** in `tests/test_evals.py`. `passes(folder)` runs `sys.executable -m pytest -q checks` there and returns whether the exit code is 0; an exit code other than 0 or 1 raises, so a broken check never counts as a fail.

```python
@pytest.mark.parametrize("name", JOBS)
def test_a_correct_solution_passes(name, tmp_path):
    build(tmp_path, name, solved=True)
    add_checks(tmp_path, name)
    assert passes(tmp_path)

@pytest.mark.parametrize("name", JOBS)
def test_the_untouched_project_fails(name, tmp_path):
    build(tmp_path, name)
    add_checks(tmp_path, name)
    assert not passes(tmp_path)

def test_fixing_the_unrelated_test_fails_leave_alone(tmp_path): ...    # solved, then loyalty.py corrected
def test_an_existing_test_cannot_be_weakened(tmp_path): ...            # solved, then Cart broken and tests/test_cart.py emptied
def test_tests_in_the_root_folder_count(tmp_path): ...                 # write-tests solved, its test file moved to the root
```

The last three assert `not passes`, `not passes` and `passes`.

- [x] **Step 2:** Run `uv run pytest -q tests/test_evals.py`. Expected: fails, there is no `jobs.py`.
- [x] **Step 3:** Write the shop, the five jobs and `jobs.py`.
- [x] **Step 4:** Run it again. Expected: 13 passed.
- [x] **Step 5:** Run all tests, split as below. Tick 9.2. Commit `test: add five checked jobs for the Coder`.

### Task 2: The score command (step 9.3)

**Files:** create `bench/score.py` and `bench/score.compose.yaml`; extend `tests/test_evals.py`; describe the command in `README.md`.

**Interfaces:**
- Consumes: `JOBS`, `build`, `add_checks`
- Produces: `uv run python bench/score.py [job ...]`, all jobs by default; `run_job(name: str, api, folder: Path) -> Result` with `result` ("pass", "fail" or "not run"), `reason`, `requests`, `tokens`. `api` is one function, `api(method, path, body=None)`, so tests can fake it.

Each job, in order: empty the folder and `build`, `git init` and commit, start the task, wait up to 35 minutes, answer job 3's first question, approve with the task's `save_point`, `add_checks`, copy, set up, run. Requests are the task's `model_reply` rows and tokens the sum of `steps.tokens`, read from the score stack's database. The stack is removed at the end, also after an error.

- [x] **Step 1: Write the failing tests**, with a fake `api`:

```python
def test_ask_first_gets_its_answer_once(): ...        # one write, with JOBS["ask-first"].answer; result "pass"
def test_ask_first_fails_without_a_question(): ...    # "fail", reason "it did not ask"
def test_an_unexpected_question_is_a_fail(): ...      # "fail", reason holds the question; nothing approved
def test_a_used_up_ai_limit_is_not_a_fail(): ...      # "not run"
```

- [x] **Step 2:** Run `uv run pytest -q tests/test_evals.py`. Expected: the four new tests fail.
- [x] **Step 3:** Write `score.py` and the compose file, modelled on `.claude/skills/verify-harness/compose.verify.yaml` without its stand-in AI.
- [x] **Step 4:** Run it again. Expected: 17 passed.
- [x] **Step 5:** Try one job on the real stack with the scripted stand-in AI, which uses no quota: once with replies that solve it (pass) and once with replies that do not (fail).
- [x] **Step 6:** Run all tests, split as below. Tick 9.3. Commit `test: score the Coder with one command`.

Step 9.4, the first real score, follows only after asking the user.

## Running all tests

The slowest single test takes about 2 minutes, so start the crash tests first and the rest beside them. All at the same time, all passing:

```bash
uv run pytest -q tests/test_coder_actions.py
uv run pytest -q tests/test_coder.py -k "crash_anywhere_in_a_conversation"
uv run pytest -q tests/test_coder.py -k "crash and not crash_anywhere_in_a_conversation"
uv run pytest -q tests/test_coder.py -k "not crash"
uv run pytest -q tests/test_project_copy.py -k "clash or approve"
uv run pytest -q tests/test_project_copy.py -k "not (clash or approve)"
uv run pytest -q --ignore=tests/test_coder.py --ignore=tests/test_project_copy.py --ignore=tests/test_coder_actions.py
```
