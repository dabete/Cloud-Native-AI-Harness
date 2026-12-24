"""The Test button: asks an AI to use a harmless tool, and says in plain words what happened."""
import time
from urllib.parse import urlsplit

import httpx
from openai import (APIConnectionError, APIError, APIStatusError, APITimeoutError, AuthenticationError, NotFoundError,
                    OpenAI, PermissionDeniedError, RateLimitError)

from .ai_settings import AISettings
from .model_client import without_key

SECONDS = 60  # an AI on the user's own computer may have to load its model first
LONGEST = 500  # characters
TOOL = {"type": "function", "function": {
    "name": "report_word", "description": "Report one word",
    "parameters": {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]}}}
MESSAGES = [{"role": "user", "content": 'Call the tool report_word with the word "ready".'}]
IN_WORDS = "It answered but did not use the tool. Test again: if this stays, the Coder cannot work with it."


def try_ai(settings: AISettings, http_client: httpx.Client | None = None) -> dict:
    """Uses one request, or two when the first is refused. The tool is never run."""
    client = OpenAI(base_url=settings.address, api_key=settings.key or "not-needed", max_retries=0,
                    http_client=http_client)
    end = time.monotonic() + SECONDS

    def ask(**tools):
        answer = client.chat.completions.create(model=settings.model, messages=MESSAGES,
                                                timeout=max(1, end - time.monotonic()), **tools)
        return answer.choices[0].message

    try:
        try:
            calls = ask(tools=[TOOL]).tool_calls or []
        except (AuthenticationError, PermissionDeniedError, RateLimitError):
            raise
        except APIStatusError as error:
            if error.status_code >= 500:
                raise
            if "tool_use_failed" in str(error):  # it tried, and wrote the call wrong
                return _result(IN_WORDS)
            ask()  # if this works, the tool was the problem
            return _result("It answers but cannot use tools, so the Coder cannot work with it.")
        if any(call.type == "function" and call.function.name == "report_word" for call in calls):
            return _result("Works: it answers and can use tools.", works=True)
        return _result(IN_WORDS)
    except Exception as error:  # whatever is at the address, the user gets an answer
        return _result(_explain(error, settings))


def _result(text: str, works: bool = False) -> dict:
    return {"works": works, "text": text}


def _explain(error: Exception, settings: AISettings) -> str:
    if isinstance(error, (AuthenticationError, PermissionDeniedError)):
        return "The key was refused."
    if isinstance(error, RateLimitError):
        return "The AI's usage limit is reached, so it could not be tested. Try again later."
    if isinstance(error, NotFoundError):
        return "There is no such model at this address, or the address is incomplete. Many end in /v1."
    if isinstance(error, APITimeoutError):
        return f"Nothing answered within {SECONDS} seconds."
    if isinstance(error, APIConnectionError):
        host = urlsplit(settings.address).hostname
        hint = (f" For an AI on this computer, use host.docker.internal in place of {host}."
                if host in ("localhost", "127.0.0.1", "::1") else "")  # inside Docker, that is the app itself
        return "Nothing answered at this address." + hint
    if isinstance(error, APIStatusError):
        return without_key(f"The AI refused: {error}", settings.key)[:LONGEST]
    if isinstance(error, APIError):
        return without_key(f"The AI's answer could not be used: {error}", settings.key)[:LONGEST]
    return "Something answered, but not like an AI. Check the address: many end in /v1."
