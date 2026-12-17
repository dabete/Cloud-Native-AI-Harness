from types import SimpleNamespace

import httpx
import pytest
from openai import BadRequestError, RateLimitError
from openai.types.chat import ChatCompletionMessage

import harness.model_client as model_client
from harness.model_client import OpenAICompatibleClient


def completion(message, usage=SimpleNamespace(total_tokens=10)):
    message = ChatCompletionMessage.model_validate({"role": "assistant", **message})
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=usage)


def add_call(call_id):
    return {"id": call_id, "type": "function", "function": {"name": "add", "arguments": "{}"}}


def make_client(*outcomes):
    """A client whose AI gives these outcomes in order; exceptions are raised."""
    outcomes = list(outcomes)

    def create(**kwargs):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    client = OpenAICompatibleClient("http://test/v1", "key", "some-model")
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    return client


def api_error(kind, status, text):
    response = httpx.Response(status, request=httpx.Request("POST", "http://test"))
    return kind(text, response=response, body=None)


def test_reply_is_a_plain_message():
    reply = make_client(completion({"content": "hi"})).ask([], [])
    assert reply.message == {"role": "assistant", "content": "hi"}
    assert (reply.tokens, reply.finish_reason) == (10, "stop")


def test_missing_token_count_is_zero():
    assert make_client(completion({"content": "hi"}, usage=None)).ask([], []).tokens == 0


def test_reused_tool_call_ids_are_replaced():
    earlier = [{"role": "assistant", "tool_calls": [add_call("call_0")]}]
    reply = make_client(completion({"tool_calls": [add_call("call_0"), add_call("call_1"), add_call("call_1")]})).ask(earlier, [])
    ids = [call["id"] for call in reply.message["tool_calls"]]
    assert ids[1] == "call_1"  # an unused ID is kept
    assert len({"call_0", *ids}) == 4


def test_retry_outlasts_rate_limits_and_invalid_tool_calls(monkeypatch):
    monkeypatch.setattr(model_client.time, "sleep", lambda seconds: None)
    failures = [api_error(RateLimitError, 429, "slow down")] * 6
    failures.append(api_error(BadRequestError, 400, "tool_use_failed: missing content"))
    assert make_client(*failures, completion({"content": "ok"})).ask([], []).message["content"] == "ok"


def test_other_bad_requests_are_not_retried():
    client = make_client(api_error(BadRequestError, 400, "invalid model"), completion({"content": "ok"}))
    with pytest.raises(BadRequestError):
        client.ask([], [])
