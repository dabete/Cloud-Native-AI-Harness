# Internet for One Command Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Coder can ask to run one command with internet, the user allows or refuses it, and no sandbox can reach the user's computer or home network.

**Architecture:** A new `door` service, a proxy written with the standard library, is the only way out of a Docker network that has no internet. Setup and allowed commands run on that network; every other command keeps no network at all. Asking reuses the waiting state built for packages. The worker saves "started" before running an allowed command, so a crash leads to a new question, never a second run.

**Tech Stack:** Python 3.13 standard library, Docker Compose, PostgreSQL, FastAPI, pytest. No new packages.

**Spec:** `docs/superpowers/specs/2026-12-24-allow-internet-design.md`

## Global Constraints

- One permission runs one command at most once. A crash after it started leads to a new question.
- The door refuses every address that is not public, connects to the exact address it checked, and uses IPv4 only. Any port is allowed.
- The door is on neither the database's network nor the sandbox service's, and publishes no port.
- An allowed command has the same limits as others: 5 minutes, 2 GB, 2 processors, 256 processes, no extra Linux privileges, read-only `.git` and packages.
- The command and the reason are each 1 to 1,000 characters.
- Allowing or refusing does not give a new budget.
- Every row in `steps.content` is a valid chat message, step numbers have no gaps, and every tool call gets exactly one result.
- A user action checks the state and changes it in one transaction. A late or repeated one is refused with the reason, as HTTP 409.
- Tests stay offline: no real internet, Docker, database or AI.
- Branch `feat/allow-internet`. Conventional Commits, naming only the user: no co-author or attribution lines.

## Review Focus

1. A second click on Allow, or an old browser tab, arrives after the command was cut off: it must not repeat the command unknowingly. (Task 4)
2. The user presses Stop while a cut-off command waits for a worker: the warning that it may already have run is not lost. (Task 4)
3. A command starts its own server and calls `localhost`: it reaches its own server, not the door. (Task 2)
4. A website name that points to both a public and a private address: refused. (Task 1)
5. An allowed command prints a very long page: the result is cut like any other command's, so the conversation still fits. (Task 3)

## Builder's calls (not in the spec)

- **Allowing a cut-off command needs `again=true`.** Without it the action is refused with the warning. This is what stops Review Focus 1.
- **The result is saved as kind `tool_result`**, not `user_answer`. Answers from the user are never shortened and restart the count of test failures; a command's output must do neither.
- **A failure of the sandbox service while the command runs** counts as cut off, because nobody knows how far it got.
- **`NO_PROXY=localhost,127.0.0.1`** in the sandbox. Checked: without it, a program's call to its own `localhost` server goes to the proxy and fails.
- **Multicast addresses are refused by name.** Checked: Python's `is_global` says yes to `224.0.0.1`.
- Checked through a test proxy, with no other way out: `uv` installs ready-built packages and downloads another Python version.

## Files

- Create `src/harness/door.py`: the proxy, and nothing else.
- Create `tests/test_door.py`.
- Modify `compose.yaml`, `sandbox.py`, `sandbox_service.py`, `sandbox_client.py`, `project_copy.py`, `coder.py`, `coder_actions.py`, `api.py`, `README.md`, `docs/PLAN.md`.

---

### Task 1: The door

**Files:**
- Create: `src/harness/door.py`
- Test: `tests/test_door.py`

**Interfaces:**
- Produces:

```python
PORT = 3128
REFUSED = "Private address refused"   # the reason in the 403 reply; sandbox.py looks for it in Task 2
class Refused(Exception): ...
def public_address(host: str, port: int) -> str     # the IPv4 address to connect to, or raises Refused
def handle(client: socket.socket) -> None           # serves one connection, then closes it
def main() -> None                                  # listens on 0.0.0.0:PORT, one thread per connection
```

- [ ] **Step 1: Write the failing tests**

`lookup` is a fixture that replaces `door.socket.getaddrinfo` with a table of name to addresses and counts calls. `through(request: bytes) -> bytes` sends bytes to `handle` over a `socket.socketpair()` and returns the reply.

