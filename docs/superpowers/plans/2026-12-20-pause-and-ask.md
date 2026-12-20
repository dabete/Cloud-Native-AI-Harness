# Pause and Ask Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The user can answer the Coder, stop it, continue it, ask for changes, allow packages, approve through a clash and discard, and every one of these survives a crash.

**Architecture:** Waiting is a task status (`waiting`) saved in PostgreSQL, so no worker waits. Every user action is a function in a new `coder_actions.py` that locks the task's row, checks its status, and changes it in that one transaction. The worker carries on from the saved steps as it does after a crash. The loop learns three things: run the question last, stop when asked, and let the toolset end a run by raising `NeedsUser`.

**Tech Stack:** Python 3.13, git, PostgreSQL, FastAPI, uv, pytest. No new packages.

**Spec:** `docs/superpowers/specs/2026-12-20-pause-and-ask-design.md`

## Global Constraints

- Every row in `steps.content` is a valid chat message, step numbers have no gaps, and every tool call gets exactly one result, including calls left unrun by a stop, a crash or a failure.
- A user action checks the status and changes it in one transaction. A repeated or late action is refused with the reason, as HTTP 409.
- Statuses: `pending` and `running` (shown as Working), `waiting` (Needs you), `done` (Ready to review), `failed`, `approved`, `discarded`. Old tasks without a Coder keep `pending/running/done/failed`.
- Writing to the Coder, and Continue, give a full new budget: 25 AI requests, 100,000 tokens, 30 minutes. Answering a question or a package request does not.
- A task fails after 5 crashes in a row; every user action starts the count again.
- Test failures go back at most 2 times, and a cut-off answer once, counted again after each message from the user.
- One message from the user: 1 to 4,000 characters. The Coder's question or package reason: at most 1,000.
- Messages to the AI stay under `MESSAGE_TOKENS` (6,000), keeping the task, everything the user wrote, and the question each answer belongs to.
- Clash marks use the labels `refs/harness/user` and `refs/harness/coder`. Changes still containing such a mark are never approved.
- Every rule from piece 4 for installing packages still applies.
- Tests stay offline: fake AI, fake database, real git on temporary folders.
- Branch `feat/pause-and-ask`. Conventional Commits, naming only the user: no co-author or attribution lines.

## Review Focus

1. The user writes to a task that failed or was reaped halfway through a batch of tools: the history gets a result for every unrun call before the message. (Task 6)
2. Two browser tabs act on one task at once, such as Approve and Write: one wins and the other is refused, never both. (Task 6)
3. The Coder's changes add a package and the user's own files also changed the package list, then a clash: the user is not asked to allow packages they added themselves. (Task 5)
4. The user's words fill the allowance and the Coder then asks a question: a short answer is still accepted, and the message still fits. (Tasks 3 and 6)
5. A stop request arrives while the task is still queued: it pauses at once, without a worker. (Task 6)

## Builder's calls (not in the spec)

- **Total words the user can write to one task:** the task plus all messages and answers may use at most 2/5 of `MESSAGE_TOKENS`, about 7,000 characters on Groq's free tier. Above that, a message is refused with "start a new task". An answer of up to 300 characters is always accepted, so a question can never become a dead end.
- **Writing while a package request waits** counts as refusing it, with those words as the reason.
- **After a clash, packages are installed without asking** only if every entry is already installed or comes from the user's own files.
- **Clashes are told to the Coder** as a user message of kind `clash`, also always kept when shortening.
- `uv sync --frozen` ignores a package that is missing from `uv.lock` (checked: it installed only the old two). After the user allows a change, setup runs without `--frozen`. uv still uses the locked versions for everything else (checked), and a hostile lock still installs nothing (checked). A project with special `[tool.uv]` settings is refused instead, because without `--frozen` uv would look the packages up itself.

## Files

- Create `src/harness/coder_actions.py`: every user action.
- Modify `project_copy.py`, `python_project.py`, `sandbox.py`, `sandbox_service.py`, `sandbox_client.py`, `short_messages.py`, `conversation.py`, `model_client.py`, `database.py`, `coder.py`, `worker.py`, `api.py`, `compose.yaml`, `README.md`.
- Tests: `tests/test_coder_actions.py` is new; otherwise add to the existing files.

