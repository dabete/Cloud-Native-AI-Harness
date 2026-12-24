# AI Settings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Choose, test and change the AI on the page, without editing `.env`.

**Architecture:** One database row holds the settings. `ai_settings.py` holds every rule about them as plain functions, `ai_test.py` tries an AI, and the API and page sit on top. Workers bring in an edited `.env` when they start, and read the row each time they pick up a task.

**Tech Stack:** Python 3.13, FastAPI, the `openai` library, PostgreSQL, React and TypeScript. No new packages.

**Spec:** `docs/superpowers/specs/2026-12-24-ai-settings-design.md`

## Global Constraints

- A key is never sent to an address it was not saved or typed for.
- No response, error, log line or saved step holds the key. No refusal repeats what the user typed.
- What the user types travels in the request's body, never in the address.
- Message size: 6,000 by default, from 4,000 to 1,000,000. At 3,000 the longest task (4,000 characters) no longer fits beside the tools.
- `steps` rules in `CLAUDE.md` stay as they are: this piece adds no steps and changes no `content`.
- Python tests stay offline: no real internet, Docker, database or AI.
- Branch `feat/ai-settings`. Conventional Commits, naming only the user: no co-author or attribution lines.

## Review Focus

1. The user types `http://localhost:11434/v1` for Ollama: inside Docker that is the app itself, so Test says to use `host.docker.internal`. (Task 4)
2. The user leaves out `/v1`, so a web page or a 404 answers: Test says what is wrong instead of crashing. (Task 4)
3. The user clicks Save after changing only the model: the saved key stays, and is not replaced by an empty one. (Task 1)
4. A worker crashes and restarts after the user changed the AI on the page: `.env` does not win again. (Task 1)
5. The Settings page is open in two tabs, and one is out of date about the address: its empty key is refused if the address differs from the saved one. (Task 1)

## Decided by the user: the token budget

A task pauses after 25 AI requests, 100,000 tokens or 30 minutes. The token limit was chosen for messages of 6,000; with messages of 50,000 a task would pause after about 2 full requests. So the token limit grows with the message size, and never falls below 100,000. At 50,000 it is 833,333. The 25 requests and 30 minutes stay. A paid AI can then cost more for each task. (Chosen on 2026-12-24, over keeping it at 100,000.)

## Builder's calls (not in the spec)

- The settings are shown a moment late on the very first start, because a worker brings in `.env`. Opening the page again shows them.
- An incomplete `.env` is reported until the user saves on the page or `.env` changes.
- "Two workers start at once" is tested offline on the rule (the second sees no change) and by hand on the real stack, where three workers always start together. The offline tests have no database to lock.
- A key shorter than 8 characters is hidden only where it appears whole. Local AIs often take a dummy key such as `ollama`.

## Running all tests

These four at the same time, all passing:

```bash
uv run pytest -q tests/test_coder.py
uv run pytest -q tests/test_project_copy.py tests/test_coder_actions.py
uv run pytest -q --ignore=tests/test_coder.py --ignore=tests/test_project_copy.py --ignore=tests/test_coder_actions.py
npm test --prefix web && npm run build --prefix web
```

## Files

| File | Responsible for |
|---|---|
| `src/harness/ai_settings.py` (new) | The rules: reading `.env`, which change wins, what may be saved, what may be shown |
| `src/harness/ai_test.py` (new) | Trying an AI and saying in plain words what happened |
| `src/harness/database.py` | The `ai_settings` table |
| `src/harness/model_client.py` | Talking to the AI, and hiding the key in its errors. Loses `ai_settings` and `client_from_env` |
| `src/harness/worker.py`, `coder.py`, `coder_actions.py`, `conversation.py` | Using the saved settings |
| `src/harness/api.py` | The three actions, and refusing tasks when no AI is set up |
| `web/src/settings.ts`, `Settings.tsx` (new) | The form's logic, and the screen |

---

### Task 1: The rules

**Files:**
- Create: `src/harness/ai_settings.py`, `tests/test_ai_settings.py`

**Interfaces:**
- Produces:

