"""Start the containers that run untrusted code. Only sandbox_service.py uses this: it needs the Docker socket."""
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import TypedDict

import docker
import requests
from docker.types import LogConfig, Mount

from . import door, keys
from .python_project import SandboxBusy, SandboxError, clean_package_list

COPIES = Path("/copies")
ENVS = Path("/envs")  # each copy's installed packages
# A second stack on the same computer needs its own five names. The defaults match compose.yaml.
COPIES_VOLUME = os.environ.get("COPIES_VOLUME", "harness_copies")
ENVS_VOLUME = os.environ.get("ENVS_VOLUME", "harness_envs")
FENCED_NETWORK = os.environ.get("FENCED_NETWORK", "harness_fenced")  # the door is its only way out

IMAGE = "ghcr.io/astral-sh/uv:python3.13-trixie"
KEYED_NETWORK = os.environ.get("KEYED_NETWORK", "harness_keyed")  # key-door is its only way out
WEBSITES = Path("/allowed/websites")  # what key-door opens, one per line
LABEL = os.environ.get("SANDBOX_LABEL", "harness.sandbox")
SETUP_MINUTES = 10
COMMAND_MINUTES = 5
KEEP_START, KEEP_END = 5_000, 15_000  # characters of output

NO_INTERNET = re.compile("Temporary failure in name resolution|Name or service not known|"
                         "No address associated with hostname|Network is unreachable|Could not resolve host|"
                         "Failed to establish a new connection|Could not resolve proxy|CONNECT tunnel failed|"
                         + "|".join((door.REFUSED, door.UNKNOWN, door.NO_ANSWER, door.NOT_LISTED)), re.IGNORECASE)
OFFLINE_NOTE = ("This sandbox has no internet, so this may not be a bug in the code. "
                "The Coder can use run_with_internet.")
ONLINE_NOTE = ("Internet goes through a proxy here. Private addresses, programs that ignore the proxy, and connections "
               "that are not web requests do not work, so this may not be a bug in the code.")
TIMEOUTS = (requests.exceptions.ConnectionError, requests.exceptions.Timeout)  # what wait() raises

UV = {
    "UV_PROJECT_ENVIRONMENT": "/env/venv",
    "VIRTUAL_ENV": "/env/venv",
    "UV_PYTHON_INSTALL_DIR": "/env/python",
    "UV_LINK_MODE": "copy",
}


def _proxy(host: str) -> dict[str, str]:
    proxy, own = f"http://{host}:{door.PORT}", "localhost,127.0.0.1"
    return {"HTTP_PROXY": proxy, "HTTPS_PROXY": proxy, "http_proxy": proxy, "https_proxy": proxy,
            "NO_PROXY": own, "no_proxy": own}  # programs disagree on upper or lower case


PROXY = _proxy("door")

_starting = threading.Lock()
_using_a_key = threading.Lock()  # one at a time, or a command could use another's websites
_current = {}  # container name -> the newest container with that name


class Result(TypedDict):
    passed: bool
    exit_code: int | None  # None when it was stopped for time
    output: str


def _log_limit() -> LogConfig:
    return LogConfig(type="json-file", config={"max-size": "10m", "max-file": "2"})


def _mount(target: str, volume: str, subpath: str, read_only: bool) -> Mount:
    mount = Mount(target, volume, type="volume", read_only=read_only)
    mount["VolumeOptions"] = {"Subpath": subpath}  # the docker package has no option for this
    return mount