---

### Task 1: Copies: approve a chosen save point, clashes as work, discard

**Files:**
- Modify: `src/harness/project_copy.py`
- Test: `tests/test_project_copy.py`

**Interfaces:**
- Produces:

```python
class Clash(CopyError):            # gains: names, user (commit), merged (commit)
    def __init__(self, message: str, names: list[str], user: str, merged: str)
class AlreadyApproved(CopyError)
def approve(project, copies, copy_id, source, base: str | None = None, work: str | None = None) -> list[str]
def changes_between(copies, copy_id, old: str, new: str) -> str     # a diff, never reads live files
def is_ignored(copies, copy_id, name: str) -> bool
def delete_copy(copies, copy_id) -> None                          # no error if already gone
def describe_clash(copies, copy_id, clash: Clash) -> str          # a line per file, for the Coder
```

- [ ] **Step 1: Write the failing tests**

```python
def test_approve_takes_the_save_point_not_the_live_files(project, copies):
    # base=None means refs/harness/base; work is a save point commit
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "a.txt").write_bytes(b"saved\n")
    work = save_point(copies, copy_id, base(copies, copy_id))
    (copies / copy_id / "a.txt").write_bytes(b"not saved\n")
    assert approve(project, copies, copy_id, "here", work=work) == ["a.txt"]
    assert (project / "a.txt").read_bytes() == b"saved\n"

def test_clash_gives_the_merged_work_with_marks(project, copies):
    # the user and the Coder change the same line of a.txt; the Coder deletes b.txt, which the user changed
    with pytest.raises(Clash) as clash:
        approve(project, copies, copy_id, "here", work=work)
    assert clash.value.names == ["a.txt", "b.txt"]
    assert git(copies / copy_id, "show", f"{clash.value.merged}:a.txt") == (
        b"<<<<<<< refs/harness/user\nuser\n=======\ncoder\n>>>>>>> refs/harness/coder\n")
    assert project_unchanged  # the real project's files and .git are as before
    text = describe_clash(copies, copy_id, clash.value)
    assert "a.txt: both versions are in the file, between marks" in text
    assert "b.txt: you deleted it and the user changed it; the user's version is there" in text

def test_marks_are_never_approved(project, copies):
    # work contains a line "<<<<<<< refs/harness/user"
    with pytest.raises(CopyError, match="still has clash marks: a.txt"):
        approve(...)

def test_approving_twice_says_so(project, copies):
    approve(...)
    with pytest.raises(AlreadyApproved):
        approve(...)

def test_changes_between_reads_no_files(project, copies):
    # a file written after the save point is not in the diff
def test_is_ignored(project, copies):           # .gitignore lists *.log: "x.log" True, "x.py" False
def test_delete_copy_twice(project, copies):    # the folder is gone and the second call does nothing
```

- [ ] **Step 2: Run them**

Run: `uv run pytest tests/test_project_copy.py -q`
Expected: FAIL. `approve` has no `work`, and `Clash` has no `merged`.

- [ ] **Step 3: Implement**

- `approve`: `base` defaults to `refs/harness/base`, and `work` defaults to a snapshot of the live copy, as today. Store `user` in `refs/harness/user` and `work` in `refs/harness/coder`, then run `merge-tree` with `refs/harness/user refs/harness/coder` in that order, so the marks carry those labels. On a clash, `merged = commit-tree <tree> -p <user>`.
- Refuse a change whose added lines match `^(<<<<<<<|>>>>>>>) refs/harness/(user|coder)` (`git diff -G`).
- `describe_clash`: name a file "not text" when `git diff --numstat` shows `-`. Name the deleted side from whether the file exists in `user` and in `work`.
- `delete_copy`: check the ID's format, then `shutil.rmtree(..., onexc=_force_delete)` if the folder exists.

- [ ] **Step 4: Run them again**

Run: `uv run pytest tests/test_project_copy.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/harness/project_copy.py tests/test_project_copy.py
git commit -m "feat: approve a save point and hand clashes back as work"
```

### Task 2: Package lists the user can compare, and setup after a change

