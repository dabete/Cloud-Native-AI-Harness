# Sandbox Service Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Install a copy's packages and run commands in it, such as its tests, with no internet and no way to reach the rest of the computer.

**Architecture:** `python_project.py` turns a project's package files into a clean, safe list. `sandbox.py` starts the containers and is used only by `sandbox_service.py`, a small web service that alone holds the Docker socket. The API and workers call it through `sandbox_client.py`.

**Tech Stack:** Python 3.13, the `docker` package, FastAPI, httpx, uv inside the sandbox, pytest.

**Spec:** `docs/superpowers/specs/2026-12-20-sandbox-service-design.md`

## Global Constraints

- Only the `sandbox` service gets the Docker socket. It has no published port and cannot reach the database.
- Callers send a copy ID and a command or snippet, nothing else. The service chooses everything else.
- Commands: no network, 2 GB memory (and no extra swap), 2 processors, 256 processes, all capabilities dropped, `no-new-privileges`, 5 minutes. `.git` and the packages are read-only.
- Setup: the same limits, but on Docker's `bridge` network and for 10 minutes. It never mounts the copy.
- Setup installs once, into an emptied folder, always with `--no-build --no-config`, and never starts the installed Python afterwards.
- `run_python` keeps today's image, limits and messages.
- Tests stay offline, with a fake Docker.
- Branch `feat/sandbox-service`. Conventional Commits, naming only the user: no co-author or attribution lines.

## Review Focus

1. A package list tries to switch off the ready-built rule: refused, naming the line. (Task 1)
2. A command is replaced by a newer one while it runs: its caller is told so, instead of getting a crash. (Task 2)
3. Output that is not valid text, or is huge: shown as far as possible, never an error. (Task 2)
4. The sandbox service is down or restarting: the user and the AI get a clear message, and the task carries on. (Task 3)
5. `requirements.txt` saved by Windows Notepad or PowerShell, with a byte order mark or Windows line endings: read normally. (Task 1)

## Files

- Create `src/harness/python_project.py`: everything specific to Python packages.
- Modify `src/harness/sandbox.py`: set up a copy, run a command; `run_python` stays.
- Create `src/harness/sandbox_service.py`, `src/harness/sandbox_client.py`.
- Modify `src/harness/api.py`, `src/harness/tool_definitions.py`, `compose.yaml`, `README.md`, `pyproject.toml`, `uv.lock`.
- Create `tests/test_python_project.py`, `tests/test_sandbox.py`, `tests/test_sandbox_service.py`. Modify `tests/test_api.py`.

---

### Task 1: A clean package list

**Files:**
- Create: `src/harness/python_project.py`
- Test: `tests/test_python_project.py`

**Interfaces:**
- Produces:

```python
class SandboxError(Exception): ...   # the message is shown to the user; used by every later task

def clean_package_list(copy: Path) -> tuple[dict[str, str], list[str]]
    # files to write (name -> text), and the uv commands to run in order, as shell text
```

- [ ] **Step 1: Write the failing tests**