```python
@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.0.0.5", "172.17.0.1", "192.168.1.1", "192.168.65.254", "169.254.169.254", "100.64.0.1",
    "0.0.0.0", "224.0.0.1", "240.0.0.1", "255.255.255.255"])
def test_addresses_that_are_not_public_are_refused(lookup, address):
    lookup["x.test"] = [address]
    with pytest.raises(door.Refused):
        door.public_address("x.test", 443)

def test_public_address_is_returned(lookup):
    lookup["x.test"] = ["93.184.215.14"]
    assert door.public_address("x.test", 443) == "93.184.215.14"

def test_name_with_one_private_address_is_refused(lookup):                  # Review Focus 4
    lookup["x.test"] = ["93.184.215.14", "192.168.1.1"]     # raises Refused

def test_unknown_name_is_refused(lookup):                                   # getaddrinfo raises gaierror: Refused

def test_connects_to_the_address_it_checked(lookup, monkeypatch):
    # lookup answers 93.184.215.14 first and 127.0.0.1 afterwards; create_connection is recorded
    assert connected == [("93.184.215.14", 443)] and lookup.calls == 1

def test_https_is_passed_on(local_server):
    # public_address is replaced to return 127.0.0.1; local_server echoes what it gets
    assert through(b"CONNECT x.test:443 HTTP/1.1\r\n\r\nhello") starts with b"HTTP/1.1 200" and ends with b"hello"

def test_http_is_passed_on_as_the_server_expects(local_server):
    # sent: b"GET http://x.test:8080/a?b=1 HTTP/1.1\r\nHost: x.test:8080\r\nProxy-Connection: keep-alive\r\n\r\n"
    # the server gets "GET /a?b=1 HTTP/1.1", Host unchanged, "Connection: close", and no Proxy- header

def test_refusal_says_why(lookup):
    lookup["x.test"] = ["127.0.0.1"]
    assert through(b"CONNECT x.test:80 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403 Private address refused\r\n")

@pytest.mark.parametrize("request_", [b"", b"nonsense\r\n\r\n", b"CONNECT x.test HTTP/1.1\r\n\r\n",
                                      b"CONNECT x.test:abc HTTP/1.1\r\n\r\n", b"GET /a HTTP/1.1\r\n\r\n",
                                      b"GET ftp://x.test/ HTTP/1.1\r\n\r\n", b"x" * 70_000])
def test_bad_requests_get_400_and_do_not_stop_the_door(request_):           # b"" just closes

def test_each_address_is_logged(lookup, capsys):
    # one line each: "opened x.test:443 (93.184.215.14)" and "refused y.test:80"
    # a name holding "\n" stays on one line (log its repr)
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_door.py -q`
Expected: FAIL. There is no `harness.door`.

- [ ] **Step 3: Write `src/harness/door.py`**

- `public_address` looks up with `socket.AF_INET`, and refuses if any answer is not `is_global` or is multicast.
- `handle` reads up to the blank line, at most 64 KB. For `CONNECT` it replies 200 and copies bytes both ways. For `http://` it sends the request with only the path, replaces `Connection` with `close`, drops `Proxy-*` headers, then copies both ways. Bytes that arrived after the blank line are passed on.
- Connecting times out after 10 seconds: reply `502`. A silent connection is closed after 10 minutes, twice the longest command.

- [ ] **Step 4: Run them to see them pass**

Run: `uv run pytest tests/test_door.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/harness/door.py tests/test_door.py
git commit -m "feat: add a proxy that refuses private addresses"
```

---

### Task 2: Sandboxes with internet go through the door

**Files:**
- Modify: `compose.yaml`, `src/harness/sandbox.py`, `src/harness/sandbox_service.py`, `src/harness/sandbox_client.py`
- Test: `tests/test_sandbox.py`, `tests/test_sandbox_service.py`

**Interfaces:**
- Consumes: `door.PORT`, `door.REFUSED`.
- Produces:

```python
# sandbox.py, sandbox_client.py
def run_command(copy_id: str, command: str, internet: bool = False) -> Result
# sandbox.py, beside the other names a second stack changes
FENCED_NETWORK = os.environ.get("FENCED_NETWORK", "harness_fenced")
```

- [ ] **Step 1: Write the failing tests**