**Files:**
- Modify: `src/harness/python_project.py`, `src/harness/sandbox.py`, `src/harness/sandbox_service.py`, `src/harness/sandbox_client.py`
- Test: `tests/test_python_project.py` (or the file that tests `clean_package_list` today), `tests/test_sandbox.py`, `tests/test_sandbox_service.py`

**Interfaces:**
- Produces:

```python
class Packages(TypedDict):
    entries: list[str]   # sorted: each requirement, "Python <version>" and "uv.lock <first 12 of its sha256>"
    digest: str          # sha256 of the cleaned files and commands
def package_list(copy: Path) -> Packages                     # raises SandboxError like clean_package_list
def clean_package_list(copy: Path, relock: bool = False)     # relock: leave out --frozen
sandbox_client.set_up(copy_id: str, relock: bool = False)
sandbox_client.remove_packages(copy_id: str) -> None         # stops any command, deletes /envs/<id>; fine if gone
```

- [ ] **Step 1: Write the failing tests**

```python
def test_package_list_names_every_change(tmp_path):
    # pyproject: dependencies ["idna"], extra test ["pytest"], dev group ["ruff"], .python-version 3.12, a uv.lock
    found = package_list(tmp_path)
    assert found["entries"] == ["Python 3.12", "idna", "pytest", "ruff", f"uv.lock {sha[:12]}"]
    # editing only uv.lock changes the entries and the digest; reordering the toml does not change the digest

def test_relock_drops_frozen(tmp_path):
    assert "--frozen" in clean_package_list(tmp_path)[1][0]
    assert "--frozen" not in clean_package_list(tmp_path, relock=True)[1][0]

def test_relock_refuses_special_settings(tmp_path):
    # [tool.uv] sources plus a uv.lock
    with pytest.raises(SandboxError, match="run 'uv lock' yourself"):
        clean_package_list(tmp_path, relock=True)

def test_service_passes_relock_and_removes_packages(...):
    # POST /setup {"copy_id", "relock": true} reaches set_up(copy_id, relock=True)
    # POST /remove-packages deletes /envs/<id> after stopping its container; a second call is fine
```

- [ ] **Step 2: Run them**

Run: `uv run pytest tests/test_python_project.py tests/test_sandbox.py tests/test_sandbox_service.py -q`
Expected: FAIL. `package_list` does not exist.

- [ ] **Step 3: Implement**

- `package_list`: build it from what `clean_package_list` returns, so it lists exactly what will be installed. Requirements files give their kept lines. The cleaned pyproject gives dependencies, the extras in `TEST_EXTRAS` and the `dev` group.
- `remove_packages`: in `sandbox.py`, take `_starting`, check only the ID's format (the copy may already be deleted), call `_remove_old`, then `shutil.rmtree(ENVS / copy_id, ignore_errors=True)`.

- [ ] **Step 4: Run them again**

Run: `uv run pytest tests/test_python_project.py tests/test_sandbox.py tests/test_sandbox_service.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/harness tests
git commit -m "feat: compare package lists and set up again after a change"
```

### Task 3: Shortening keeps the user's words

**Files:**
- Modify: `src/harness/short_messages.py`
- Test: `tests/test_short_messages.py`

**Interfaces:**
- Produces:

```python
def fit(messages: list[dict], limit: int, kept: frozenset[int] = frozenset()) -> list[dict]
# kept: indexes of user messages and tool results that must stay word for word. A kept tool result
# keeps its assistant message, cut down to that one call.
def kept_size(messages: list[dict], kept: frozenset[int]) -> int   # tokens of the kept messages and their calls
```

- [ ] **Step 1: Write the failing tests**

```python
def test_users_words_survive_any_length(...):
    # 30 exchanges with 3,000-character results; a user message at index 9; an ask_user call answered at index 15
    sent = fit(messages, 6000, kept=frozenset({9, 15}))
    check_valid(sent)                              # the existing helper: every call has its result
    assert messages[9] in sent and messages[15] in sent
    asked = next(m for m in sent if any(c["id"] == messages[15]["tool_call_id"] for c in m.get("tool_calls") or []))
    assert [c["id"] for c in asked["tool_calls"]] == [messages[15]["tool_call_id"]]
    assert tokens(sent) <= 6000

def test_full_allowance_still_fits():
    # the user's words use 2/5 of 6,000 tokens; with the Coder's schemas and instructions the newest result
    # still arrives with at least 300 characters
```

