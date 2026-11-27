"""Agent loop tests against a fake model: free, offline and deterministic."""

import json
from types import SimpleNamespace

import pytest

from harness.budget_enforcement import Budget
from harness.config import Config
from harness.conversation import run_task
from harness.logger import Logger


# ---------- fake model ----------


def tool_call(call_id, name, args):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(args)),
    )


def asks_for_tools(*calls):
    message = SimpleNamespace(role="assistant", content=None, tool_calls=list(calls))
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="tool_calls")],
        usage=SimpleNamespace(total_tokens=10),
    )


def answers(text):
    message = SimpleNamespace(role="assistant", content=text, tool_calls=None)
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

    reply = run_task(messages, client, make_budget(), Logger(log_path))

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

    run_task(messages, client, make_budget(max_llm_calls=3), Logger(log_path))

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

    reply = run_task(messages, client, make_budget(), Logger(log_path))

    # the loop survived and the model got to respond to the error
    assert reply.content == "Sorry, I couldn't do that."
    results = tool_results(client.requests[1])
    assert len(results) == 1
    assert results[0]["content"].startswith("Error:")

    # the failure is visible in the log
    tool_lines = [e for e in read_log(log_path) if e["kind"] == "TOOL_CALL"]
    assert len(tool_lines) == 1
    assert tool_lines[0]["error"].startswith("Error:")