```python
PROXY = "http://door:3128"

def check_fenced(options):
    assert options["network_mode"] == "harness_fenced"
    env = options["environment"]
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        assert env[name] == PROXY
    assert env["NO_PROXY"] == env["no_proxy"] == "localhost,127.0.0.1"      # Review Focus 3

def test_allowed_command_goes_through_the_door(ready):
    # run_command(ID, "curl x", internet=True): check_limits, check_fenced, and the same three mounts as
    # test_command_is_shut_in

def test_command_is_shut_in(ready):          # existing: also assert no proxy variable is set
def test_setup_never_sees_the_copy(fake):    # existing: "bridge" becomes check_fenced(options)

@pytest.mark.parametrize("output", [b"Tunnel connection failed: 403 Private address refused",
                                    b"Network is unreachable", b"Could not resolve proxy: door"])
def test_failed_connection_through_the_door_is_explained(ready, output):
    # exit code 1, internet=True: output ends with
    "Internet goes through a proxy here. Private addresses, programs that ignore the proxy, and connections "
    "that are not web requests do not work, so this may not be a bug in the code."

def test_requests_reach_the_sandbox(connected, monkeypatch):
    # existing: the fake run_command takes internet; the client sends False by default and True when asked
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_sandbox.py tests/test_sandbox_service.py -q`
Expected: FAIL. Setup uses `bridge`, and `run_command` takes no `internet`.

- [ ] **Step 3: Implement**

- `sandbox.py`: setup and `internet=True` use `FENCED_NETWORK` and the proxy variables. `_finish` takes the note to add after a failed connection, or `None`, in place of `offline`. `NO_INTERNET` also matches `REFUSED` and `Could not resolve proxy`.
- `RunRequest` gains `internet: bool = False`.
- `compose.yaml`: a `door` service (`build: .`, `command: ["uv", "run", "--no-sync", "python", "-m", "harness.door"]`, `restart: unless-stopped`) on two new networks: `fenced` (`internal: true`, `name: harness_fenced`) and `outside`. `sandbox` depends on it. No other service joins either network.

- [ ] **Step 4: Run all tests**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 5: Prove the fence on the real stack**

With the stack up, start a sandbox image on `harness_fenced` and try each address twice: through the proxy, and ignoring it. Run a test server on the computer for the third and fourth.

| Address | Through the proxy | Ignoring it |
|---|---|---|
| `https://example.com`, `http://example.com` | opens | fails |
| `host.docker.internal:8000` and `:5434` | refused | fails |
| A test server on `127.0.0.1`, by `host.docker.internal` | refused | fails |
| A test server on the computer's home network address | refused | fails |

First check that the test servers do answer from an ordinary container, or a failure proves nothing. Then set up a copy of a real project: packages install, and its tests run.

- [ ] **Step 6: Tick 6b.2 in `docs/PLAN.md`, then commit**

```bash
git add compose.yaml src/harness tests docs/PLAN.md
git commit -m "feat: send every sandbox with internet through the door"
```

---

### Task 3: The Coder asks, and an allowed command runs once

**Files:**
- Modify: `src/harness/coder.py`, `src/harness/project_copy.py`
- Test: `tests/test_coder.py`, `tests/test_project_copy.py`

**Interfaces:**
- Consumes: `sandbox_client.run_command(copy_id, command, internet=True)`.
- Produces:

```python
# project_copy.py
def changed_files(copies: Path, copy_id: str, old: str, new: str) -> list[str]     # sorted, reads no files

# coder.py: a tool in ASKS and OWN
_schema("run_with_internet", "Ask the user to let one command use the internet, and wait for the result",
        command="The exact command, at most 1,000 characters",
        reason="Why it needs the internet, at most 1,000 characters")
WARNING = "It can read and send anything in this project copy."
CUT_OFF = "This command was cut off and may already have done its work."
def cut_off(ask: dict) -> dict      # the same ask without "allowed" and "started", with "cut_off": True

# saved in coder_tasks.ask:
#   {"kind": "internet", "call_id", "command", "reason", "warning": WARNING, "changed": [names]}
#   + "allowed": True   the user allowed it (Task 4)
#   + "started": True   saved by the worker just before running it
#   + "cut_off": True   it started once and never finished; "warning" becomes f"{CUT_OFF} {WARNING}"
```

- [ ] **Step 1: Write the failing tests**