```python
import tomllib

import pytest

from harness.python_project import SandboxError, clean_package_list

PYPROJECT = """
[project]
name = "shop"
dynamic = ["version"]
requires-python = ">=3.12"
dependencies = ["idna>=3"]
[project.optional-dependencies]
test = ["six"]
docs = ["sphinx"]
[dependency-groups]
dev = ["pytest", {include-group = "lint"}]
lint = ["ruff"]
[build-system]
requires = ["hatchling"]
[tool.uv]
no-binary-package = ["idna"]
"""
SYNC = "uv sync --no-config --no-build --no-install-project"


def write(folder, **files):
    for name, text in files.items():
        (folder / name.replace("__", ".")).write_bytes(text if isinstance(text, bytes) else text.encode())


def test_pyproject_keeps_only_names_and_versions(tmp_path):
    write(tmp_path, pyproject__toml=PYPROJECT, requirements__txt="ignored")
    files, commands = clean_package_list(tmp_path)
    assert tomllib.loads(files["pyproject.toml"]) == {
        "project": {"name": "shop", "version": "0", "requires-python": ">=3.12", "dependencies": ["idna>=3"],
                    "optional-dependencies": {"test": ["six"], "docs": ["sphinx"]}},
        "dependency-groups": {"dev": ["pytest", "ruff"]},
    }
    assert list(files) == ["pyproject.toml"]
    assert commands == [f"{SYNC} --extra test"]


def test_lock_file_is_passed_on_and_used_exactly(tmp_path):
    write(tmp_path, pyproject__toml=PYPROJECT, uv__lock="version = 1\n")
    files, commands = clean_package_list(tmp_path)
    assert files["uv.lock"] == "version = 1\n"
    assert commands == [f"{SYNC} --frozen --extra test"]


def test_requirements_files_are_joined(tmp_path):
    write(tmp_path,
          pyproject__toml="[tool.ruff]\n",
          requirements__txt=b"\xef\xbb\xbf# web\r\nidna==3.22 \\\r\n    --hash=sha256:ab\r\n\r\nsix  # small\r\n")
    (tmp_path / "requirements-dev.txt").write_bytes("-r requirements.txt\r\npytest\r\n".encode("utf-16"))
    files, commands = clean_package_list(tmp_path)
    assert sorted(files["requirements.txt"].splitlines()) == ["idna==3.22 --hash=sha256:ab", "pytest", "six"]
    assert commands == ["uv venv --no-config /env/venv",
                        "uv pip install --no-config --no-build -r requirements.txt"]


@pytest.mark.parametrize("line", [
    "-e .", "  --editable=.", "--no-binary :all:", "--index-url https://example.com", "-r other.txt",
    "idna --no-binary idna", "idna --config-settings=x=y", "./local", "git+https://example.com/x.git",
])
def test_other_requirement_lines_are_refused_by_name(tmp_path, line):
    write(tmp_path, requirements__txt=f"six\n{line}\n")
    with pytest.raises(SandboxError) as error:
        clean_package_list(tmp_path)
    assert line.strip() in str(error.value)


@pytest.mark.parametrize("files, message", [
    ({}, "pyproject.toml or requirements.txt"),
    ({"pyproject__toml": "[project"}, "pyproject.toml could not be read"),
    ({"pyproject__toml": '[project]\nname="a"\ndynamic=["dependencies"]'}, "build code"),
    ({"pyproject__toml": '[project]\nname="a"\n[tool.uv.sources]\nb={path="b"}'}, "uv.lock"),
    ({"pyproject__toml": '[project]\nname="a"\n[[tool.uv.index]]\nurl="https://example.com"'}, "uv.lock"),
])
def test_unusable_projects_are_refused(tmp_path, files, message):
    write(tmp_path, **files)
    with pytest.raises(SandboxError, match=message):
        clean_package_list(tmp_path)


@pytest.mark.parametrize("name", ["pyproject.toml", "uv.lock", "requirements.txt"])
def test_shortcuts_are_refused(tmp_path, monkeypatch, name):
    write(tmp_path, requirements__txt="six")
    if name != "requirements.txt":
        write(tmp_path, pyproject__toml=PYPROJECT, uv__lock="version = 1\n")
    # Windows needs special rights to create a real one
    monkeypatch.setattr("pathlib.Path.is_symlink", lambda path: path.name == name)
    with pytest.raises(SandboxError, match="shortcut"):
        clean_package_list(tmp_path)
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_python_project.py -v`
Expected: an error that `harness.python_project` does not exist

- [ ] **Step 3: Write `src/harness/python_project.py`**