```python
DEFAULT_MESSAGE_TOKENS, FEWEST, MOST = 6_000, 4_000, 1_000_000

class SettingsError(Exception):
    """The message is shown to the user, and never repeats what they typed."""

@dataclass(frozen=True)
class AISettings:
    address: str
    key: str = field(repr=False)  # "" when the AI needs none
    model: str
    message_tokens: int = DEFAULT_MESSAGE_TOKENS

def from_env(env: Mapping[str, str]) -> AISettings | None     # None: .env has no AI settings
def bring_in(row: dict, env: Mapping[str, str]) -> None       # changes row
def saved(row: dict) -> AISettings | None                     # None: no AI set up
def choose(row: dict, address: str, key: str, no_key: bool, model: str, message_tokens: int) -> AISettings
def save(row: dict, settings: AISettings) -> None             # changes row
def record_test(row: dict, settings: AISettings, result: dict) -> None  # changes row
def view(row: dict) -> dict
```

`row` is a dict with exactly these names, all `None` at first: `address`, `key`, `model`, `message_tokens`, `env_hash`, `env_problem`, `tested`.

- [ ] **Step 1: Write the failing tests**

Move the four `ai_settings` tests from `tests/test_model_client.py` here, changed to `from_env` and `AISettings`. Task 2 removes the old function and tests. A missing key is now `""`, and `{}` gives `None`. Add:

```python
EMPTY = dict.fromkeys(("address", "key", "model", "message_tokens", "env_hash", "env_problem", "tested"))
GROQ = {"GROQ_API_KEY": "groq-secret-1"}
OLLAMA = AISettings("http://host.docker.internal:11434/v1", "", "qwen", 8_000)

def test_message_size_in_env():
    assert from_env({**GROQ, "AI_MESSAGE_TOKENS": "9000"}).message_tokens == 9000
    for bad in ("many", "3999", "1000001"):
        with pytest.raises(SettingsError, match="AI_MESSAGE_TOKENS"):
            from_env({**GROQ, "AI_MESSAGE_TOKENS": bad})

def test_latest_change_wins():
    row = dict(EMPTY)
    bring_in(row, GROQ)
    assert saved(row).key == "groq-secret-1"
    save(row, OLLAMA)
    bring_in(row, GROQ)                      # a restart, .env as before
    assert saved(row) == OLLAMA
    bring_in(row, {"GROQ_API_KEY": "groq-secret-2"})   # .env was edited
    assert saved(row) == AISettings(GROQ_BASE_URL, "groq-secret-2", GROQ_MODEL, 6_000)  # all four, never mixed

def test_env_without_ai_settings_changes_nothing():
    row = dict(EMPTY)
    save(row, OLLAMA)
    bring_in(row, GROQ)
    save(row, OLLAMA)
    bring_in(row, {})                        # the lines were removed
    assert saved(row) == OLLAMA
    bring_in(row, GROQ)                      # and put back: that is an edit
    assert saved(row).address == GROQ_BASE_URL

def test_incomplete_env_is_reported_and_changes_nothing():
    row = dict(EMPTY)
    save(row, OLLAMA)
    bring_in(row, {"AI_BASE_URL": "http://other/v1"})
    assert saved(row) == OLLAMA and "AI_MODEL" in view(row)["problem"]
    save(row, OLLAMA)
    assert view(row)["problem"] is None

def test_saved_key_stays_only_with_its_address():
    row = dict(EMPTY)
    save(row, AISettings("https://a.example/v1", "secret-of-a", "m1"))
    assert choose(row, "https://a.example/v1/", "", False, "m2", 6000).key == "secret-of-a"  # a last / does not matter
    with pytest.raises(SettingsError, match="key"):
        choose(row, "https://b.example/v1", "", False, "m1", 6000)
    assert choose(row, "https://b.example/v1", "", True, "m1", 6000).key == ""
    assert choose(row, "https://a.example/v1", "", True, "m1", 6000).key == ""

@pytest.mark.parametrize("change", [
    {"address": "a.example/v1"}, {"address": "ftp://a.example"}, {"address": "https://me:pw@a.example/v1"},
    {"address": "https://a.example/v1?key=x"}, {"address": "https://"}, {"key": "two words"}, {"key": "schlüssel"},
    {"key": "x" * 4001}, {"key": "typed-secret", "no_key": True}, {"model": " "}, {"model": "m" * 201},
    {"message_tokens": 3999}, {"message_tokens": 1_000_001}])
def test_bad_settings_are_refused_without_repeating_them(change):
    typed = {"address": "https://a.example/v1", "key": "typed-secret", "no_key": False, "model": "m",
             "message_tokens": 6000, **change}
    with pytest.raises(SettingsError) as refused:
        choose(dict(EMPTY), **typed)
    assert "typed-secret" not in str(refused.value) and "pw" not in str(refused.value)

def test_view_never_holds_the_key():
    row = dict(EMPTY)
    assert view(row)["set_up"] is False
    save(row, AISettings("https://a.example/v1", "secret-of-a", "m"))
    assert view(row) == {"set_up": True, "address": "https://a.example/v1", "model": "m", "message_tokens": 6000,
                         "has_key": True, "tested": None, "problem": None}
    assert "secret-of-a" not in repr(saved(row))

def test_test_result_belongs_to_what_was_tested():
    row, a = dict(EMPTY), AISettings("https://a.example/v1", "secret-of-a", "m")
    record_test(row, a, {"works": True, "text": "Works"})      # tested first, saved afterwards
    save(row, a)
    assert view(row)["tested"]["works"] is True and view(row)["tested"]["at"]
    save(row, replace(a, message_tokens=9000))
    assert view(row)["tested"]["works"] is True                # the size is not part of the test
    save(row, replace(a, key="another-secret"))
    assert view(row)["tested"] is None
```