In `World`, `run_command` takes `internet=False`, and records `(command, internet)` in `w.ran`. Add a user action `allow_internet` like `allow`; it also sets `cut_off` asks to allowed.

```python
def online(call_id, command="fetch", reason="To read the docs"):
    return tool_call(call_id, "run_with_internet", {"command": command, "reason": reason})

def test_internet_is_asked_for_and_used_once(world):
    w = world([asks_for_tools(online("2"), edit("1", "a - b", "a + b")),
               asks_for_tools(tool_call("3", "run_command", {"command": "next"})), answers("Done")])
    w.finish(until="waiting")
    assert w.task["ask"] == {"kind": "internet", "call_id": "2", "command": "fetch", "reason": "To read the docs",
                             "warning": coder.WARNING, "changed": ["app.py"]}
    assert ("fetch", True) not in w.ran
    result = w.finish(actions=[allow_internet])
    assert w.ran.count(("fetch", True)) == 1 and ("next", False) in w.ran
    assert result.messages[2]["tool_call_id"] == "2" and result.messages[2]["content"].startswith("Passed")
    assert result.files["made.txt"] and result.ask is None      # what the command wrote has a save point

@pytest.mark.parametrize("command, reason", [("", "r"), ("c", ""), ("c" * 1001, "r"), ("c", "r" * 1001)])
def test_empty_or_long_internet_request_is_an_error(world, command, reason)

def test_internet_needs_installed_packages(world, monkeypatch):
    # set_up fails: "Error: The project's packages are not installed, so commands cannot run", and nobody is asked

def test_long_online_output_is_cut(world, monkeypatch):                     # Review Focus 5
    # 20,000 characters: under 6,200 saved, start and end kept, and the step's kind is "tool_result"

def test_sandbox_lost_while_online_asks_again(world, monkeypatch):
    # run_command raises SandboxUnavailable: status waiting, ask has cut_off and no allowed or started

def test_refused_command_is_explained(world, monkeypatch):
    # run_command raises SandboxError("why"): the result is "Error: why", and the Coder carries on

def test_a_crash_anywhere_never_runs_an_allowed_command_twice(world):
    # script: edit, then online, then "Done". Run once without a crash, then crash at every point.
    # actions=[allow_internet, allow_internet]: the second is used only when the user is asked again.
    assert crashed.files == expected.files and crashed.messages == expected.messages
    assert w.ran.count(("fetch", True)) <= w.allowed            # one run at most for each permission
    assert any(asked_again), "no crash point fell while the command ran"
```

`tests/test_project_copy.py`:

```python
def test_changed_files_names_new_edited_and_deleted(project, copies)        # sorted, between two save points
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_coder.py tests/test_project_copy.py -q`
Expected: FAIL. There is no `run_with_internet`.

- [ ] **Step 3: Implement**

- `CoderTools` takes the task's starting commit, to fill `changed`. `_check_ask` checks both texts.
- `run_coder_task` runs `_install_allowed` only for a packages ask. For an allowed internet ask, after the packages part:
  1. If it has `started`: save `status="waiting"`, `ask=cut_off(ask)`, `stop=False`, and return.
  2. Save `started`, in its own `locked_task`.
  3. Run it. `SandboxUnavailable` is handled as in 1. Another `SandboxError` becomes the text `Error: ...`.
  4. Make a save point. In one `locked_task`: add the `tool_result` step with that save point, and set `ask=None`.
  5. Carry on with the new save point as `latest`.
- `run_command` and this share the code that cuts long output.

- [ ] **Step 4: Run all tests**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/harness tests
git commit -m "feat: the Coder asks to use the internet for one command"
```

---

### Task 4: Allow or refuse

**Files:**
- Modify: `src/harness/coder_actions.py`, `src/harness/api.py`
- Test: `tests/test_coder_actions.py`, `tests/test_api.py`

**Interfaces:**
- Consumes: the asks, `CUT_OFF` and `cut_off` from Task 3.
- Produces:

```python
# coder_actions.py
def answer_internet(task_id: int, allow: bool, reason: str = "", again: bool = False) -> None
# allowed("waiting", internet ask) == ["write", "allow_internet", "refuse_internet", "discard"]
# api.py: ACTION_NAMES shows those two as "allow" and "refuse"
# POST /coder-tasks/{id}/internet?allow=true|false&reason=...&again=true|false
```

- [ ] **Step 1: Write the failing tests**

Add an internet ask to `STATES`, and `allow_internet` and `refuse_internet` to `ALLOWED` and `RUN`. `test_every_action_in_every_state` then also proves that the packages action is refused for an internet request, and the other way round.

```python
def test_allowing_keeps_the_budget(user):
    # status pending, ask has "allowed": True, since_step unchanged, no step added