- Use `pyproject.toml` when it has `[project]`, otherwise every `requirements*.txt` in the top folder, otherwise refuse.
- Write the clean `pyproject.toml` by hand: `json.dumps` of a string, or of a list of strings, is valid TOML. Leave out `requires-python` when the project has none. Flatten `include-group`; refuse a loop or a missing group. Every dependency must be a string, or refuse.
- Extras to install: those named `dev`, `test` or `tests`. uv installs the `dev` group by default.
- Requirements: decode as UTF-16 if there is a byte order mark for it, otherwise `utf-8-sig`. Join lines ending in `\`, drop comments (`#` at the start or after a space) and blanks. Drop `-r X` when X is one of the joined files. Accept a line only if it starts with a package name (a letter or digit, then letters, digits, `.`, `_`, `-`), followed by the end or one of `[ <>=!~;@`, and contains no `--` option other than `--hash`. Collapse spaces around joined parts to one.
- The accept rule lets through `name @ url`. That is safe: uv refuses any that needs building.

- [ ] **Step 4: Run all tests**

Run: `uv run pytest -v`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/harness/python_project.py tests/test_python_project.py
git commit -m "feat: read a project's package list safely"
```

---

### Task 2: Set up a copy and run commands in it

**Files:**
- Modify: `src/harness/sandbox.py`
- Test: `tests/test_sandbox.py`

**Interfaces:**
- Consumes: `SandboxError`, `clean_package_list` from Task 1.
- Produces:

```python
COPIES = Path("/copies"); ENVS = Path("/envs")     # where the service sees the volumes
COPIES_VOLUME = "harness_copies"; ENVS_VOLUME = "harness_envs"

class Result(TypedDict):
    passed: bool
    exit_code: int | None    # None when it was stopped for time
    output: str

def set_up(copy_id: str) -> Result
def run_command(copy_id: str, command: str) -> Result
def remove_leftovers() -> None
def run_python(code: str) -> str      # unchanged for callers
```

- [ ] **Step 1: Write the failing tests**

```python
import docker
import pytest
import requests

import harness.sandbox as sandbox
from harness.python_project import SandboxError

ID = "ab12cd34"


class FakeContainer:
    def __init__(self, exit_code=0, output=b"ok", error=None, oom=False):
        self.exit_code, self.output, self.error = exit_code, output, error
        self.attrs = {"State": {"OOMKilled": oom}}
        self.removed = False

    def wait(self, timeout):
        self.waited = timeout
        if self.error:
            raise self.error
        return {"StatusCode": self.exit_code}

    def logs(self, **options):
        return self.output

    def reload(self):
        pass

    def remove(self, force):
        self.removed = True


class FakeDocker:
    def __init__(self):
        self.containers = self
        self.next, self.existing, self.started = FakeContainer(), {}, []

    def run(self, image, command, **options):
        self.started.append((image, command, options))
        return self.next

    def get(self, name):
        if name not in self.existing:
            raise docker.errors.NotFound("none")
        return self.existing[name]

    def list(self, all, filters):
        assert (all, filters) == (True, {"label": "harness.sandbox"})
        return list(self.existing.values())


@pytest.fixture
def fake(monkeypatch, tmp_path):
    fake = FakeDocker()
    monkeypatch.setattr(sandbox.docker, "from_env", lambda: fake)
    monkeypatch.setattr(sandbox, "COPIES", tmp_path / "copies")
    monkeypatch.setattr(sandbox, "ENVS", tmp_path / "envs")
    (tmp_path / "copies" / ID / ".git").mkdir(parents=True)
    (tmp_path / "copies" / ID / "requirements.txt").write_text("pytest\n")
    (tmp_path / "envs").mkdir()
    return fake


@pytest.fixture
def ready(fake, tmp_path):
    (tmp_path / "envs" / ID).mkdir()
    (tmp_path / "envs" / ID / "ready").touch()
    return fake


def mounts(options):
    return {m["Target"]: (m["Source"], m["VolumeOptions"]["Subpath"], m["ReadOnly"]) for m in options["mounts"]}


def check_limits(options):
    expected = {"mem_limit": "2g", "memswap_limit": "2g", "nano_cpus": 2_000_000_000, "pids_limit": 256,
                "cap_drop": ["ALL"], "security_opt": ["no-new-privileges"], "detach": True,
                "name": f"sandbox-{ID}", "labels": ["harness.sandbox"]}
    assert {key: options.get(key) for key in expected} == expected
    assert "volumes" not in options and not options.get("privileged")