- [ ] **Step 2: Run them**

Run: `uv run pytest -q tests/test_ai_settings.py`
Expected: FAIL, no module `harness.ai_settings`

- [ ] **Step 3: Implement the module**

- `GROQ_BASE_URL` and `GROQ_MODEL` move here. `from_env` keeps today's rules and messages, raises `SettingsError`, and counts `""` as missing. The five names are `AI_BASE_URL`, `AI_API_KEY`, `AI_MODEL`, `GROQ_API_KEY`, `AI_MESSAGE_TOKENS`.
- `env_hash` is SHA-256 of the JSON of those five values. `bring_in` does nothing when it is unchanged. Otherwise it always stores the new hash, then saves the settings, or stores the error's text in `env_problem`, or clears `env_problem` when there are none.
- `save` drops a `/` at the end of the address and clears `env_problem`.
- `tested` is the result plus `at` (ISO time, UTC) and `hash`, SHA-256 of the JSON of `[address, key, model]`. `view` compares the hash and leaves it out.
- An address needs `http` or `https` and a host, and no user name, password, `?` or `#`. A key is up to 4,000 visible ASCII characters without spaces.
- Refusal for a new address: `This is a new address, so type its key again, or tick "This AI needs no key".`

- [ ] **Step 4: Run them again**

Run: `uv run pytest -q tests/test_ai_settings.py`
Expected: PASS

- [ ] **Step 5: Commit** as `feat: decide which AI settings win`

### Task 2: Save them, and use them for each task

**Files:**
- Modify: `src/harness/database.py`, `worker.py`, `coder.py`, `coder_actions.py`, `conversation.py`, `model_client.py`, `compose.yaml`
- Test: `tests/test_agent_loop.py`, `test_coder.py`, `test_coder_actions.py`, `test_short_messages.py`, `test_model_client.py`

**Interfaces:**
- Consumes: Task 1.
- Produces:

```python
# database.py
def read_ai_settings() -> dict                 # the row
@contextmanager
def locked_ai_settings() -> Iterator[dict]     # the row, locked; what is changed in it is saved at the end

# coder.py
def budget_for(message_tokens: int) -> Config
def run_coder_task(task_id, prompt, pickup, client, logger, message_tokens: int) -> None
# CoderTools.__init__ gets message_tokens: int before `kept`

# worker.py
def next_task() -> tuple | None                # (task, AISettings)
def run_claimed(task, client, budget, logger, durable, message_tokens: int)
```