def test_refused_internet_tells_the_coder_why(user):
    # answer_internet(1, False, "Use the local docs"): last message is the result of the call:
    "The user did not allow this command to use the internet. Their reason: Use the local docs"

def test_writing_refuses_the_internet(user):
    # write(1, "Try offline"):
    "The user did not allow this command to use the internet. They wrote: Try offline"

def test_a_cut_off_command_needs_a_clear_yes(user):                         # Review Focus 1
    # ask has cut_off. allow without again: NotNow, matching "may already have done its work"; nothing changes.
    # with again=True: status pending, and the saved ask has allowed but not cut_off

@pytest.mark.parametrize("act", [lambda: actions.answer_internet(1, False), lambda: actions.write(1, "no")])
def test_refusing_a_cut_off_command_says_it_may_have_run(user, act):
    # the result starts with coder.CUT_OFF

def test_stop_keeps_the_warning_of_a_cut_off_command(user):                 # Review Focus 2
    # status pending, ask has allowed and started. stop(1): status waiting, ask == cut_off(ask)

def test_stop_before_it_started_can_ask_again(user):
    # status pending, ask has allowed only. stop(1), carry_on(1), finish: the same request is asked again
```

In `test_actions_reach_the_task`: `("internet", {"allow": "true"}, ("answer_internet", 7, True, "", False))` and the same with `"again": "true"`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_coder_actions.py tests/test_api.py -q`
Expected: FAIL. There is no `answer_internet`.

- [ ] **Step 3: Implement** `answer_internet`, its route, the two refusal texts in `write`, and the `started` case in `stop`.

- [ ] **Step 4: Add an internet request to `CONVERSATION`** in `test_a_crash_anywhere_with_the_real_actions`. When asked again, the user clicks with `again=True`. Every crash point still gives the same messages.

- [ ] **Step 5: Run all tests**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/harness tests
git commit -m "feat: allow or refuse the internet for one command"
```

---

### Task 5: Instructions, README and a trial

**Files:**
- Modify: `src/harness/coder.py` (`INSTRUCTIONS`), `README.md`, the spec, `docs/PLAN.md`

- [ ] **Step 1: Update `INSTRUCTIONS`.** Replace the line `- Commands have no internet.` with the text in the spec under "Added to the Coder's instructions".

- [ ] **Step 2: README.** Add the door to the diagram and to "Security", the new action to the table of states, and the known limits from the spec. Under "What limits a sandbox", keep the rule that setup installs only ready-built packages, but change its reason: the door now stops a container with internet from reaching apps on your own computer.

- [ ] **Step 3: Trial on the real stack with a scripted AI** (0 Groq requests), each as one task:
  - Allow `python -c "import urllib.request as u; print(u.urlopen('https://example.com').status)"`: the result has `200`. The same command afterwards with `run_command` fails.
  - Allow a command that opens `http://host.docker.internal:8000`: `Private address refused`.
  - Refuse with a reason: the Coder gets it and finishes.
  - Allow a command that takes 20 seconds, and kill its worker while it runs: about 30 seconds later the task asks again, with the warning. The door's log shows one run, and a second only after `again=true`.
  - Restart the whole stack while a request waits: it is still there.
  - A task that asks for a package still installs it.

- [ ] **Step 4: Ask the user before one real task**, about 15 Groq requests, that needs a public API without a key. Note whether it asked well and put everything in one command.

- [ ] **Step 5: Record what the trial showed** under "Learned" in the spec. Tick 6b.3 to 6b.6 in `docs/PLAN.md`, each after its check, and commit:

```bash
git add src/harness/coder.py README.md docs
git commit -m "docs: describe internet for one command"
```

- [ ] **Step 6: Merge into `main`** once the user agrees, then tick 6b.7 and set "Next" to 6c.1.