- [ ] **Step 2: Run them**

Run: `uv run pytest tests/test_short_messages.py -q`
Expected: FAIL. `fit` has no `kept`.

- [ ] **Step 3: Implement**

Skip kept messages when replacing results and when shortening arguments. When an exchange is dropped, keep its kept messages. A kept tool result brings back its assistant message with only that call and no `reasoning`.

- [ ] **Step 4: Run them again**

Run: `uv run pytest tests/test_short_messages.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/harness/short_messages.py tests/test_short_messages.py
git commit -m "feat: never leave out what the user wrote"
```

### Task 4: Database and loop: waiting, stopping, ordered questions

**Files:**
- Modify: `src/harness/database.py`, `src/harness/conversation.py`, `src/harness/model_client.py`
- Test: `tests/test_agent_loop.py`, `tests/test_model_client.py`

**Interfaces:**
- Produces, in `database.py`:

```python
# new columns, IF NOT EXISTS: coder_tasks.ask jsonb, stop boolean NOT NULL DEFAULT false, base text,
# packages jsonb, since_step integer NOT NULL DEFAULT 0, crashes_from integer NOT NULL DEFAULT 0;
# steps.finish_reason text. Once, at startup: done Coder tasks with outcome 'out of budget' or
# 'AI limit reached' become waiting with ask {"kind": "paused", "reason": outcome}.
class LockedTask:          # rows locked FOR UPDATE until the with-block ends; a raise rolls everything back
    task_id: int; status: str; prompt: str; copy_id: str; ask: dict | None; stop: bool; base: str | None
    before: dict | None; after: dict | None; packages: dict | None; pickups: int; crashes_from: int
    kinds: list[str]       # every step's kind, in order
    messages: list[dict]   # every step's content, in order
    save_point: str | None # the last one
    def add_step(self, kind: str, content: dict, save_point: str | None = None) -> None
    def change(self, **columns) -> None   # status, reason (tasks); ask, stop, base, before, after, outcome,
                                           # packages, since_step, crashes_from (coder_tasks). None is NULL.
@contextmanager
def locked_task(task_id: int, pickup: int | None = None) -> Iterator[LockedTask]
    # raises UnknownTask if there is no Coder task with that ID, LostTask if the pickup is not the latest
def add_step(..., finish_reason: str | None = None)   # new keyword
def spent(task_id)        # now counts only steps after coder_tasks.since_step (0 for old tasks)
def stop_requested(task_id) -> bool
def last_finish_reason(task_id) -> str | None
def step_kinds(task_id) -> list[str]
```

- Produces, in `conversation.py`:

```python
class NeedsUser(Exception):          # args[0]: the ask to save, e.g. {"kind": "question", ...}
class BasicTools:
    def in_order(self, calls: list[dict]) -> list[dict]   # default: as given
    def stopped(self) -> bool                             # default: False
    def review(self, messages) -> tuple[str, str] | None  # was str | None: (step kind, text)
STOPPED = "Not run: the user stopped the task"
# run_task returns "stopped" | "out of budget" | "answered"; NeedsUser passes through to the caller
```

- [ ] **Step 1: Write the failing tests**

```python
def test_question_runs_after_the_other_tools(tmp_path, saved_steps):
    # a toolset whose in_order moves ask_user last and whose execute raises NeedsUser for it
    with pytest.raises(NeedsUser):
        run_task(messages, client, make_budget(), logger, 1, toolset=asking)
    assert [m["name"] for m in tool_results(messages)] == ["add", "add"]   # ask_user has no result yet

def test_stop_between_tools(tmp_path, saved_steps):
    # stopped() turns True after the first of three tools
    assert run_task(...) == "stopped"
    assert [m["content"] for m in tool_results(messages)][1:] == [STOPPED, STOPPED]

def test_stop_before_asking_the_ai(tmp_path, saved_steps):   # no AI request is made
def test_review_kind_is_saved(tmp_path, saved_steps):        # ("cut_off", "...") is saved with kind "cut_off"
def test_finish_reason_is_saved(tmp_path, saved_steps):      # add_step got finish_reason="length"
def test_reply_with_nothing_gets_empty_content():            # in test_model_client: content "" when no tool calls
```

