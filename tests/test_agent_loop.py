"""Agent loop tests against a fake model: free, offline and deterministic."""

import json
from contextlib import contextmanager

import pytest

import harness.conversation as conversation
import harness.worker as worker

from harness.ai_settings import AISettings

from harness.budget_enforcement import Budget
from harness.config import Config
from harness.conversation import run_task
from harness.database import LostTask, storable
from harness.logger import Logger
from harness.model_client import Reply


# ---------- fake model ----------


def tool_call(call_id, name, args):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def asks_for_tools(*calls):
    return Reply({"role": "assistant", "tool_calls": list(calls)}, tokens=10, finish_reason="tool_calls")


def answers(text):
    return Reply({"role": "assistant", "content": text}, tokens=10, finish_reason="stop")


class FakeClient:
    """A scripted AI: returns replies in order and records the messages sent each time."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def ask(self, messages, tools):
        self.requests.append(list(messages))
        if not self.replies:
            raise AssertionError("the loop called the model more times than scripted")
        return self.replies.pop(0)


class AlwaysWantsATool(FakeClient):
    """A model that never finishes on its own: every reply asks for another tool."""

    def __init__(self):
        super().__init__([])
        self.calls = 0

    def ask(self, messages, tools):
        self.requests.append(list(messages))
        self.calls += 1
        return asks_for_tools(tool_call(f"call_{self.calls}", "add", {"a": 1, "b": 1}))


# ---------- fake database ----------


extras = []  # what each add_step saved beside the message


@pytest.fixture(autouse=True)
def saved_steps(monkeypatch):
    """Replaces Postgres with a list, so tests stay offline. Each item is (task_id, content)."""
    steps = []
    extras.clear()

    def fake_add_step(task_id, step_number, kind, content, tokens, **extra):
        steps.append((task_id, content))
        extras.append(extra)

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
    return [m for m in messages if m.get("role") == "tool"]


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

    assert reply["content"] == "The answer is 6912."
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
        tc["id"] for m in messages if m.get("tool_calls") for tc in m["tool_calls"]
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
        {"id": "call_1", "type": "function", "function": {"name": "add", "arguments": "{not json"}},
        {"id": "call_1", "type": "function", "function": {"name": "add", "arguments": "[1, 2]"}},
    ],
    ids=["unknown-tool", "path-outside-workspace", "invalid-json", "arguments-not-an-object"],
)
def test_tool_errors_go_back_to_the_model_instead_of_crashing(tmp_path, bad_call):
    log_path = tmp_path / "run.jsonl"
    client = FakeClient([asks_for_tools(bad_call), answers("Sorry, I couldn't do that.")])
    messages = [{"role": "user", "content": "Do something bad."}]

    reply = run_task(messages, client, make_budget(), Logger(log_path), task_id=1)

    # the loop survived and the model got to respond to the error
    assert reply["content"] == "Sorry, I couldn't do that."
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
    ).message
    a_result = {"role": "tool", "tool_call_id": "call_A", "name": "add", "content": "3"}
    saved_steps.append((1, a_result))
    messages = [{"role": "user", "content": "Add 1+2 and 3+4."}, request, a_result]

    ran = []
    real_execute = conversation.execute_tool_call
    monkeypatch.setattr(conversation, "execute_tool_call", lambda tc: ran.append(tc["id"]) or real_execute(tc))
    client = FakeClient([answers("3 and 7")])

    reply = run_task(messages, client, make_budget(), Logger(tmp_path / "run.jsonl"), task_id=1,
                     start_step=2, pending_reply=request)

    assert reply["content"] == "3 and 7"
    assert ran == ["call_B"]  # A was reused, not run again
    assert len(client.requests) == 1  # the model was not asked again until both answers existed
    assert [m["tool_call_id"] for m in tool_results(client.requests[0])] == ["call_A", "call_B"]


def test_resume_understands_steps_saved_by_the_groq_version(monkeypatch):
    saved = [{"role": "assistant", "reasoning": "use add", "tool_calls": [tool_call("call_A", "add", {"a": 1, "b": 2})]}]
    monkeypatch.setattr(conversation, "build_steps_from_task", lambda task_id: saved)
    assert conversation.resume(1) == (saved, 1, saved[0])


class Recording(conversation.BasicTools):
    """Refuses the first answer, and numbers its save points."""

    def __init__(self):
        self.order, self.reviews = [], 0

    def messages_to_send(self, messages):
        return messages[-1:]

    def execute(self, tool_call):
        self.order.append("tool")
        return "ok"

    def save_point(self):
        self.order.append("save point")
        return f"commit{len(self.order)}"

    def review(self, messages):
        self.reviews += 1
        return ("test_feedback", "the tests failed") if self.reviews == 1 else None



def test_refused_answer_goes_back_as_a_user_message(tmp_path, saved_steps):
    client = FakeClient([asks_for_tools(tool_call("c1", "add", {})), answers("Done"), answers("Fixed")])
    toolset = Recording()
    messages = [{"role": "user", "content": "Do it."}]

    reply = run_task(messages, client, make_budget(), Logger(tmp_path / "run.jsonl"), 1, toolset=toolset, pickup=3)

    assert reply["content"] == "Fixed"
    saved = [content for _, content in saved_steps]
    assert [m["role"] for m in saved] == ["assistant", "tool", "assistant", "user", "assistant"]
    assert saved[3] == {"role": "user", "content": "the tests failed"}
    assert [e["save_point"] for e in extras] == [None, "commit2", None, None, None]
    assert all(e["pickup"] == 3 and e["seconds"] >= 0 for e in extras)
    assert toolset.order == ["tool", "save point"]
    assert all(len(request) == 1 for request in client.requests)


def test_resume_after_feedback_asks_again(monkeypatch):
    saved = [answers("Done").message, {"role": "user", "content": "the tests failed"}]
    monkeypatch.setattr(conversation, "build_steps_from_task", lambda task_id: saved)
    assert conversation.resume(1) == (saved, 2, None)


def test_resume_reviews_an_unchecked_answer(tmp_path):
    """Even when the answer used the last of the budget."""
    answer, toolset, client = answers("Done").message, Recording(), FakeClient([])
    toolset.reviews = 1  # accepts the next one
    reply = run_task([{"role": "user", "content": "Do it."}, answer], client, make_budget(max_llm_calls=1),
                     Logger(tmp_path / "run.jsonl"), 1, start_step=1, pending_reply=answer, toolset=toolset,
                     spent=(1, 0, 0.0))
    assert (reply, toolset.reviews, client.requests) == (answer, 2, [])


@pytest.mark.parametrize("spent, calls", [((14, 0, 0.0), 1), ((0, 100, 0.0), 0), ((0, 0, 60.0), 0)])
def test_budget_continues_after_a_crash(tmp_path, spent, calls):
    client = AlwaysWantsATool()
    run_task([{"role": "user", "content": "x"}], client, make_budget(max_llm_calls=15, max_tokens=100),
             Logger(tmp_path / "run.jsonl"), 1, spent=spent)
    assert client.calls == calls


@pytest.fixture
def statuses(monkeypatch):
    changes = []
    monkeypatch.setattr(worker, "update_task_status",
                        lambda task_id, status, pickup=None, reason=None: changes.append((status, pickup, reason)))
    monkeypatch.setattr(worker, "get_coder_task", lambda task_id: None)
    monkeypatch.setattr(worker, "resume", lambda task_id: ([], 0, None))
    monkeypatch.setattr(worker, "heartbeat", lambda task_id, pickup: None)
    return changes


def run_claimed(pickup):
    worker.run_claimed((1, "x", pickup), AISettings("http://a/v1", "", "m", 7000), budget=None, logger=None, durable=True)


def test_no_task_is_taken_without_an_ai(monkeypatch):
    monkeypatch.setattr(worker, "read_ai_settings", lambda: {"address": None})
    monkeypatch.setattr(worker, "claim_task", lambda: pytest.fail("it took a task"))
    assert worker.next_task() is None


def test_each_task_gets_the_settings_of_the_moment_it_is_taken(monkeypatch):
    row = {"address": "http://old/v1", "key": "", "model": "old", "message_tokens": 6000}
    monkeypatch.setattr(worker, "read_ai_settings", lambda: dict(row))
    # the user saves another model just before the task is taken
    monkeypatch.setattr(worker, "claim_task", lambda: row.update(model="new") or (1, "x", 1))
    task, settings = worker.next_task()
    assert task == (1, "x", 1) and settings.model == "new"


def test_lost_task_is_not_marked_failed(statuses, monkeypatch):
    def lost(*args, **options):
        raise LostTask

    monkeypatch.setattr(worker, "run_task", lost)
    run_claimed(pickup=1)
    assert statuses == []


def test_coder_tasks_go_to_the_coder(statuses, monkeypatch):
    ran = []
    monkeypatch.setattr(worker, "get_coder_task", lambda task_id: {"copy_id": "ab12cd34", "crashes_from": 0})
    monkeypatch.setattr(worker, "run_coder_task", lambda *args: ran.append(args))
    run_claimed(pickup=1)
    [(task_id, prompt, pickup, client, logger, message_tokens)] = ran
    assert (task_id, prompt, pickup, message_tokens) == (1, "x", 1, 7000) and statuses == []


def test_failed_task_keeps_the_reason(statuses, monkeypatch):
    monkeypatch.setattr(worker, "run_task", lambda *args, **options: 1 / 0)
    run_claimed(pickup=2)
    assert statuses == [("failed", 2, "division by zero")]


def test_unusable_settings_fail_the_task_and_not_the_worker(statuses, monkeypatch):
    def unusable(settings):
        raise ValueError("bad address")

    monkeypatch.setattr(worker, "OpenAICompatibleClient", unusable)
    run_claimed(pickup=1)
    assert statuses == [("failed", 1, "bad address")]


def test_a_worker_brings_in_env_before_it_looks_for_tasks(monkeypatch):
    class Started(Exception):
        pass

    def reap_tasks():
        raise Started

    @contextmanager
    def locked():
        yield row

    row = dict.fromkeys(("address", "key", "model", "message_tokens", "env_hash", "env_problem", "tested"))
    monkeypatch.setattr(worker, "create_tables", lambda: None)
    monkeypatch.setattr(worker, "Logger", lambda path: None)
    monkeypatch.setattr(worker, "locked_ai_settings", locked)
    monkeypatch.setattr(worker, "reap_tasks", reap_tasks)
    monkeypatch.setattr(worker.os, "environ", {"AI_BASE_URL": "http://a/v1", "AI_MODEL": "from-env"})
    with pytest.raises(Started):
        worker.main()
    assert row["model"] == "from-env"


def test_task_that_keeps_crashing_fails(statuses, monkeypatch):
    monkeypatch.setattr(worker, "run_task", lambda *args, **options: pytest.fail("it was tried again"))
    run_claimed(pickup=6)
    [(status, pickup, reason)] = statuses
    assert (status, pickup) == ("failed", 6) and "5 times" in reason


def test_repeated_call_id_still_gets_its_own_result(tmp_path, saved_steps):
    """The AI client sees only the shortened messages, so it can miss an ID used long ago."""
    client = FakeClient([asks_for_tools(tool_call("same", "add", {"a": 1, "b": 1})),
                         asks_for_tools(tool_call("same", "add", {"a": 2, "b": 2})), answers("ok")])
    messages = [{"role": "user", "content": "x"}]
    run_task(messages, client, make_budget(), Logger(tmp_path / "run.jsonl"), 1)
    assert [m["content"] for m in tool_results(messages)] == ["2", "4"]
    called = [c["id"] for m in messages for c in m.get("tool_calls", [])]
    assert called == [m["tool_call_id"] for m in tool_results(messages)] and len(set(called)) == 2


def test_text_the_database_cannot_hold_is_cleaned():
    assert storable({"a": ["x\0y", 1, None], "b": "\ud800 é"}) == {"a": ["xy", 1, None], "b": "? é"}


def test_failed_coder_task_is_put_back_first(statuses, monkeypatch):
    def broken(*args):
        raise RuntimeError("broken")

    monkeypatch.setattr(worker, "get_coder_task", lambda task_id: {"copy_id": "ab12cd34", "crashes_from": 0})
    monkeypatch.setattr(worker, "run_coder_task", broken)
    monkeypatch.setattr(worker, "put_back", lambda task_id, pickup: statuses.append(("put back", pickup)))
    run_claimed(pickup=2)
    run_claimed(pickup=6)
    assert [s[0] for s in statuses] == ["put back", "failed", "put back", "failed"]


class Asking(conversation.BasicTools):
    """Runs ask_user last, and stops when told to."""

    def __init__(self, stop_after=None):
        self.ran, self.stop_after = [], stop_after

    def in_order(self, calls):
        return sorted(calls, key=lambda call: call["function"]["name"] == "ask_user")

    def stopped(self):
        return self.stop_after is not None and len(self.ran) >= self.stop_after

    def execute(self, tool_call):
        if tool_call["function"]["name"] == "ask_user":
            raise conversation.NeedsUser({"kind": "question", "call_id": tool_call["id"]})
        self.ran.append(tool_call["id"])
        return "ok"


def test_question_runs_after_the_other_tools(tmp_path, saved_steps):
    client = FakeClient([asks_for_tools(tool_call("q", "ask_user", {"question": "?"}),
                                        tool_call("a", "add", {}), tool_call("b", "add", {}))])
    messages, toolset = [{"role": "user", "content": "x"}], Asking()
    with pytest.raises(conversation.NeedsUser) as asked:
        run_task(messages, client, make_budget(), Logger(tmp_path / "run.jsonl"), 1, toolset=toolset)
    assert asked.value.args[0] == {"kind": "question", "call_id": "q"}
    assert [m["tool_call_id"] for m in tool_results(messages)] == ["a", "b"] and toolset.ran == ["a", "b"]


def test_stop_between_tools(tmp_path, saved_steps):
    client = FakeClient([asks_for_tools(*[tool_call(c, "add", {}) for c in "abc"])])
    messages = [{"role": "user", "content": "x"}]
    run_task(messages, client, make_budget(), Logger(tmp_path / "run.jsonl"), 1, toolset=Asking(stop_after=1))
    assert [m["content"] for m in tool_results(messages)] == ["ok", conversation.STOPPED, conversation.STOPPED]
    assert len(client.requests) == 1


def test_stop_before_asking_the_ai(tmp_path, saved_steps):
    client = FakeClient([])
    run_task([{"role": "user", "content": "x"}], client, make_budget(), Logger(tmp_path / "run.jsonl"), 1,
             toolset=Asking(stop_after=0))
    assert client.requests == [] and saved_steps == []


def test_review_kind_and_finish_reason_are_saved(tmp_path, saved_steps, monkeypatch):
    kinds = []
    monkeypatch.setattr(conversation, "add_step", lambda task_id, step_number, kind, content, tokens, **extra:
                        kinds.append((kind, extra.get("finish_reason"))))

    class CutOff(conversation.BasicTools):
        def review(self, messages):
            return ("cut_off", "shorter please") if len(kinds) == 1 else None

    cut = Reply({"role": "assistant", "content": "Half"}, tokens=10, finish_reason="length")
    run_task([{"role": "user", "content": "x"}], FakeClient([cut, answers("Whole")]), make_budget(),
             Logger(tmp_path / "run.jsonl"), 1, toolset=CutOff())
    assert kinds == [("model_reply", "length"), ("cut_off", None), ("model_reply", "stop")]
