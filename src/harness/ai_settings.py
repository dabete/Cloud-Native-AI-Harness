"""Which AI the Coder uses. The settings are one database row, given here as a dict: the functions change it."""
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GROQ_MODEL = "openai/gpt-oss-20b"
DEFAULT_MESSAGE_TOKENS = 6_000  # Groq's free tier refuses more than 8000
FEWEST, MOST = 4_000, 1_000_000  # with fewer, the longest task no longer fits beside the tools
IN_ENV = ("AI_BASE_URL", "AI_API_KEY", "AI_MODEL", "GROQ_API_KEY", "AI_MESSAGE_TOKENS")


class SettingsError(Exception):
    """The message is shown to the user, and never repeats what they typed: it could be a key."""


@dataclass(frozen=True)
class AISettings:
    address: str
    key: str = field(repr=False)  # "" when the AI needs none
    model: str
    message_tokens: int = DEFAULT_MESSAGE_TOKENS


def _hash(values: list) -> str:
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def from_env(env: Mapping[str, str]) -> AISettings | None:
    """The AI settings in .env, or None when it has none."""
    # Docker Compose passes unset variables as empty strings, so "" counts as missing
    base_url, key, model, groq_key, size = (env.get(name) or None for name in IN_ENV)
    if not any((base_url, key, model, groq_key, size)):
        return None
    try:
        message_tokens = int(size or DEFAULT_MESSAGE_TOKENS)
    except ValueError:
        message_tokens = 0
    if not FEWEST <= message_tokens <= MOST:
        raise SettingsError(f"AI_MESSAGE_TOKENS in the .env file must be a number from {FEWEST:,} to {MOST:,}.")
    if base_url is None:
        # Groq's key must never go to another address, so it is only used with Groq's own
        key = key or groq_key
        if key is None:
            raise SettingsError("AI_API_KEY is missing: add it to the .env file")
        return AISettings(GROQ_BASE_URL, key, model or GROQ_MODEL, message_tokens)
    if model is None:
        raise SettingsError("AI_MODEL is missing: add it to the .env file")
    try:
        _check_address(base_url)
    except SettingsError as error:
        raise SettingsError(f"AI_BASE_URL in the .env file cannot be used. {error}") from None
    return AISettings(base_url, key or "", model, message_tokens)


def bring_in(row: dict, env: Mapping[str, str]) -> None:
    """Use the AI settings in .env if they changed since the last start: the latest change wins."""
    env_hash = _hash([env.get(name) or None for name in IN_ENV])
    if env_hash == row["env_hash"]:
        return  # a restart, which must not undo a change made on the page
    row.update(env_hash=env_hash, env_problem=None)
    try:
        settings = from_env(env)
    except SettingsError as error:
        row["env_problem"] = str(error)
        return
    if settings:
        save(row, settings)


def saved(row: dict) -> AISettings | None:
    """None when no AI is set up yet."""
    if row["address"] is None:
        return None
    return AISettings(row["address"], row["key"], row["model"], row["message_tokens"])


def save(row: dict, settings: AISettings) -> None:
    row.update(address=settings.address.rstrip("/"), key=settings.key, model=settings.model,
               message_tokens=settings.message_tokens, env_problem=None)


def _check_address(address: str) -> None:
    try:
        parts = urlsplit(address)
        parts.port  # raises when it is not a number
        httpx.URL(address)  # raises for some that Python accepts, such as 192.168.1.300
        good = parts.scheme in ("http", "https") and re.fullmatch(r"[a-z0-9._-]+|[0-9a-f:.]*:[0-9a-f:.]*",
                                                                  parts.hostname or "")
    except (ValueError, httpx.InvalidURL):
        good = False
    if not good or not re.fullmatch(r"[!-~]{1,2000}", address) or re.search(r"[@?#]", address):
        raise SettingsError("The address must look like https://api.example.com/v1, without a user name, "
                            "password, ? or #.")


def choose(row: dict, address: str, key: str, no_key: bool, model: str, message_tokens: int) -> AISettings:
    """What the user typed, with the saved key when they left the key empty."""
    address, key, model = address.strip().rstrip("/"), key.strip(), model.strip()
    _check_address(address)
    if key and no_key:
        raise SettingsError('Type a key or tick "This AI needs no key", not both.')
    if not re.fullmatch(r"[!-~]{0,4000}", key):
        raise SettingsError("A key has at most 4,000 characters: letters, digits and signs, without spaces.")
    if not key and not no_key:
        if address != row["address"]:  # a key must never go to an address it was not given for
            raise SettingsError('This is a new address, so type its key again, or tick "This AI needs no key".')
        key = row["key"]
    if not 1 <= len(model) <= 200:
        raise SettingsError("Type the model's name, at most 200 characters.")
    if not FEWEST <= message_tokens <= MOST:
        raise SettingsError(f"The message size must be from {FEWEST:,} to {MOST:,}.")
    return AISettings(address, key, model, message_tokens)


def _tested_hash(settings: AISettings) -> str:
    return _hash([settings.address.rstrip("/"), settings.key, settings.model])


def record_test(row: dict, settings: AISettings, result: dict) -> None:
    row["tested"] = {**result, "at": datetime.now(timezone.utc).isoformat(), "hash": _tested_hash(settings)}


def view(row: dict) -> dict:
    """What may be shown: everything but the key."""
    settings, tested = saved(row), row["tested"]
    if not (settings and tested and tested["hash"] == _tested_hash(settings)):
        tested = None
    return {
        "set_up": settings is not None, "address": row["address"], "model": row["model"],
        "message_tokens": row["message_tokens"], "has_key": bool(row["key"]),
        "tested": tested and {name: tested[name] for name in ("works", "text", "at")},
        "problem": row["env_problem"],
    }