- [ ] **Step 1: Write the failing tests**

```python
# test_agent_loop.py
def test_no_task_is_taken_without_an_ai(monkeypatch):
    monkeypatch.setattr(worker, "read_ai_settings", lambda: dict(EMPTY))
    monkeypatch.setattr(worker, "claim_task", lambda: pytest.fail("it took a task"))
    assert worker.next_task() is None

def test_each_task_gets_the_settings_of_the_moment_it_is_taken(monkeypatch):
    # claim_task changes the row, as a user saving at that moment would
    row = {**EMPTY, "address": "http://old/v1", "key": "", "model": "old", "message_tokens": 6000}
    monkeypatch.setattr(worker, "read_ai_settings", lambda: dict(row))
    monkeypatch.setattr(worker, "claim_task", lambda: row.update(model="new") or (1, "x", 1))
    task, settings = worker.next_task()
    assert task == (1, "x", 1) and settings.model == "new"

# test_coder.py
def test_token_budget_grows_with_the_message_size():
    assert [coder.budget_for(size).max_tokens for size in (4_000, 6_000, 50_000)] == [100_000, 100_000, 833_333]
    assert coder.budget_for(50_000).max_llm_calls == 25

def test_message_size_limits_what_is_sent(world):
    # the script reads one file of 20,000 characters, then answers. Run it with world.message_tokens = 4_000 and 12_000
    # assert tokens(world.requests[-1]) + tokens(schemas) <= the size, and that the larger size sends more
```

Change the helpers: `World.work` passes `self.message_tokens` (6,000 by default), `run_claimed` in `test_agent_loop.py` passes `message_tokens=6000`, and `test_coder_tasks_go_to_the_coder` expects it as the last argument. In `test_coder_actions.py`, the `user` fixture fakes `read_ai_settings`, and `test_words_allowance` sets its `message_tokens` to 3000. In `test_short_messages.py`, run `test_full_allowance_still_fits` for 4,000 and 6,000 with the texts scaled to the size.

- [ ] **Step 2: Run them**

Run: `uv run pytest -q tests/test_agent_loop.py tests/test_coder.py tests/test_coder_actions.py tests/test_short_messages.py`
Expected: FAIL, `next_task` and `budget_for` do not exist

- [ ] **Step 3: Implement**

- Table `ai_settings`: `id integer PRIMARY KEY DEFAULT 1 CHECK (id = 1)`, text columns `address`, `key`, `model`, `env_hash`, `env_problem`, `message_tokens integer`, `tested jsonb`. `create_tables` also inserts row 1 with `ON CONFLICT DO NOTHING`. `locked_ai_settings` uses `SELECT ... FOR UPDATE`.
- `worker.main`: after `create_tables()`, `with locked_ai_settings() as row: bring_in(row, os.environ)`. It prints `env_problem` if there is one. The loop makes a new `OpenAICompatibleClient` for each task from `next_task()`, which checks for an AI before claiming and reads the settings again after.
- `OpenAICompatibleClient(settings.address, settings.key or "not-needed", settings.model)`.
- `budget_for`: `replace(LIMITS, max_tokens=max(LIMITS.max_tokens, LIMITS.max_tokens * message_tokens // DEFAULT_MESSAGE_TOKENS))`.
- `MESSAGE_TOKENS` disappears from `coder.py`. `coder_actions.write` reads the saved size, or 6,000 when no AI is set up.
- `conversation.main` brings in `.env` like the worker, and stops with a message if no AI is set up.
- `compose.yaml`: remove `AI_MESSAGE_TOKENS` from `api`. Remove `ai_settings`, `client_from_env` and their tests from `model_client.py`.

- [ ] **Step 4: Check nothing still uses the old way**

Run: `grep -rnE "client_from_env|[^_]MESSAGE_TOKENS|AI_MESSAGE_TOKENS" src tests compose.yaml`
Expected: only `ai_settings.py` and its tests

- [ ] **Step 5: Run all tests.** Expected: PASS
- [ ] **Step 6: Commit** as `feat: use the saved AI settings for each task`