def test_command_is_shut_in(ready):
    assert sandbox.run_command(ID, "pytest -q") == {"passed": True, "exit_code": 0, "output": "ok"}
    [(_, command, options)] = ready.started
    assert command == ["sh", "-c", "pytest -q"]
    check_limits(options)
    assert options["network_mode"] == "none"
    assert mounts(options) == {"/project": ("harness_copies", ID, False),
                               "/project/.git": ("harness_copies", f"{ID}/.git", True),
                               "/env": ("harness_envs", ID, True)}
    assert (ready.next.waited, ready.next.removed) == (300, True)


def test_setup_never_sees_the_copy(fake, tmp_path):
    old = tmp_path / "envs" / ID
    old.mkdir()
    (old / "ready").touch()
    assert sandbox.set_up(ID)["passed"]
    [(_, command, options)] = fake.started
    check_limits(options)
    assert options["network_mode"] == "bridge"
    assert mounts(options) == {"/env": ("harness_envs", ID, False)}
    assert command[2].endswith(" && touch /env/ready")
    assert (old / "list" / "requirements.txt").read_text().strip() == "pytest"
    assert not (old / "ready").exists()  # only the container marks it, after installing
    assert fake.next.waited == 600


def test_command_needs_setup_first(fake):
    with pytest.raises(SandboxError, match="Set up this copy first"):
        sandbox.run_command(ID, "pytest")
    assert fake.started == []


@pytest.mark.parametrize("copy_id", ["00000000", "../copies", ""])
def test_unknown_copies_are_refused(fake, copy_id):
    for action in (sandbox.set_up, lambda i: sandbox.run_command(i, "ls")):
        with pytest.raises(SandboxError, match="no copy with that ID"):
            action(copy_id)
    assert fake.started == []


def test_new_command_stops_the_old_one(ready):
    old = ready.existing[f"sandbox-{ID}"] = FakeContainer()
    sandbox.run_command(ID, "pytest")
    assert old.removed


def test_replaced_command_says_so(ready):
    ready.next = FakeContainer(error=docker.errors.NotFound("gone"))
    with pytest.raises(SandboxError, match="newer command"):
        sandbox.run_command(ID, "pytest")


@pytest.mark.parametrize("error", [requests.exceptions.ConnectionError(), requests.exceptions.ReadTimeout()])
def test_timeout(ready, error):
    ready.next = FakeContainer(error=error, output=b"started")
    result = sandbox.run_command(ID, "pytest")
    assert (result["passed"], result["exit_code"]) == (False, None)
    assert "started" in result["output"] and "stopped after 5 minutes" in result["output"]
    assert ready.next.removed


@pytest.mark.parametrize("container, message", [
    (FakeContainer(137, oom=True), "ran out of memory (2 GB)"),
    (FakeContainer(1, b"Temporary failure in name resolution"),
     "This sandbox has no internet, so this may not be a bug in the code."),
])
def test_failures_are_explained(ready, container, message):
    ready.next = container
    result = sandbox.run_command(ID, "pytest")
    assert not result["passed"] and message in result["output"]


def test_connection_note_only_on_failure(ready):
    ready.next = FakeContainer(0, b"Network is unreachable")
    assert sandbox.run_command(ID, "pytest")["output"] == "Network is unreachable"


def test_long_or_broken_output(ready):
    ready.next = FakeContainer(0, b"START\xff" + b"x" * 100_000 + b"END")
    output = sandbox.run_command(ID, "pytest")["output"]
    assert output.startswith("START") and output.endswith("END")
    assert len(output) < 21_000 and "characters cut" in output


def test_leftovers_are_removed(fake):
    old = fake.existing["sandbox-x"] = FakeContainer()
    sandbox.remove_leftovers()
    assert old.removed


