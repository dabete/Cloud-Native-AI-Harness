import math
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from uuid import uuid4

from openai import BadRequestError, OpenAI, RateLimitError

# several workers share one per-minute token limit, so allow enough tries to outlast a minute
MAX_TRIES = 10
LONGEST_WAIT = 300  # seconds; a longer one means the daily limit is used up
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GROQ_MODEL = "openai/gpt-oss-20b"


class AILimitReached(Exception):
    """The message is shown to the user."""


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


class OpenAICompatibleClient:
    def __init__(self, base_url: str, api_key: str, model: str):
        self._client = OpenAI(base_url=base_url, api_key=api_key)
        self._model = model

    def ask(self, messages: list[dict], tools: list[dict]) -> Reply:
        kwargs = {"tools": tools} if tools else {}
        response = create_with_retry(
            self._client, model=self._model, messages=messages, **kwargs
        )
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


def ai_settings(env: Mapping[str, str]) -> tuple[str, str, str]:
    # Docker Compose passes unset variables as empty strings, so "" counts as missing
    def get(name: str) -> str | None:
        return env.get(name) or None

    base_url = get("AI_BASE_URL")
    if base_url is None:
        # Groq's key must never go to another address, so it is only used with Groq's own
        key = get("AI_API_KEY") or get("GROQ_API_KEY")
        if key is None:
            raise ValueError("AI_API_KEY is missing: add it to the .env file")
        return GROQ_BASE_URL, key, get("AI_MODEL") or GROQ_MODEL
    model = get("AI_MODEL")
    if model is None:
        raise ValueError("AI_MODEL is missing: add it to the .env file")
    return base_url, get("AI_API_KEY") or "not-needed", model


def client_from_env() -> OpenAICompatibleClient:
    return OpenAICompatibleClient(*ai_settings(os.environ))