Update the `saved_steps` fixture for `add_step(finish_reason=...)`, as the project instructions file says.

- [ ] **Step 2: Run them**

Run: `uv run pytest tests/test_agent_loop.py tests/test_model_client.py -q`
Expected: FAIL. `NeedsUser` does not exist.

- [ ] **Step 3: Implement**

- In `run_task`, check `toolset.stopped()` before each AI request and before each tool. Once it is true, every remaining call in the batch gets `STOPPED`, and the loop returns `"stopped"`.
- Take each batch through `toolset.in_order`.
- Write `locked_task` with one connection and `SELECT ... FOR UPDATE` on both rows. `add_step` numbers from `len(kinds) + 1`. When `pickup` is given, `_check_still_ours` runs first.

- [ ] **Step 4: Run them again**

Run: `uv run pytest -q`
Expected: PASS. Old tasks behave as before.

- [ ] **Step 5: Commit**

```bash
git add src/harness tests
git commit -m "feat: let the loop wait for the user and stop when asked"
```

### Task 5: The Coder asks, pauses and installs what was allowed

**Files:**
- Modify: `src/harness/coder.py`, `src/harness/worker.py`
- Test: `tests/test_coder.py`, `tests/test_agent_loop.py`

**Interfaces:**
- Consumes: Tasks 1-4.
- Produces:

```python
# CoderTools.schemas gains:
_schema("ask_user", "Ask the user one question and wait for the answer", question="At most 1,000 characters")
_schema("ask_for_packages", "Ask the user to allow the packages you added to the project's list",
        reason="Why they are needed, at most 1,000 characters")
# asks saved in coder_tasks.ask:
#   {"kind": "question", "call_id", "question"}
#   {"kind": "packages", "call_id", "reason", "added": [...], "removed": [...], "digest", "relock": bool}
#   {"kind": "paused", "reason": "You stopped it" | "out of budget" | "AI limit reached"}
#   a packages ask gains "allowed": true when the user allows it (Task 6)
# coder_tasks.packages: {"entries", "digest", "original", "ready": bool}: what is installed
def run_coder_task(task_id, prompt, pickup, client, logger) -> None   # same signature
```

- [ ] **Step 1: Write the failing tests**

Extend `World` in `tests/test_coder.py`:
- `locked_task` is faked over its own state, committing only at the end of the with-block, with a crash point before and after the commit.
- `World.finish(actions=[...])` runs the worker. Whenever the status is `waiting`, it applies the next scripted user action (a function taking the world), then runs the worker again, until the status is `done`.

```python
def test_question_waits_and_the_answer_continues(world):
    # script: edit app.py and ask_user in one reply; then "Done"
    result = world(script).finish(actions=[answer("Percentage")])
    assert result.messages[2] == {"role": "tool", "tool_call_id": "2", "name": "ask_user", "content": "Percentage"}
    assert w.requests_while_waiting == 0 and result.files["app.py"] == b"return a * b\r\n"

def test_second_question_in_one_reply_is_refused(world):
    # its result: "Error: Ask one question at a time..."; the first is the one saved in ask
def test_stop_pauses_with_the_work_so_far(world):
    # stop is requested after the first tool; ask == {"kind": "paused", "reason": "You stopped it"}, after is set
def test_out_of_budget_and_ai_limit_pause(world):                 # replaces test_unfinished_endings_keep_the_work
def test_cut_off_answer_goes_back_once(world):                     # finish_reason "length" twice: one "cut_off" step
def test_feedback_counts_again_after_the_user_writes(world):       # 2 test_feedback, a user_message, 2 more
def test_six_answers_do_not_fail_the_task(world):                  # crashes_from moves with each action
def test_writing_an_ignored_file_says_so(world):                   # "Wrote x.log. Git ignores this file, so..."
def test_packages_are_asked_for_and_installed(world):
    # the Coder adds "six" and calls ask_for_packages: ask has added ["six"]; after allow, setup runs with
    # relock=True and the tool result is the setup's output; packages.entries now include six
def test_list_changed_after_allowing_is_refused(world)
def test_failed_install_can_be_undone_without_asking(world):
    # setup fails; the Coder puts the list back and asks again: setup runs at once, nothing reaches the user
def test_after_a_clash_the_first_test_run_is_redone_on_the_users_files(world)
def test_after_a_clash_users_own_packages_install_without_asking(world)   # Review Focus 3
```