### Task 3: Keep the key out of errors

**Files:**
- Modify: `src/harness/model_client.py`
- Test: `tests/test_model_client.py`

**Interfaces:**
- Consumes: `hide(text, name, value)` from `keys.py`.
- Produces: `class AIError(Exception)`, and `without_key(text: str, key: str) -> str`. `OpenAICompatibleClient.ask` raises `AIError` in place of any `openai.APIError`. `AILimitReached` stays as it is.

- [ ] **Step 1: Write the failing tests**

```python
def test_errors_do_not_hold_the_key():
    client = make_client(api_error(BadRequestError, 400, "Incorrect API key: secret-of-a"))
    client._key = "secret-of-a"
    with pytest.raises(AIError) as failed:
        client.ask([], [])
    assert str(failed.value) == "Incorrect API key: [AI key hidden]"
    assert failed.value.__cause__ is None and failed.value.__suppress_context__

def test_without_key():
    assert without_key("bad key ollama!", "ollama") == "bad key [AI key hidden]!"  # shorter than hide() looks for
    assert without_key("all fine", "") == "all fine"
```

`test_other_bad_requests_are_not_retried` now expects `AIError`.

- [ ] **Step 2: Run them.** Run: `uv run pytest -q tests/test_model_client.py`. Expected: FAIL, no `AIError`
- [ ] **Step 3: Implement.** Raise with `from None`. `without_key` uses `hide(text, "AI key", key)` from 8 characters on, and plain replacement below that.
- [ ] **Step 4: Run them again.** Expected: PASS
- [ ] **Step 5: Commit** as `fix: keep the AI's key out of error messages`

### Task 4: Try an AI

**Files:**
- Create: `src/harness/ai_test.py`, `tests/test_ai_test.py`

**Interfaces:**
- Consumes: `AISettings`, `without_key`.
- Produces: `try_ai(settings: AISettings, http_client: httpx.Client | None = None) -> dict`, always `{"works": bool, "text": str}`. It never raises for anything the AI or network does.

- [ ] **Step 1: Write the failing tests**

Use `httpx.MockTransport`, as `test_incomplete_reply_is_completed` does. `answers` lists the reply to each request, and the test fails if one more is sent.

| Test | Answers | `works` | `text` |
|---|---|---|---|
| `test_works` | 200 calling `report_word` | True | `Works: it answers and can use tools.` |
| `test_answers_in_words` | 200 with text only | False | `It answered but did not use the tool. Test again: if this stays, the Coder cannot work with it.` |
| `test_invalid_tool_call` | 400 `tool_use_failed` | False | the same as above |
| `test_no_tools` | 400, then 200 | False | `It answers but cannot use tools, so the Coder cannot work with it.` |
| `test_no_tools_as_404` | 404, then 200 | False | the same as above |
| `test_wrong_key` | 401; again with 403 | False | `The key was refused.` |
| `test_no_such_model` | 404, 404 | False | `There is no such model at this address, or the address is incomplete. Many end in /v1.` |
| `test_limit` | 429 | False | `The AI's usage limit is reached, so it could not be tested. Try again later.` |
| `test_own_error` | 400, 400 `broken secret-of-a` | False | starts `The AI refused: `, holds `[AI key hidden]`, not the key, at most 500 characters |
| `test_server_error` | 500 | False | starts `The AI refused: ` |
| `test_web_page` | 200 with HTML; again with JSON `{}` | False | `Something answered, but not like an AI. Check the address: many end in /v1.` |
| `test_nothing_there` | `httpx.ConnectError` | False | `Nothing answered at this address.` |
| `test_localhost` | `ConnectError`, for `localhost` and `127.0.0.1` | False | the line above plus ` For an AI on this computer, use host.docker.internal in place of localhost.` |
| `test_too_slow` | `httpx.ReadTimeout` | False | `Nothing answered within 60 seconds.` |

