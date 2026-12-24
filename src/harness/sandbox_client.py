"""Ask the sandbox service to run things. The API and workers use this instead of Docker."""
import os
from typing import TYPE_CHECKING

import httpx

from .python_project import SandboxBusy, SandboxError, SandboxUnavailable

if TYPE_CHECKING:
    from .sandbox import Result

_http = httpx.Client(base_url=os.environ.get("SANDBOX_URL", "http://sandbox:8000"))


def _ask(path: str, minutes: int, **body):
    # Longer than the service's own limits, leaving time for a first image download.
    try:
        response = _http.post(path, json=body, timeout=minutes * 60)
    except httpx.TransportError:
        raise SandboxUnavailable("Could not reach the sandbox service. Is it running?") from None
    if response.status_code == 400:
        raise SandboxError(response.json()["detail"])
    if response.status_code == 409:
        raise SandboxBusy(response.json()["detail"])
    if response.status_code != 200:
        raise SandboxUnavailable("The sandbox service failed. Its log says why.")
    return response.json()


def set_up(copy_id: str, relock: bool = False) -> "Result":
    return _ask("/setup", 15, copy_id=copy_id, relock=relock)


def run_command(copy_id: str, command: str, internet: bool = False, key: str | None = None) -> "Result":
    return _ask("/run", 6, copy_id=copy_id, command=command, internet=internet, key=key)


def stop(copy_id: str) -> None:
    _ask("/stop", 1, copy_id=copy_id)


def remove_packages(copy_id: str) -> None:
    _ask("/remove-packages", 1, copy_id=copy_id)


def save_key(name: str, value: str, websites: list[str]) -> None:
    _ask("/keys/save", 1, name=name, value=value, websites=websites)


def list_keys() -> dict[str, list[str]]:
    """Each saved name with its websites. Nothing gives a value back."""
    return _ask("/keys/list", 1)


def remove_key(name: str) -> None:
    _ask("/keys/remove", 1, name=name)


def as_text(
result: "Result") -> str:
    code = "" if result["exit_code"] is None else f" (exit code {result['exit_code']})"
    return f"{'Passed' if result['passed'] else 'Failed'}{code}\n\n{result['output']}"


def run_python(code: str) -> str:
    return _ask("/python", 6, code=code)["output"]
