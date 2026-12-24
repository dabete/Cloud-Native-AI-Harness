import docker
import pytest
import requests

import harness.sandbox as sandbox
from harness.python_project import SandboxBusy, SandboxError

ID = "ab12cd34"


def conflict():
    """Docker's answer while a container is already being removed."""
    response = requests.Response()
    response.status_code = 409
    return docker.errors.APIError("removal is already in progress", response=response)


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
        if name not in self.existing or self.existing[name].removed:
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


def check_fenced(options):
    """The door is the only way out, and a program's calls to its own server do not go there."""
    assert options["network_mode"] == "harness_fenced"
    env = options["environment"]
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        assert env[name] == "http://door:3128"
    assert env["NO_PROXY"] == env["no_proxy"] == "localhost,127.0.0.1"


def test_command_is_shut_in(ready):
    assert sandbox.run_command(ID, "pytest -q") == {"passed": True, "exit_code": 0, "output": "ok"}
    [(_, command, options)] = ready.started
    assert command == ["sh", "-c", "pytest -q"]
    check_limits(options)
    assert options["network_mode"] == "none"
    assert not [name for name in options["environment"] if "proxy" in name.lower()]
    assert mounts(options) == {"/project": ("harness_copies", ID, False),
                               "/project/.git": ("harness_copies", f"{ID}/.git", True),
                               "/env": ("harness_envs", ID, True)}
    assert (ready.next.waited, ready.next.removed) == (300, True)


def test_allowed_command_goes_through_the_door(ready):
    assert sandbox.run_command(ID, "curl x", internet=True)["passed"]
    [(_, command, options)] = ready.started
    assert command == ["sh", "-c", "curl x"]
    check_limits(options)
    check_fenced(options)
    assert mounts(options) == {"/project": ("harness_copies", ID, False),
                               "/project/.git": ("harness_copies", f"{ID}/.git", True),
                               "/env": ("harness_envs", ID, True)}
    assert ready.next.waited == 300


def test_setup_never_sees_the_copy(fake, tmp_path):
    old = tmp_path / "envs" / ID
    old.mkdir()
    (old / "ready").touch()
    assert sandbox.set_up(ID)["passed"]
    [(_, command, options)] = fake.started
    check_limits(options)
    check_fenced(options)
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
     "This sandbox has no internet, so this may not be a bug in the code. The Coder can use run_with_internet."),
])
def test_failures_are_explained(ready, container, message):
    ready.next = container
    result = sandbox.run_command(ID, "pytest")
    assert not result["passed"] and message in result["output"]


@pytest.mark.parametrize("output", [b"Tunnel connection failed: 403 Private address refused",
                                    b"Network is unreachable", b"Could not resolve proxy: door",
                                    b"curl: (56) CONNECT tunnel failed, response 403",
                                    b"HTTP Error 403: Unknown website name", b"HTTP Error 502: Could not connect"])
def test_failed_connection_through_the_door_is_explained(ready, output):
    ready.next = FakeContainer(1, output)
    assert sandbox.run_command(ID, "curl x", internet=True)["output"].endswith(
        "Internet goes through a proxy here. Private addresses, programs that ignore the proxy, and connections "
        "that are not web requests do not work, so this may not be a bug in the code.")


def test_connection_note_even_if_the_command_hides_the_failure(ready):
    ready.next = FakeContainer(0, b"Error: Temporary failure in name resolution")
    assert "run_with_internet" in sandbox.run_command(ID, "python try.py")["output"]
    ready.next = FakeContainer(0, b"3 passed")
    assert sandbox.run_command(ID, "pytest")["output"] == "3 passed"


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


def test_replaced_command_says_so_while_docker_is_still_removing_it(ready):
    """The new command removes the old container while the old caller is reading its result."""
    old, new = FakeContainer(137), FakeContainer(output=b"new")
    ready.next = ready.existing[f"sandbox-{ID}"] = old

    def replaced_now(**options):
        ready.next = new
        assert sandbox.run_command(ID, "echo new")["output"] == "new"
        raise conflict()

    def already_going(force):
        if old.removed:
            raise conflict()
        old.removed = True

    old.logs, old.remove = replaced_now, already_going
    with pytest.raises(SandboxError, match="newer command"):
        sandbox.run_command(ID, "sleep 50")


def test_old_command_is_told_before_the_new_one_has_started(ready):
    """Between removing the old container and starting the new one, the old one no longer counts."""
    old = FakeContainer()
    ready.next = old
    ready.existing[f"sandbox-{ID}"] = old

    def logs(**options):
        with sandbox._starting:
            sandbox._remove_old(ready, ID)
        raise conflict()

    old.logs = logs
    with pytest.raises(SandboxError, match="newer command"):
        sandbox.run_command(ID, "sleep 50")


def test_new_command_waits_for_a_container_already_being_removed(ready, monkeypatch):
    old = ready.existing[f"sandbox-{ID}"] = FakeContainer()

    def already_going(force):
        raise conflict()

    old.remove = already_going
    monkeypatch.setattr(sandbox.time, "sleep", lambda seconds: setattr(old, "removed", True))
    assert sandbox.run_command(ID, "pytest")["passed"]


def test_interrupted_setup_is_not_left_ready(ready, monkeypatch):
    def crash(path):
        raise KeyboardInterrupt

    monkeypatch.setattr(sandbox.shutil, "rmtree", crash)
    with pytest.raises(KeyboardInterrupt):
        sandbox.set_up(ID)
    assert not (sandbox.ENVS / ID / "ready").exists()


