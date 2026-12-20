from types import SimpleNamespace

import httpx
import pytest
from openai import BadRequestError, OpenAI, RateLimitError
from openai.types.chat import ChatCompletionMessage

import harness.model_client as model_client
from harness.model_client import OpenAICompatibleClient, ai_settings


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


def test_incomplete_reply_is_completed():
    # some servers leave out fields the openai library does not require
    body = {"choices": [{"index": 0, "finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
        {"type": "function", "function": {"name": "add"}},
        {"id": "", "type": "function", "function": {"name": "add", "arguments": ""}},
    ]}}], "usage": {"total_tokens": None}}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    client = OpenAICompatibleClient("http://test/v1", "key", "some-model")
    client._client = OpenAI(base_url="http://test/v1", api_key="key", http_client=httpx.Client(transport=transport))
    reply = client.ask([], [])
    calls = reply.message["tool_calls"]
    assert reply.message["role"] == "assistant"
    assert calls[0]["id"] and calls[1]["id"] and calls[0]["id"] != calls[1]["id"]
    assert [c["function"]["arguments"] for c in calls] == ["{}", "{}"]
    assert reply.tokens == 0


def test_retry_outlasts_rate_limits_and_invalid_tool_calls(monkeypatch):
    monkeypatch.setattr(model_client.time, "sleep", lambda seconds: None)
    failures = [api_error(RateLimitError, 429, "slow down")] * 6
    failures.append(api_error(BadRequestError, 400, "tool_use_failed: missing content"))
    assert make_client(*failures, completion({"content": "ok"})).ask([], []).message["content"] == "ok"


def test_other_bad_requests_are_not_retried():
    client = make_client(api_error(BadRequestError, 400, "invalid model"), completion({"content": "ok"}))
    with pytest.raises(BadRequestError):
        client.ask([], [])


def test_existing_groq_env_still_works():
    assert ai_settings({"GROQ_API_KEY": "g"}) == ("https://api.groq.com/openai/v1", "g", "openai/gpt-oss-20b")


def test_groq_key_is_never_sent_to_another_address():
    env = {"GROQ_API_KEY": "g", "AI_BASE_URL": "http://localhost:11434/v1", "AI_MODEL": "some-model"}
    assert ai_settings(env) == ("http://localhost:11434/v1", "not-needed", "some-model")


@pytest.mark.parametrize("env, missing", [
    ({}, "AI_API_KEY"),
    ({"AI_BASE_URL": "http://localhost:11434/v1"}, "AI_MODEL"),
])
def test_missing_settings_are_named(env, missing):
    with pytest.raises(ValueError, match=missing):
        ai_settings(env)


def test_empty_values_count_as_missing():
    # Docker Compose passes unset variables as empty strings
    env = {"AI_BASE_URL": "", "AI_API_KEY": "", "AI_MODEL": "", "GROQ_API_KEY": "g"}
    assert ai_settings(env) == ("https://api.groq.com/openai/v1", "g", "openai/gpt-oss-20b")
    with pytest.raises(ValueError, match="AI_MODEL"):
        ai_settings({"AI_BASE_URL": "http://localhost:11434/v1", "AI_MODEL": ""})


def rate_limited(wait):
    error = api_error(RateLimitError, 429, "slow down")
    error.response.headers["retry-after"] = str(wait)
    return error


def test_long_wait_means_the_limit_is_used_up(monkeypatch):
    slept = []
    monkeypatch.setattr(model_client.time, "sleep", slept.append)
    with pytest.raises(model_client.AILimitReached, match="6 minutes"):
        make_client(rate_limited(301)).ask([], [])
    assert slept == []


def test_shorter_waits_are_waited_out(monkeypatch):
    slept = []
    monkeypatch.setattr(model_client.time, "sleep", slept.append)
    reply = make_client(rate_limited(300), completion({"content": "hi"}))
    assert reply.ask([], []).message["content"] == "hi"
    assert slept == [300.0]


def test_reply_with_nothing_gets_empty_content():
    assert make_client(completion({"content": None})).ask([], []).message == {"role": "assistant", "content": ""}