def _check_copy(copy_id: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{8}", copy_id) or not (COPIES / copy_id / ".git").is_dir():
        raise SandboxError("There is no copy with that ID.")


def _remove(container) -> None:
    try:
        container.remove(force=True)
    except docker.errors.NotFound:
        pass
    except docker.errors.APIError as error:
        if error.status_code != 409:  # 409: something else is already removing it
            raise


def _remove_old(client, copy_id: str) -> None:
    name = f"sandbox-{copy_id}"
    _current.pop(name, None)  # first, so the old command's caller is told it was replaced
    try:
        _remove(client.containers.get(name))
        for _ in range(100):  # its name is free only once it is fully gone
            client.containers.get(name)
            time.sleep(0.1)
    except docker.errors.NotFound:
        pass


def _start(client, copy_id: str, command: str, **options):
    name = f"sandbox-{copy_id}"
    _current[name] = client.containers.run(
        IMAGE,
        ["sh", "-c", command],
        name=name,
        labels=[LABEL],
        detach=True,
        init=True,
        mem_limit="2g",
        memswap_limit="2g",
        nano_cpus=2_000_000_000,
        pids_limit=256,
        cap_drop=["ALL"],
        security_opt=["no-new-privileges"],
        log_config=_log_limit(),
        **options,
    )
    return _current[name]


def _finish(copy_id: str, container, minutes: int, connection_note: str | None,
            secret: tuple[str, str] | None = None) -> Result:
    name = f"sandbox-{copy_id}"
    replaced = SandboxError("This was stopped because a newer command was started in the same copy.")
    try:
        try:
            exit_code = container.wait(timeout=minutes * 60)["StatusCode"]
        except TIMEOUTS:
            exit_code = None
        output = container.logs(stdout=True, stderr=True).decode("utf-8", errors="replace")
        if secret:
            output = keys.hide(output, *secret)  # before anything is cut, or half a key could be left
        container.reload()
        out_of_memory = container.attrs["State"]["OOMKilled"]
        if _current.get(name) is not container:
            raise replaced
    except docker.errors.APIError as error:
        if isinstance(error, docker.errors.NotFound) or _current.get(name) is not container:
            raise replaced from None
        raise
    finally:
        _remove(container)

    notes = []
    if exit_code is None:
        notes.append(f"It was stopped after {minutes} minutes.")
    elif exit_code != 0 and out_of_memory:
        notes.append("It ran out of memory (2 GB).")
    connection_failed = NO_INTERNET.search(output)  # before cutting, so the message is not lost with the middle
    cut = len(output) - KEEP_START - KEEP_END
    if cut > 0:
        output = f"{output[:KEEP_START]}\n[... {cut} characters cut ...]\n{output[-KEEP_END:]}"
    if connection_note and connection_failed:  # also if it "passed": a command can hide its own errors
        notes.append(connection_note)
    return {"passed": exit_code == 0, "exit_code": exit_code, "output": "\n\n".join([output, *notes])}


def set_up(copy_id: str, relock: bool = False) -> Result:
    """Install the packages the copy's project lists. The container sees the list, never the code."""
    _check_copy(copy_id)
    client = docker.from_env()
    with _starting:
        _remove_old(client, copy_id)  # first, so nothing can change the files while they are read
        files, commands = clean_package_list(COPIES / copy_id, relock=relock)
        env = ENVS / copy_id
        if env.exists():
            (env / "ready").unlink(missing_ok=True)  # first, in case deleting the rest is interrupted
            shutil.rmtree(env)
        (env / "list").mkdir(parents=True)
        for name, text in files.items():
            (env / "list" / name).write_text(text, encoding="utf-8")
        # Nothing may start the installed Python here: a package can run code when it starts.
        container = _start(
            client, copy_id, " && ".join([*commands, "touch /env/ready"]),
            network_mode=FENCED_NETWORK,
            working_dir="/env/list",
            environment={**UV, **PROXY},
            mounts=[_mount("/env", ENVS_VOLUME, copy_id, read_only=False)],
        )
    return _finish(copy_id, container, SETUP_MINUTES, None)


def clear_websites() -> None:
    _allow_websites([])


def _allow_websites(websites: list[str]) -> None:
    new = WEBSITES.with_name("websites.new")
    new.write_text("".join(f"{website}\n" for website in websites), encoding="utf-8")
    os.replace(new, WEBSITES)


def run_command(copy_id: str, command: str, internet: bool = False, key: str | None = None) -> Result:
    """Run a command in the copy. Its .git and packages are read-only. With internet, only through the door.
    With a key, only to that key's websites, and all of the project is read-only so the key cannot reach a file."""
    _check_copy(copy_id)
    if key is None:
        return _run(copy_id, command, FENCED_NETWORK if internet else "none", PROXY if internet else {},
                    ONLINE_NOTE if internet else OFFLINE_NOTE)
    value, websites = keys.find_key(key)
    if not _using_a_key.acquire(blocking=False):  # never waits: a waiting command could outlive the worker that asked
        raise SandboxBusy("Another command with a key is running. Try again when it has ended.")
    try:
        _allow_websites(websites)
        return _run(copy_id, command, KEYED_NETWORK, _proxy("key-door"),
                    f"A command with {key} reaches only {', '.join(websites)}, and only by https through the proxy. "
                    "This may not be a bug in the code.", (key, value))
    finally:
        try:
            clear_websites()
        finally:
            _using_a_key.release()


def _run(copy_id: str, command: str, network: str, proxy: dict, note: str,
         secret: tuple[str, str] | None = None) -> Result:
    client = docker.from_env()
    with _starting:
        if not (ENVS / copy_id / "ready").exists():
            raise SandboxError("Set up this copy first, so its packages are installed.")
        _remove_old(client, copy_id)
        container = _start(
            client, copy_id, command,
            network_mode=network,
            working_dir="/project",
            environment={
                **UV,
                **proxy,
                "UV_NO_SYNC": "1",
                "UV_OFFLINE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",  # __pycache__ could appear as a change to approve
                "PYTHONUNBUFFERED": "1",
                "PYTHONPATH": "/project:/project/src",  # the project itself is not installed
                "PATH": "/env/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                **(dict([secret]) if secret else {}),
            },
            mounts=[
                _mount("/project", COPIES_VOLUME, copy_id, read_only=secret is not None),
                _mount("/project/.git", COPIES_VOLUME, f"{copy_id}/.git", read_only=True),
                _mount("/env", ENVS_VOLUME, copy_id, read_only=True),
            ],
        )
    return _finish(copy_id, container, COMMAND_MINUTES, note, secret)


def stop(copy_id: str) -> None:
    """Stop any command still running in the copy."""
    _check_copy(copy_id)
    client = docker.from_env()
    with _starting:
        _remove_old(client, copy_id)


def remove_packages(copy_id: str) -> None:
    """Stop any command and delete the installed packages. The copy itself may already be gone."""
    if not re.fullmatch(r"[0-9a-f]{8}", copy_id):
        raise SandboxError("There is no copy with that ID.")
    client = docker.from_env()
    with _starting:
        _remove_old(client, copy_id)
        shutil.rmtree(ENVS / copy_id, ignore_errors=True)


def remove_leftovers() -> None:

    """Remove sandboxes left running when the service last stopped."""
    for container in docker.from_env().containers.list(all=True, filters={"label": LABEL}):
        _remove(container)


def run_python(code):
    client = docker.from_env()
    container = client.containers.run(
        "python:3.12-slim",
        ["python", "-u", "-c", code],
        labels=[LABEL],
        detach=True,
        network_mode="none",
        mem_limit="256m",
        memswap_limit="256m",
        nano_cpus=1_000_000_000,
        log_config=_log_limit(),
    )
    try:
        status = container.wait(timeout=10)["StatusCode"]
        output = container.logs(stdout=True, stderr=True).decode("utf-8", errors="replace")
        # "Error:" prefix is what the logger in conversation.py detects
        return output if status == 0 else f"Error: exit {status}\n{output}"
    except TIMEOUTS:
        return (
            "Error: code timed out after 10 seconds and was stopped. "
            "Check for infinite loops or make the code do less work."
        )
    finally:
        container.remove(force=True)