def test_run_python_keeps_its_limits_and_messages(fake):
    assert sandbox.run_python("print(1)") == "ok"
    [(image, command, options)] = fake.started
    assert (image, command) == ("python:3.12-slim", ["python", "-u", "-c", "print(1)"])
    assert (options["network_mode"], options["mem_limit"], options["nano_cpus"]) == ("none", "256m", 1_000_000_000)
    fake.next = FakeContainer(1, b"bad")
    assert sandbox.run_python("x") == "Error: exit 1\nbad"
    fake.next = FakeContainer(error=requests.exceptions.ReadTimeout())
    assert sandbox.run_python("x").startswith("Error: code timed out after 10 seconds")
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_sandbox.py -v`
Expected: failures, because `sandbox` has no `set_up` or `run_command`

- [ ] **Step 3: Extend `src/harness/sandbox.py`**

- Image for setup and commands: `ghcr.io/astral-sh/uv:python3.13-trixie`.
- `docker.types.Mount` has no subpath option. Build the mount with `type="volume"`, then set `mount["VolumeOptions"] = {"Subpath": ...}`.
- Environment for both: `UV_PROJECT_ENVIRONMENT=/env/venv`, `VIRTUAL_ENV=/env/venv`, `UV_PYTHON_INSTALL_DIR=/env/python`, `UV_LINK_MODE=copy`. For commands also `UV_NO_SYNC=1`, `UV_OFFLINE=1`, `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUNBUFFERED=1`, `PYTHONPATH=/project:/project/src` and a `PATH` starting with `/env/venv/bin`. Commands start in `/project`, setup in `/env/list`.
- One lock covers removing the old container, reading the package list, emptying `/envs/<id>`, and starting the new one. Waiting happens outside it. Removing first means no running command can swap a file while it is read.
- Setup's command is the uv commands and `touch /env/ready`, joined with ` && `.
- `init=True`, so leftover child processes are cleaned up. Log size limit for every container: `LogConfig` `json-file`, `max-size` `10m`, `max-file` `2`, so output cannot fill the disk.
- Output: decode with `errors="replace"`, look for connection messages, then keep the first 5,000 and last 15,000 characters. Connection messages: `Temporary failure in name resolution`, `Name or service not known`, `No address associated with hostname`, `Network is unreachable`, `Could not resolve host`, `Failed to establish a new connection`.
- The connection note applies to commands, not setup.
- Always remove the container afterwards; ignore `NotFound` there.
- `run_python` changes only to add the label, the log limit, `errors="replace"`, and to treat `ReadTimeout` as a timeout too.

- [ ] **Step 4: Run all tests**

Run: `uv run pytest -v`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/harness/sandbox.py tests/test_sandbox.py
git commit -m "feat: set up a copy and run commands in a sandbox"
```

---

### Task 3: The service, and calling it

**Files:**
- Create: `src/harness/sandbox_service.py`, `src/harness/sandbox_client.py`
- Modify: `src/harness/tool_definitions.py`, `src/harness/api.py`, `pyproject.toml`, `uv.lock`
- Test: `tests/test_sandbox_service.py`, `tests/test_api.py`

**Interfaces:**
- Consumes: `set_up`, `run_command`, `run_python`, `remove_leftovers`, `Result` from Task 2.
- Produces: in `sandbox_client.py`, functions with the same names and types: `set_up(copy_id) -> Result`, `run_command(copy_id, command) -> Result`, `run_python(code) -> str`. All raise `SandboxError`. Piece 5 will use them. It must not import `sandbox.py`.
- Service requests, all `POST` with JSON: `/setup` `{"copy_id"}`, `/run` `{"copy_id", "command"}`, `/python` `{"code"}` giving `{"output"}`. A `SandboxError` becomes status 400 with `{"detail": message}`.

- [ ] **Step 1: Write the failing tests**

`tests/test_sandbox_service.py`. `TestClient` is an `httpx.Client`, so the real client can talk to the real service without a network:

