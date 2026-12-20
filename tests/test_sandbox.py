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
