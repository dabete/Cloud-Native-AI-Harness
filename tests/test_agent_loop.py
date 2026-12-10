"""Agent loop tests against a fake model: free, offline and deterministic."""

import json
from types import SimpleNamespace

import pytest
from groq.types.chat import ChatCompletionMessage

import harness.conversation as conversation

from harness.budget_enforcement import Budget
from harness.config import Config
from harness.conversation import run_task
from harness.logger import Logger


# ---------- fake model ----------


def tool_call(call_id, name, args):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def asks_for_tools(*calls):
    message = ChatCompletionMessage.model_validate({"role": "assistant", "tool_calls": list(calls)})
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="tool_calls")],
        usage=SimpleNamespace(total_tokens=10),
    )


def answers(text):
    message = ChatCompletionMessage.model_validate({"role": "assistant", "content": text})
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=SimpleNamespace(total_tokens=10),
    )


class FakeClient:
    """Stands in for the Groq client: returns scripted replies in order and records each request."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []  # copy of the messages list sent on each call
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(list(kwargs["messages"]))
        if not self.replies:
            raise AssertionError("the loop called the model more times than scripted")
        return self.replies.pop(0)


class AlwaysWantsATool(FakeClient):
    """A model that never finishes on its own: every reply asks for another tool."""

    def __init__(self):
        super().__init__([])
        self.calls = 0

    def _create(self, **kwargs):
        self.requests.append(list(kwargs["messages"]))
        self.calls += 1
        return asks_for_tools(tool_call(f"call_{self.calls}", "add", {"a": 1, "b": 1}))


# ---------- fake database ----------


@pytest.fixture(autouse=True)
def saved_steps(monkeypatch):
    """Replaces Postgres with a list, so tests stay offline. Each item is (task_id, content)."""
    steps = []

    def fake_add_step(task_id, step_number, kind, content, tokens):
        steps.append((task_id, content))

    def fake_fetch_saved_result(task_id, tool_id):
        for saved_task_id, content in steps:
            if saved_task_id == task_id and content.get("tool_call_id") == tool_id:
                return (content,)
        return None

    monkeypatch.setattr(conversation, "add_step", fake_add_step)
    monkeypatch.setattr(conversation, "fetch_saved_result", fake_fetch_saved_result)
    return steps


# ---------- helpers ----------


def make_budget(max_llm_calls=25, max_tool_calls=10, max_seconds=60.0, max_tokens=100_000):
    return Budget(Config(max_llm_calls, max_tool_calls, max_seconds, max_tokens))


def read_log(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def tool_results(messages):
    return [m for m in messages if isinstance(m, dict) and m.get("role") == "tool"]


# ---------- tests ----------


def test_runs_requested_tool_and_returns_final_answer(tmp_path):
    log_path = tmp_path / "run.jsonl"
    client = FakeClient(
        [
            asks_for_tools(tool_call("call_1", "add", {"a": 1234, "b": 5678})),
            answers("The answer is 6912."),
        ]
    )
    messages = [{"role": "user", "content": "What is 1234 + 5678?"}]

    reply = run_task(messages, client, make_budget(), Logger(log_path), task_id=1)

    assert reply.content == "The answer is 6912."
    assert len(client.requests) == 2

    # the tool's real result went back to the model, matched to the request that asked for it
    results = tool_results(client.requests[1])
    assert len(results) == 1
    assert results[0]["tool_call_id"] == "call_1"
    assert results[0]["content"] == "6912"

    # every step was logged, in order, under one run, ending with a normal stop
    log = read_log(log_path)
    assert [e["kind"] for e in log] == ["MODEL_CALL", "TOOL_CALL", "MODEL_CALL", "STOP"]
    assert len({e["run_id"] for e in log}) == 1
    assert log[1]["tool"] == "add"
    assert log[1]["error"] is None
    assert log[-1]["reason"] == "done"


def test_budget_stops_a_model_that_never_finishes(tmp_path):
    log_path = tmp_path / "run.jsonl"
    client = AlwaysWantsATool()
    messages = [{"role": "user", "content": "Keep adding forever."}]

    run_task(messages, client, make_budget(max_llm_calls=3), Logger(log_path), task_id=1)

    # the limit is a hard cap on model calls
    assert client.calls == 3

    # every tool request still got an answer, or the real API would reject the history
    requested = [
        tc.id for m in messages if not isinstance(m, dict) and m.tool_calls for tc in m.tool_calls
    ]
    answered = [m["tool_call_id"] for m in tool_results(messages)]
    assert answered == requested

    # exactly one stop line, at the end, recording which limit was hit
    log = read_log(log_path)
    stops = [e for e in log if e["kind"] == "STOP"]
    assert len(stops) == 1
    assert log[-1] is stops[0]
    assert stops[0]["reason"] != "done"
    assert any("LLM call" in issue for issue in stops[0]["reason"])


@pytest.mark.parametrize(
    "bad_call",
    [
        tool_call("call_1", "delete_everything", {}),  # tool that doesn't exist
        tool_call("call_1", "read_file", {"name": "../secret.txt"}),  # path escapes workspace
    ],
    ids=["unknown-tool", "path-outside-workspace"],
)
def test_tool_errors_go_back_to_the_model_instead_of_crashing(tmp_path, bad_call):
    log_path = tmp_path / "run.jsonl"
    client = FakeClient([asks_for_tools(bad_call), answers("Sorry, I couldn't do that.")])
    messages = [{"role": "user", "content": "Do something bad."}]

    reply = run_task(messages, client, make_budget(), Logger(log_path), task_id=1)

    # the loop survived and the model got to respond to the error
    assert reply.content == "Sorry, I couldn't do that."
    results = tool_results(client.requests[1])
    assert len(results) == 1
    assert results[0]["content"].startswith("Error:")

    # the failure is visible in the log
    tool_lines = [e for e in read_log(log_path) if e["kind"] == "TOOL_CALL"]
    assert len(tool_lines) == 1
    assert tool_lines[0]["error"].startswith("Error:")


def test_resume_reuses_saved_tool_results_and_runs_only_the_missing_ones(tmp_path, saved_steps, monkeypatch):
    # before the crash: the model asked for A and B, but only A's result was saved
    request = asks_for_tools(
        tool_call("call_A", "add", {"a": 1, "b": 2}),
        tool_call("call_B", "add", {"a": 3, "b": 4}),
    ).choices[0].message
    a_result = {"role": "tool", "tool_call_id": "call_A", "name": "add", "content": "3"}
    saved_steps.append((1, a_result))
    messages = [{"role": "user", "content": "Add 1+2 and 3+4."}, request, a_result]

    ran = []
    real_execute = conversation.execute_tool_call
    monkeypatch.setattr(conversation, "execute_tool_call", lambda tc: ran.append(tc.id) or real_execute(tc))
    client = FakeClient([answers("3 and 7")])

    reply = run_task(messages, client, make_budget(), Logger(tmp_path / "run.jsonl"), task_id=1,
                     start_step=2, pending_reply=request)

    assert reply.content == "3 and 7"
    assert ran == ["call_B"]  # A was reused, not run again
    assert len(client.requests) == 1  # the model was not asked again until both answers existed
    assert [m["tool_call_id"] for m in tool_results(client.requests[0])] == ["call_A", "call_B"]


def test_retry_outlasts_rate_limits_and_invalid_tool_calls(monkeypatch):
    import httpx
    from groq import BadRequestError, RateLimitError

    from harness.conversation import create_with_retry

    response = lambda code: httpx.Response(code, request=httpx.Request("POST", "http://test"))
    rate_limited = RateLimitError("slow down", response=response(429), body=None)
    bad_tool_call = BadRequestError("tool_use_failed: missing content", response=response(400), body=None)
    monkeypatch.setattr("harness.conversation.time.sleep", lambda seconds: None)

    # more failures in a row than the old limit of 5, then a good reply
    client = FakeClient([answers("ok")])
    failures = [rate_limited] * 6 + [bad_tool_call]
    real_create = client._create
    client.chat.completions.create = lambda **kw: (_ for _ in ()).throw(failures.pop(0)) if failures else real_create(**kw)

    assert create_with_retry(client, messages=[]).choices[0].message.content == "ok"

    # any other bad request is a real bug and must not be retried
    other = BadRequestError("invalid model", response=response(400), body=None)
    client.chat.completions.create = lambda **kw: (_ for _ in ()).throw(other)
    with pytest.raises(BadRequestError):
        create_with_retry(client, messages=[])