```python
import httpx
import pytest
from fastapi.testclient import TestClient

import harness.sandbox_client as sandbox_client
import harness.sandbox_service as service
import harness.tool_definitions as tool_definitions
from harness.python_project import SandboxError

RESULT = {"passed": True, "exit_code": 0, "output": "ok"}


@pytest.fixture
def connected(monkeypatch):
    cleaned = []
    monkeypatch.setattr(service, "remove_leftovers", lambda: cleaned.append(1))
    with TestClient(service.app, raise_server_exceptions=False) as client:
        assert cleaned == [1]  # leftovers go when the service starts
        monkeypatch.setattr(sandbox_client, "_http", client)
        yield


def test_requests_reach_the_sandbox(connected, monkeypatch):
    monkeypatch.setattr(service, "set_up", lambda copy_id: {**RESULT, "output": copy_id})
    monkeypatch.setattr(service, "run_command", lambda copy_id, command: {**RESULT, "output": f"{copy_id} {command}"})
    monkeypatch.setattr(service, "run_python", lambda code: f"ran {code}")
    assert sandbox_client.set_up("ab12cd34") == {**RESULT, "output": "ab12cd34"}
    assert sandbox_client.run_command("ab12cd34", "pytest") == {**RESULT, "output": "ab12cd34 pytest"}
    assert tool_definitions.run_python("1") == "ran 1"


def test_refusals_come_back_as_they_are(connected, monkeypatch):
    def refuse(copy_id):
        raise SandboxError("the reason")

    monkeypatch.setattr(service, "set_up", refuse)
    with pytest.raises(SandboxError, match="^the reason$"):
        sandbox_client.set_up("ab12cd34")


def test_unexpected_failure_is_explained(connected, monkeypatch):
    monkeypatch.setattr(service, "set_up", lambda copy_id: 1 / 0)
    with pytest.raises(SandboxError, match="sandbox service failed"):
        sandbox_client.set_up("ab12cd34")


def test_service_down_does_not_end_the_task(monkeypatch):
    def down(request):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(sandbox_client, "_http",
                        httpx.Client(transport=httpx.MockTransport(down), base_url="http://sandbox"))
    call = {"function": {"name": "run_python", "arguments": '{"code": "1"}'}}
    assert tool_definitions.execute_tool_call(call).startswith("Error: Could not reach the sandbox service")
```

Add to `tests/test_api.py`, importing `SandboxError`:

```python
def test_setup_and_run_show_the_result(api, client, monkeypatch):
    monkeypatch.setattr(api, "set_up", lambda copy_id: {"passed": True, "exit_code": 0, "output": "installed"})
    monkeypatch.setattr(api, "run_command",
                        lambda copy_id, command: {"passed": False, "exit_code": 1, "output": f"{command} failed"})
    assert client.post("/copies/ab12cd34/setup").text == "Passed (exit code 0)\n\ninstalled"
    assert client.post("/copies/ab12cd34/run", params={"command": "pytest"}).text == (
        "Failed (exit code 1)\n\npytest failed")


def test_command_stopped_for_time_has_no_exit_code(api, client, monkeypatch):
    monkeypatch.setattr(api, "run_command",
                        lambda copy_id, command: {"passed": False, "exit_code": None, "output": "slow"})
    assert client.post("/copies/ab12cd34/run", params={"command": "x"}).text == "Failed\n\nslow"


def test_sandbox_refusals_explain_themselves(api, client, monkeypatch):
    def refuse(copy_id):
        raise SandboxError("the reason")

    monkeypatch.setattr(api, "set_up", refuse)
    response = client.post("/copies/ab12cd34/setup")
    assert (response.status_code, response.json()) == (400, {"detail": "the reason"})
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_sandbox_service.py tests/test_api.py -v`
Expected: failures, because the two new modules and the API actions do not exist

- [ ] **Step 3: Write the service, the client and the actions**