The existing crash-at-every-point test gains a second script, run with `actions`, that asks a question, gets stopped, is continued, asks for a package and finishes. Every crash point gives the same result as no crash.

- [ ] **Step 2: Run them**

Run: `uv run pytest tests/test_coder.py -q`
Expected: FAIL. There is no `ask_user` tool.

- [ ] **Step 3: Implement**

- `in_order` moves the first ask last, and any other ask just before it. `execute` gives a later ask the error, and raises `NeedsUser` for the first one. `stopped()` reads `db.stop_requested`.
- `review` returns `("cut_off", ...)` when `db.last_finish_reason` is `"length"` and no `cut_off` step follows the last user step. It returns `("test_feedback", ...)` as today, counting from the `db.step_kinds` after the last `user_message` or `user_answer`.
- `messages_to_send` passes `kept`: steps of kind `user_message`, `user_answer` or `clash`, shifted by the two leading messages.
- `run_coder_task` ends in one `locked_task(task_id, pickup)`:
  - finished: `status="done"`
  - `NeedsUser`: `status="waiting"` and `ask`
  - stopped, out of budget or AI limit reached: `check()` first, then `status="waiting"` and a paused `ask`
  - always `stop=False`
- At the start of a run, an allowed packages ask runs first. Check the digest, call `set_up(copy_id, relock=...)`, then in one `locked_task`: add the `user_answer` step, `ask=None`, and `packages`.
- The first test run, when `before` is None, puts the base in place, sets up only when allowed (the rule in Builder's calls), runs the tests, then restores `latest`.
- `worker.py`: count crashes as `pickup - crashes_from` for Coder tasks.

- [ ] **Step 4: Run them again**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/harness tests
git commit -m "feat: the Coder asks, pauses and asks for packages"
```

### Task 6: User actions and the API

**Files:**
- Create: `src/harness/coder_actions.py`
- Modify: `src/harness/api.py`, `compose.yaml`
- Test: `tests/test_coder_actions.py`, `tests/test_api.py`

**Interfaces:**
- Consumes: `locked_task`, `approve`/`Clash`/`describe_clash`/`changes_between`/`delete_copy`, `package_list`, `remove_packages`, `kept_size`.
- Produces:

```python
class NotNow(Exception)    # message for the user; the API answers 409
def write(task_id: int, text: str) -> None
def stop(task_id: int) -> None
def carry_on(task_id: int) -> None                       # "Continue"
def answer_packages(task_id: int, allow: bool, reason: str = "") -> None
def approve_task(task_id: int) -> dict                   # {"changed": [...], "note": str | None} or a clash: {"clash": [...]}
def discard(task_id: int) -> None
def state(status: str) -> str        # "working", "needs you", "ready to review", "failed", "approved", "discarded"
```

| Action | Allowed when | What it does in the transaction |
|---|---|---|
| write | waiting, done, failed | Every unanswered call of the last reply gets "Not run: the task was stopped". A question gets the text as its `user_answer`. A package request gets "The user did not allow the packages: <text>". Otherwise a `user_message`, plus a new budget. Then `pending`, `ask/after/outcome/reason=None`, `crashes_from=pickups`. |
| stop | pending: `waiting` with a paused ask at once; running: `stop=True` | |
| carry_on | waiting with a paused ask, or failed | `pending`, a new budget, `crashes_from=pickups` |
| answer_packages | waiting with a packages ask | allow: check that `package_list` still gives the digest, then `ask.allowed=True` and `pending`. Refuse: a `user_answer` with the reason, then `pending`. |
| approve_task | done, or waiting with a paused ask | `approve(base=task.base, work=task.save_point)`, then `approved` and `remove_packages`. `AlreadyApproved` still marks it approved. On `Clash`: a `clash` step with `save_point=merged`, `base=user`, `before=None`, then `pending`. The note says "Run uv lock" when the project has a `uv.lock` and the packages changed. |
| discard | waiting, done, failed | `remove_packages`, `delete_copy`, then `discarded` |

New budget: `since_step = len(kinds)`. A message is refused with "start a new task" when `kept_size` plus it is over `MESSAGE_TOKENS * 2 // 5`, unless it answers a question in at most 300 characters.

API, all answering 409 with the reason from `NotNow`:
- `POST /coder-tasks/{id}/write?text=`, `/stop`, `/continue`, `/packages?allow=&reason=`, `/approve`, `/discard`
- `GET /coder-tasks` (needs you first, then ready, failed, working, the rest; newest first)
- `GET /coder-tasks/{id}/changes` (`changes_between(base, last save point)`)
- `GET /coder-tasks/{id}` gains `state`, `ask`, and `can`, the list of allowed actions.
- The `/copies/{id}/approve`, `/setup` and `/run` endpoints refuse a copy that belongs to a task.
- `POST /coder-tasks` limits `prompt` to 4,000 characters.
- `compose.yaml`: the api gets `AI_MESSAGE_TOKENS: ${AI_MESSAGE_TOKENS:-6000}`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("status, ask", ALL_STATES)
def test_every_action_in_every_state(fake_task, action, status, ask):
    # allowed per the table, or NotNow and nothing changed
def test_second_click_is_refused(fake_task)                    # approve twice; write twice while pending
def test_write_after_a_half_done_batch_answers_every_call(fake_task)   # Review Focus 1
def test_two_tabs_one_wins(...)        # two threads approve and write through a fake lock: exactly one succeeds
def test_stop_while_queued_pauses_at_once(fake_task)           # Review Focus 5
def test_words_allowance(fake_task)    # over the allowance: refused; a 300-character answer: accepted (Review Focus 4)
def test_allow_refused_if_the_list_changed(fake_task)
def test_clash_is_saved_as_one_change(fake_task)               # a crash before the commit leaves it as it was
def test_api_routes(client)            # each route calls its action; NotNow gives 409 with its text
```

- [ ] **Step 2: Run them**

Run: `uv run pytest tests/test_coder_actions.py tests/test_api.py -q`
Expected: FAIL. `coder_actions` does not exist.

- [ ] **Step 3: Implement `coder_actions.py` and the routes**, following the table.

- [ ] **Step 4: Run them again**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/harness tests compose.yaml
git commit -m "feat: answer, stop, continue, approve and discard Coder tasks"
```

### Task 7: Instructions, README and a trial

**Files:**
- Modify: `src/harness/coder.py` (`INSTRUCTIONS`), `README.md`, the spec's status, `docs/superpowers/plans/roadmap.md`

- [ ] **Step 1: Update `INSTRUCTIONS`.** Replace the line "Commands have no internet and you cannot install packages..." with "Commands have no internet." Then add the spec's three lines. Run `uv run pytest -q`. Expected: PASS (`test_coder_is_told_what_already_failed` still passes).

- [ ] **Step 2: README.** Add the states, the actions, the words allowance, and the reminder to run `uv lock`.

- [ ] **Step 3: Scripted trial in Docker** (0 Groq requests), with the scripted AI from piece 5:
  - a question answered
  - a stop during a command
  - Continue
  - a refused package, then an allowed one
  - a change asked for after "ready to review"
  - a clash: approve after editing the same line in the practice project
  - discard
  - `docker compose restart` while a question waits, then the answer still continues it

Expected: every step shows the right state, and the copy and packages of the discarded task are gone.

- [ ] **Step 4: Ask the user, then run one real task** that should make it ask, with `openai/gpt-oss-120b`. About 15 requests, at most 25.

- [ ] **Step 5: Record what the trial showed** under "Learned" in the spec, then commit:

```bash
git add README.md docs src/harness/coder.py
git commit -m "docs: record what the pause and ask trial showed"
```

## Self-review

- Spec coverage: the states and actions are in Task 6, asking and pausing in Tasks 4 and 5, the user's words in Tasks 3 and 6, packages in Tasks 2 and 5, clashes in Tasks 1, 5 and 6, discard in Tasks 2 and 6, the leftovers from piece 5 in Tasks 4 and 5, and the instructions in Task 7.
- Names checked across tasks: `locked_task`, `NeedsUser`, `Clash.merged`, `package_list`, `kept`, the step kinds `user_message`, `user_answer`, `clash`, `cut_off` and `test_feedback`, and the asks' `kind` values.