- [ ] **Step 2: Run them.** Run: `uv run pytest -q tests/test_ai_test.py`. Expected: FAIL, no module `harness.ai_test`
- [ ] **Step 3: Implement.** Use `OpenAI(..., timeout=60, max_retries=0)` directly, not `create_with_retry`, which waits out limits. The tool is `report_word(word: string)`, and the message is `Call the tool report_word with the word "ready".` Ask again without tools only after a 4xx other than 401, 403 and 429. Never run the tool.
- [ ] **Step 4: Run them again.** Expected: PASS
- [ ] **Step 5: Commit** as `feat: test whether an AI answers and can use tools`

### Task 5: The actions

**Files:**
- Modify: `src/harness/api.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: Tasks 1, 2 and 4.
- Produces, with body `{address, key = "", no_key = false, model, message_tokens}`:
  - `GET /ai-settings` returns `view(row)` plus `paused_tasks: int`, the number of Coder tasks with status `waiting`
  - `PUT /ai-settings` saves, and returns the same as `GET`
  - `POST /ai-settings/test` returns `{works, text}`, and stores the result
  - `POST /coder-tasks` and `POST /tasks` answer 409 `Set up your AI first, under Settings.` without one

- [ ] **Step 1: Write the failing tests**

A fixture fakes `read_ai_settings` and `locked_ai_settings` on `api` with one dict, set up by default, and `list_coder_tasks` with one waiting task.

- `test_ai_settings_never_return_the_key`: PUT with `SECRET`, then GET, then test. No response text holds `SECRET`, `has_key` is true and `paused_tasks` is 1.
- `test_mistakes_do_not_repeat_the_key`: a missing model, `"message_tokens": "x"` and broken JSON, each with `SECRET` in the body, give 422 without `SECRET`.
- `test_old_key_never_goes_to_a_new_address`: PUT and test with a new address and no key both give 400, the row is unchanged and `try_ai` was never called.
- `test_testing_does_not_save`: after testing another model, GET still shows the old one, and `tested` is null.
- `test_the_row_is_not_locked_while_testing`: a fake `try_ai` asserts that the fake lock is free. A worker starting meanwhile must not wait 60 seconds.
- `test_no_ai_no_task`: with an empty row, both ways to start a task give 409, and `make_copy` is not called.
- Add `/ai-settings` to the existing test that other websites are refused.

- [ ] **Step 2: Run them.** Run: `uv run pytest -q tests/test_api.py`. Expected: FAIL with 404
- [ ] **Step 3: Implement.** `SettingsError` becomes a 400 with its text, beside `explain_refusal`. Make the check a dependency, `refuse_if_no_ai`, like `refuse_if_not_trusted`.
- [ ] **Step 4: Run all tests.** Expected: PASS
- [ ] **Step 5: Commit** as `feat: read, save and test the AI settings through the API`

### Task 6: The screen

**Files:**
- Create: `web/src/settings.ts`, `web/src/Settings.tsx`, `web/tests/settings.test.ts`
- Modify: `web/src/api.ts`, `types.ts`, `App.tsx`, `TaskList.tsx`, `Icon.tsx`, `theme.css`, `web/vite.config.ts`
- Test: `web/tests/api.test.ts`

**Interfaces:**
- Consumes: Task 5.
- Produces:

```ts
// types.ts
export type Tested = { works: boolean; text: string; at: string }
export type AISettings = { set_up: boolean; address: string | null; model: string | null; message_tokens: number | null
  has_key: boolean; tested: Tested | null; problem: string | null; paused_tasks: number }
