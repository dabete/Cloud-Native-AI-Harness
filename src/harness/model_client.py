import time
from dataclasses import dataclass
from typing import Protocol
from uuid import uuid4

from openai import BadRequestError, OpenAI, RateLimitError

# several workers share one per-minute token limit, so allow enough tries to outlast a minute
MAX_TRIES = 10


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
            wait = e.response.headers.get("retry-after")
            wait = float(wait) if wait else 2**attempt  # no header: exponential backoff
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
        for call in message.get("tool_calls", []):
            if call["id"] in used:
                call["id"] = uuid4().hex[:9]  # 9 letters/digits: strictest ID format in common services
            used.add(call["id"])
        tokens = response.usage.total_tokens if response.usage else 0
        return Reply(message, tokens, choice.finish_reason)