- `sandbox_service.py`: three ordinary `def` endpoints, so a slow command does not block others. `remove_leftovers` runs in the app's `lifespan`.
- `sandbox_client.py`: a module-level `_http = httpx.Client(base_url=...)`, from the `SANDBOX_URL` environment variable, default `http://sandbox:8000`. Time limits for one request: setup 15 minutes, the others 6. These outlast the service's own limits and leave time for a first image download.
- Messages: `Could not reach the sandbox service. Is it running?` when the connection fails or times out; `The sandbox service failed. Its log says why.` for any status other than 200 and 400.
- `tool_definitions.py`: import `run_python` from `.sandbox_client` instead of `.sandbox`.
- `api.py`: `POST /copies/{copy_id}/setup` and `POST /copies/{copy_id}/run?command=`, both plain text, `command` defaulting to `pytest`. Extend the error handling to `SandboxError`.
- `uv add httpx`: already installed through FastAPI, but now used directly.

- [ ] **Step 4: Run all tests**

Run: `uv run pytest -v`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/harness tests pyproject.toml uv.lock
git commit -m "feat: move sandboxes into their own service"
```

---

### Task 4: Connect it, and try it

**Files:**
- Modify: `compose.yaml`, `README.md`, `docs/superpowers/specs/2026-12-20-sandbox-service-design.md`
- Modify locally, outside git: the project instructions file

- [ ] **Step 1: Change `compose.yaml`**

- New `sandbox` service: same build; command `uv run --no-sync fastapi run src/harness/sandbox_service.py`; the Docker socket, `copies:/copies:ro` and `envs:/envs`; only the new `sandbox` network; no ports, no `env_file`; `restart: unless-stopped`.
- `worker`: remove the Docker socket. `worker` and `api`: networks `default` and `sandbox`, and `depends_on` the `sandbox` service.
- Network `sandbox` with `internal: true`. Volumes `copies` and `envs` with fixed names `harness_copies` and `harness_envs`, because `sandbox.py` names them.

- [ ] **Step 2: Update the docs**

- `README.md`: add set up and run to "Run it", with the limits. Replace "Security trade-off: the Docker socket": only the sandbox service has the socket, what it accepts, what limits a sandbox, why setup uses only ready-built packages, and what is still not covered (a flaw in the service itself or in Docker).
- Project instructions file: workers no longer hold the socket; the `sandbox` service does.

- [ ] **Step 3: Try it for real**

Use a practice project in a Windows folder with a `src` folder, `pytest` in its `dev` group, one passing and one failing test. Pass `PROJECT_DIR` for this run only. Check the database has no unfinished tasks before starting workers. Then run `docker compose up --build -d` and check:

1. Make a copy, set it up, run `pytest`. Expected: `Failed (exit code 1)`, one passed and one failed. Run only the passing test: `Passed (exit code 0)`.
2. Run `pytest` before setup on a second copy. Expected: "Set up this copy first".
3. Run `touch .git/x`, `touch /env/x`, and Python opening `https://pypi.org`. Expected: all fail, the last with the no-internet note.
4. Run `sleep 400`. While it runs, run `echo hi`. Expected: the second passes and the first says a newer command replaced it. Then let a `sleep 400` finish: stopped after 5 minutes.
5. Run a Python command that takes 3 GB of memory. Expected: the out of memory message.
6. Set up projects whose lists contain `-e .`, and `docopt` (source only). Expected: a refusal naming the line, and uv's message naming the package.
7. Kill the `sandbox` container during a `sleep`, then start it. Expected: no `sandbox-*` container left.
8. `docker compose exec worker ls /var/run/docker.sock`. Expected: no such file. From `sandbox`, connecting to `db:5432` fails.
9. Show changes on the copy. Expected: nothing the test runs left behind.
10. Submit one task that uses `run_python`. Expected: the right answer. Uses about 2 Groq requests.

Record anything surprising under "Learned" in the spec. Remove the practice copies, containers and volumes made for the trial.

- [ ] **Step 4: Run all tests, then commit**

Run: `uv run pytest -v`
Expected: all pass

```bash
git add compose.yaml README.md docs/superpowers/specs/2026-12-20-sandbox-service-design.md
git commit -m "feat: give the Docker socket only to the sandbox service"
```
