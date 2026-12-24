"""The user's API keys. Only the sandbox service opens the file; everything else works with a key's name."""
import json
import os
import re
import threading
from pathlib import Path
from urllib.parse import quote

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .python_project import SandboxError

KEYS = Path("/keys")
SHORTEST, LONGEST = 8, 4_000  # hiding a very short value would garble normal output
RESERVED = frozenset({  # what sandbox.py sets for a command
    "PATH", "VIRTUAL_ENV", "PYTHONPATH", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE", "UV_PROJECT_ENVIRONMENT",
    "UV_PYTHON_INSTALL_DIR", "UV_LINK_MODE", "UV_NO_SYNC", "UV_OFFLINE", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"})
WEBSITE = re.compile(r"([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]([a-z0-9-]*[a-z0-9])?")  # ends in a letter: no IP address

_changing = threading.Lock()


# No message here repeats what the user typed: a key pasted in the wrong place would be shown.

def check_name(name: str) -> None:
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
        raise SandboxError("A key's name has only capital letters, digits and _, and starts with a letter.")
    if name in RESERVED:
        raise SandboxError("The sandbox already uses that name. Choose another one for the key.")


def _read() -> dict:
    try:
        return json.loads((KEYS / "keys.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _write(saved: dict) -> None:
    new = KEYS / "keys.json.new"
    new.write_text(json.dumps(saved), encoding="utf-8")
    os.replace(new, KEYS / "keys.json")  # in one step, so a crash cannot lose the other keys


def save_key(name: str, value: str, websites: list[str]) -> None:
    check_name(name)
    if not re.fullmatch(rf"[!-~]{{{SHORTEST},{LONGEST}}}", value):
        raise SandboxError(f"A key's value has {SHORTEST} to {LONGEST:,} characters: letters, digits and signs, "
                           "without spaces.")
    websites = [website.lower() for website in websites]
    if not websites or not all(WEBSITE.fullmatch(website) for website in websites):
        raise SandboxError("Give at least one website as a plain name, such as api.example.com: "
                           "no https://, path, port, * or IP address.")
    with _changing:
        _write({**_read(), name: {"value": value, "websites": websites}})


def list_keys() -> dict[str, list[str]]:
    """Each name with its websites."""
    return {name: key["websites"] for name, key in sorted(_read().items())}


def remove_key(name: str) -> None:
    with _changing:
        saved = _read()
        if saved.pop(name, None) is None:
            raise SandboxError("There is no saved key with that name.")
        _write(saved)


def find_key(name: str) -> tuple[str, list[str]]:
    """The value and the websites."""
    key = _read().get(name)
    if key is None:
        raise SandboxError("There is no saved key with that name.")
    return key["value"], key["websites"]


def hide(text: str, name: str, value: str) -> str:
    """The text without the key, as it is or as written in a web address. A key disguised in another way gets through."""
    for form in sorted({value, quote(value), quote(value, safe="")}, key=len, reverse=True):
        text = text.replace(form, f"[{name} hidden]")
    return text


def explain_mistake(request: Request, error: RequestValidationError) -> JSONResponse:
    """FastAPI's own answer to a request it cannot read repeats what was sent, which could be a key."""
    return JSONResponse({"detail": [{part: problem[part] for part in ("loc", "msg", "type")}
                                    for problem in error.errors()]}, status_code=422)
