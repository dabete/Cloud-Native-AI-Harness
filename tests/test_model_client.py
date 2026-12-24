import re
from types import SimpleNamespace

import httpx
import pytest
from openai import BadRequestError, OpenAI, RateLimitError, UnprocessableEntityError
from openai.types.chat import ChatCompletionMessage

from harness.ai_settings import AISettings
import harness.model_client as model_client
from harness.model_client import AIError, OpenAICompatibleClient, without_key


def completion(message, usage=SimpleNamespace(total_tokens=10)):
    message = ChatCompletionMessage.model_validate({"role": "assistant", **message})
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=usage)


def add_call(call_id):
    return {"id": call_id, "type": "function", "function": {"name": "add", "arguments": "{}"}}


def make_client(*outcomes, key="key"):
    """A client whose AI gives these outcomes in order; exceptions are raised."""
    outcomes = list(outcomes)

    def create(**kwargs):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    client = OpenAICompatibleClient(AISettings("http://test/v1", key, "some-model"))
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
    client = OpenAICompatibleClient(AISettings("http://test/v1", "key", "some-model"))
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
    with pytest.raises(AIError):
        client.ask([], [])


def test_errors_do_not_hold_the_key():
    client = make_client(api_error(BadRequestError, 400, "Incorrect API key: secret-of-a"), key="secret-of-a")
    with pytest.raises(AIError) as failed:
        client.ask([], [])
    assert str(failed.value) == "Incorrect API key: [AI key hidden]"
    assert failed.value.__cause__ is None and failed.value.__suppress_context__


def other_ais_messages():
    return [{"role": "user", "content": "hi"},
            {"role": "assistant", "reasoning_content": "hm", "tool_calls": [
                {"id": "call_0123456789", "index": 0, **{k: v for k, v in add_call("").items() if k != "id"}}]},
            {"role": "tool", "tool_call_id": "call_0123456789", "name": "add", "content": "3"}]


@pytest.mark.parametrize("status, kind", [(400, BadRequestError), (422, UnprocessableEntityError)])
def test_another_ais_private_fields_are_left_out_when_refused(status, kind):
    client = make_client(api_error(kind, status, "unknown field"), completion({"content": "ok"}), completion({"content": "ok"}))
    sent, messages = [], other_ais_messages()
    create = client._client.chat.completions.create
    client._client.chat.completions.create = lambda **kwargs: sent.append(kwargs["messages"]) or create(**kwargs)
    assert client.ask(messages, []).message["content"] == "ok"
    client.ask(messages, [])
    assert messages == other_ais_messages() == sent[0]  # first as they are: some AIs need their own fields back
    assert len(sent) == 3 and sent[1] == sent[2]  # and once refused, not tried again
    [_, reply, result] = sent[1]
    [call] = reply["tool_calls"]
    assert set(reply) == {"role", "tool_calls"} and set(call) == {"id", "type", "function"}
    assert call["id"] == result["tool_call_id"] and re.fullmatch("[a-zA-Z0-9]{9}", call["id"])


def test_without_key():
    assert without_key("bad key ollama!", "ollama") == "bad key [AI key hidden]!"  # shorter than hide() looks for
    assert without_key("all fine", "") == "all fine"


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
