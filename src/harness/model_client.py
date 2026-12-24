import hashlib
import math
import re
import time
from dataclasses import dataclass
from typing import Protocol
from uuid import uuid4

from openai import APIError, BadRequestError, OpenAI, RateLimitError, UnprocessableEntityError

from .ai_settings import AISettings
from .keys import SHORTEST, hide

# several workers share one per-minute token limit, so allow enough tries to outlast a minute
MAX_TRIES = 10
LONGEST_WAIT = 300  # seconds; a longer one means the daily limit is used up


class AILimitReached(Exception):
    """The message is shown to the user."""


class AIError(Exception):
    """What the AI or the connection said, without the key. It is saved as the reason a task failed."""


def without_key(text: str, key: str) -> str:
    if len(key) >= SHORTEST:
        return hide(text, "AI key", key)
    return text.replace(key, "[AI key hidden]") if key else text


@dataclass
class Reply:
    message: dict  # the assistant message, ready to save and send back
    tokens: int
    finish_reason: str | None


class ModelClient(Protocol):
    def ask(self, messages: list[dict], tools: list[dict]) -> Reply: ...


def create_with_retry(client, **kwargs):
    for attempt in range(MAX_TRIES):
        try:
            return client.chat.completions.create(**kwargs)
        except RateLimitError as e:
            asked = e.response.headers.get("retry-after")
            wait = float(asked) if asked else 2**attempt  # no header: exponential backoff
            if asked and wait > LONGEST_WAIT:
                raise AILimitReached("The AI's usage limit is reached. "
                                     f"It asked to wait {math.ceil(wait / 60)} minutes.") from None
            print(f"Rate limited, waiting {wait}s...")
            time.sleep(wait)
        except BadRequestError as e:
            # the model wrote a tool call that doesn't match the tool's schema; asking again usually fixes it
            if "tool_use_failed" not in str(e):
                raise
            print("Model wrote an invalid tool call, asking again...")
    raise RuntimeError(f"Model call still failing after {MAX_TRIES} tries")


def _short_id(call_id: str) -> str:
    """9 letters/digits: the strictest ID format in common services. The same ID always gives the same one."""
    return call_id if re.fullmatch("[a-zA-Z0-9]{9}", call_id) else hashlib.sha256(call_id.encode()).hexdigest()[:9]


def _common_fields(message: dict) -> dict:
    """The message with only what every AI understands. Another AI may have written it, with fields of its own."""
    common = {name: message[name] for name in ("role", "content", "name") if name in message}
    if message.get("tool_calls"):
        common["tool_calls"] = [{"id": _short_id(call["id"]), "type": "function", "function": {
            name: call["function"][name] for name in ("name", "arguments")}} for call in message["tool_calls"]]
    if "tool_call_id" in message:
        common["tool_call_id"] = _short_id(message["tool_call_id"])
    return common


class OpenAICompatibleClient:
    def __init__(self, settings: AISettings):
        self._client = OpenAI(base_url=settings.address, api_key=settings.key or "not-needed")
        self._model = settings.model
        self._key = settings.key
        self._only_common_fields = False

    def _create(self, messages: list[dict], kwargs: dict):
        common = [_common_fields(message) for message in messages]
        if not self._only_common_fields:
            try:  # as they are first: some AIs need their own fields back
                return create_with_retry(self._client, model=self._model, messages=messages, **kwargs)
            except (BadRequestError, UnprocessableEntityError):
                if common == messages:
                    raise
        response = create_with_retry(self._client, model=self._model, messages=common, **kwargs)
        self._only_common_fields = True
        return response

    def ask(self, messages: list[dict], tools: list[dict]) -> Reply:
        kwargs = {"tools": tools} if tools else {}
        try:
            response = self._create(messages, kwargs)
        except APIError as error:
            raise AIError(without_key(str(error), self._key)) from None
        choice = response.choices[0]
        message = choice.message.model_dump(exclude_none=True)
        # the loop treats a known ID as already done, so a reused ID must be replaced
        used = {c["id"] for m in messages for c in m.get("tool_calls") or []}
        message["role"] = "assistant"  # some servers leave it out
        if not message.get("tool_calls"):
            message["content"] = message.get("content") or ""  # an empty reply is refused when sent back

        for call in message.get("tool_calls", []):
            call["function"]["arguments"] = call["function"].get("arguments") or "{}"
            if not call.get("id") or call["id"] in used:
                call["id"] = uuid4().hex[:9]  # 9 letters/digits: strictest ID format in common services
            used.add(call["id"])
        tokens = (response.usage and response.usage.total_tokens) or 0
        return Reply(message, tokens, choice.finish_reason)