// settings.ts
export type Form = { address: string; key: string; noKey: boolean; model: string; messageTokens: string }
export function toForm(saved: AISettings): Form
export function keyHint(form: Form, saved: AISettings): string
export function inUse(saved: AISettings): string
// api.ts
export function getAISettings(): Promise<AISettings>
export function saveAISettings(form: Form): Promise<AISettings>
export function testAISettings(form: Form): Promise<{ works: boolean; text: string }>
```

- [ ] **Step 1: Write the failing tests**

- `toForm`: an empty key always; `noKey` is true only when set up without a key; the size is `"6000"` when null.
- `keyHint`: `A key is saved. Leave empty to keep it.` for the saved address, also with a `/` at its end; `New address: type its key.` for another; empty when `noKey` or a key is typed.
- `inUse`: `No AI is set up yet.`, `In use now: m at a.example. Not tested.`, and with a test `In use now: m at a.example. Works: it answers and can use tools.` followed by when it was tested.
- `api.test.ts`: the key goes in the body, not the address, for both save and test, as `{address, key, no_key, model, message_tokens}` with the size as a number.

- [ ] **Step 2: Run them.** Run: `npm test --prefix web`. Expected: FAIL, no `settings.ts`
- [ ] **Step 3: Build the screen**

- It opens at `#settings`, from a plaque beside Keys with a new `gear` icon, drawn in whole pixels like the others.
- The fields and texts are the ones in the spec's drawing. The key is a `password` input with `autoComplete="off"`, turned off while "This AI needs no key" is ticked, and emptied after saving. The size is a `number` input from 4000 to 1000000.
- Test and Save share one `useAction(0)`, so only one runs. The button says `Testing...`. The result appears in a `role="status"` line, and goes away when a field changes, because it no longer describes the form.
- Above the form: `problem`, if any. With paused tasks: `2 paused tasks will carry on with the AI you save here. It then receives their conversations, including code in them.`
- `NeedsAI` in `Settings.tsx` wraps the new-task form inside `Trust`, and works like it: without an AI it shows `Set up your AI first.` and a link to `#settings`.
- Add `/ai-settings` to the proxy in `vite.config.ts`.

- [ ] **Step 4: Run all tests.** Expected: PASS
- [ ] **Step 5: Commit** as `feat: choose and test the AI on the page`
- [ ] **Step 6: Tick 8.2 in `docs/PLAN.md`** after Task 7's steps 2 and 3 pass, not before

### Task 7: Try it and finish

**Files:**
- Modify: `README.md`, `docs/PLAN.md`, the spec ("Learned while building")
- Modify, local only (ignored by git): `.claude/skills/verify-harness/` `fake_ai.py`, `verify.py`, `compose.verify.yaml`, `features/settings.md`

- [ ] **Step 1: Teach the stand-in AI**

It answers 401 to the key `wrong-key-123`, 400 to any request with tools for the model `no-tools`, and calls `report_word` when that tool is offered. It prints the model it was asked for, never the key. `verify.py` sends a JSON body for `ai-settings`. The worker's `AI_MODEL` becomes `${VERIFY_AI_MODEL:-scripted}`, so that a test can edit it as a user edits `.env`.

- [ ] **Step 2: On the real stack, 0 Groq requests** (`verify launch`), from the page in a browser

1. Settings shows the AI from `.env`, brought in once by three workers starting together.
2. Test says the right thing for `scripted`, `wrong-key-123` and `no-tools`.
3. A task waits with a question. Change the model to `second` and the key to `page-secret-42`, save, answer. The stand-in's log shows `second` for the rest of the task, which finishes.
4. Kill a worker, and restart the stack: `second` stays.
5. Set `VERIFY_AI_MODEL=third` and run `verify compose up -d`: the page shows `third`.
6. Change the address without a key: Save and Test are refused.
7. Save a wrong key and start a task: it fails with a reason. Save the right one and carry it on.

Expected: each happens as written.

- [ ] **Step 3: Look for the key**

Search the API's responses, `steps`, `tasks.reason`, every service's log and the copies for `page-secret-42`. Expected: found only in the `ai_settings` table. Search for a word known to be in each place too, to show that the search works. Then `verify cleanup`.

- [ ] **Step 4: Ask the user, then test Groq once** from the page, up to 2 requests. Expected: `Works: it answers and can use tools.`
- [ ] **Step 5: Write it down.** README: setup needs only `PROJECT_DIR`, then the Settings page; how the page and `.env` work together; the token budget line. Add what was learned to the spec. Tick 8.2 and 8.3.
- [ ] **Step 6: Run all tests, review the whole branch, fix what matters.** Expected: PASS
- [ ] **Step 7: Commit** as `docs: describe the AI settings page`, then ask the user before merging into `main`. Tick 8.4 with the merge.