def test_stop_removes_a_running_command(ready):
    old = ready.existing[f"sandbox-{ID}"] = FakeContainer()
    sandbox.stop(ID)
    assert old.removed and ready.started == []


def test_remove_packages_stops_and_deletes(ready, tmp_path):
    old = ready.existing[f"sandbox-{ID}"] = FakeContainer()
    sandbox.remove_packages(ID)
    assert old.removed and not (tmp_path / "envs" / ID).exists()
    sandbox.remove_packages(ID)  # already gone
    with pytest.raises(SandboxError, match="no copy with that ID"):
        sandbox.remove_packages("../x")


def test_setup_can_leave_the_lock_open(fake, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(sandbox, "clean_package_list", lambda copy, relock=False: seen.append(relock) or (
        {"requirements.txt": "pytest\n"}, ["true"]))
    sandbox.set_up(ID, relock=True)
    assert seen == [True]


SECRET = "sk-Test+Secret/1234=="


@pytest.fixture
def saved_key(monkeypatch, tmp_path):
    (tmp_path / "keys").mkdir()
    (tmp_path / "allowed").mkdir()
    monkeypatch.setattr(sandbox.keys, "KEYS", tmp_path / "keys")
    monkeypatch.setattr(sandbox, "WEBSITES", tmp_path / "allowed" / "websites")
    sandbox.keys.save_key("WEATHER_KEY", SECRET, ["api.weather.com", "weather.com"])
    return tmp_path / "allowed" / "websites"


def during(container, action):
    """Do this while the command runs."""
    wait = container.wait

    def busy(timeout):
        action()
        return wait(timeout)

    container.wait = busy


def test_command_with_a_key(ready, saved_key):
    listed = []
    during(ready.next, lambda: listed.append(saved_key.read_text()))
    assert sandbox.run_command(ID, "python x.py", key="WEATHER_KEY")["passed"]
    [(_, command, options)] = ready.started
    check_limits(options)
    assert command == ["sh", "-c", "python x.py"] and options["network_mode"] == "harness_keyed"
    env = options["environment"]
    assert env["WEATHER_KEY"] == SECRET
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        assert env[name] == "http://key-door:3128"
    assert mounts(options) == {"/project": ("harness_copies", ID, True),  # so the key cannot reach a file
                               "/project/.git": ("harness_copies", f"{ID}/.git", True),
                               "/env": ("harness_envs", ID, True)}
    assert listed == ["api.weather.com\nweather.com\n"] and saved_key.read_text() == ""


def test_no_other_container_gets_a_key(ready, saved_key):
    sandbox.run_command(ID, "a", key="WEATHER_KEY")
    sandbox.run_command(ID, "b")
    sandbox.run_command(ID, "c", internet=True)
    sandbox.set_up(ID)
    sandbox.run_python("1")
    assert [SECRET in repr(options) for _, _, options in ready.started] == [True, False, False, False, False]


def test_every_name_the_sandbox_sets_is_reserved(ready, saved_key):
    sandbox.run_command(ID, "a", key="WEATHER_KEY")
    names = {name for name in ready.started[0][2]["environment"] if name.isupper()}
    assert names - {"WEATHER_KEY"} == sandbox.keys.RESERVED


@pytest.mark.parametrize("before", range(4_975, 5_001))
def test_no_part_of_a_key_survives_a_cut(ready, saved_key, before):
    ready.next = FakeContainer(0, b"." * before + SECRET.encode() + b"," * 30_000)
    output = sandbox.run_command(ID, "a", key="WEATHER_KEY")["output"]
    assert "characters cut" in output
    assert not [i for i in range(len(SECRET) - 3) if SECRET[i:i + 4] in output]


def test_websites_are_cleared_when_it_fails(ready, saved_key, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(ready, "run", lambda *args, **options: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            sandbox.run_command(ID, "a", key="WEATHER_KEY")
    assert saved_key.read_text() == ""
    assert sandbox.run_command(ID, "a", key="WEATHER_KEY")["passed"]


def test_second_key_command_is_refused_at_once(ready, saved_key, tmp_path):
    other = "ef56ab78"
    (tmp_path / "copies" / other / ".git").mkdir(parents=True)
    (tmp_path / "envs" / other).mkdir()
    (tmp_path / "envs" / other / "ready").touch()
    sandbox.keys.save_key("OTHER_KEY", SECRET, ["other.com"])

    def second():
        with pytest.raises(SandboxBusy):
            sandbox.run_command(other, "b", key="OTHER_KEY")
        assert saved_key.read_text() == "api.weather.com\nweather.com\n"

    during(ready.next, second)
    assert sandbox.run_command(ID, "a", key="WEATHER_KEY")["passed"]
    assert len(ready.started) == 1


def test_unknown_key_starts_nothing(ready, saved_key):
    with pytest.raises(SandboxError, match="no saved key"):
        sandbox.run_command(ID, "a", key="OTHER_KEY")
    assert ready.started == [] and not saved_key.exists()


def test_refused_website_is_explained(ready, saved_key):
    ready.next = FakeContainer(1, b"Tunnel connection failed: 403 Website not saved with this key")
    assert sandbox.run_command(ID, "a", key="WEATHER_KEY")["output"].endswith(
        "A command with WEATHER_KEY reaches only api.weather.com, weather.com, and only by https through the proxy. "
        "This may not be a bug in the code.")
