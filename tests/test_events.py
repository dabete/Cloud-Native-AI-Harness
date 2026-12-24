"""The page's live updates, with fake reads in place of the database."""
import asyncio
import json

import pytest

from harness.events import updates

LIST = [{"id": 7, "prompt": "Fix it", "state": "working"}]
WORKING = {"id": 7, "state": "working", "ask": None}
ASKING = {"id": 7, "state": "needs you", "ask": {"kind": "question", "question": "?"}}


def step(number):
    return {"number": number, "kind": "model_reply", "content": {"role": "assistant", "content": f"step {number}"}}


def collect(moments, after=0, read_list=lambda: LIST):
    """The messages sent while the database goes through these moments: (number of steps, view)."""
    left = list(moments)

    class Over(Exception):
        pass

    def read_open(last):
        if not left:
            raise Over
        count, view = left.pop(0)
        return [step(n) for n in range(last + 1, count + 1)], view

    async def run():
        sent = []
        try:
            async for message in updates(read_list, read_open, after, pause=0):
                sent.append(message)
        except Over:
            return sent

    return asyncio.run(run())


def test_first_messages_are_the_list_the_steps_then_the_task():
    sent = collect([(2, WORKING)])
    assert [m.event for m in sent] == ["tasks", "step", "step", "task"]
    assert [m.id for m in sent] == [None, "1", "2", None]
    assert (sent[0].data, sent[1].data, sent[3].data) == (LIST, step(1), WORKING)


def test_each_step_is_sent_once_and_in_order():
    sent = collect([(2, WORKING), (2, WORKING), (5, WORKING)])
    assert [m.id for m in sent if m.event == "step"] == ["1", "2", "3", "4", "5"]


def test_a_question_that_added_no_step_is_sent():
    sent = collect([(1, WORKING), (1, ASKING)])
    assert [m.event for m in sent] == ["tasks", "step", "task", "task"] and sent[-1].data == ASKING


def test_nothing_is_sent_when_nothing_changed():
    assert len(collect([(1, WORKING)] * 3)) == 3


def test_it_carries_on_from_the_last_step():
    sent = collect([(3, WORKING)], after=2)
    assert [(m.event, m.id) for m in sent] == [("tasks", None), ("step", "3"), ("task", None)]


def test_a_changed_list_is_sent_with_no_task_open():
    lists = [LIST, LIST, []]

    async def run():
        stream = updates(lambda: lists.pop(0), None, 0, pause=0)
        return [(await anext(stream)).data, (await anext(stream)).data]

    assert asyncio.run(run()) == [LIST, []]


@pytest.fixture
def client(monkeypatch):
    import harness.database as database
    monkeypatch.setattr(database, "create_tables", lambda: None)
    import harness.api as api
    from fastapi.testclient import TestClient
    monkeypatch.setattr(api, "list_coder_tasks", lambda: [])
    return TestClient(api.app, base_url="http://localhost:8000")


def test_unknown_task_is_404(client, monkeypatch):
    import harness.api as api
    monkeypatch.setattr(api, "read_task", lambda task_id, after: None)
    assert client.get("/events", params={"task": 7}).status_code == 404


@pytest.mark.parametrize("headers, asked_for", [({}, 2), ({"Last-Event-ID": "5"}, 5), ({"Last-Event-ID": "x"}, 2)])
def test_the_last_step_the_browser_saw_wins_over_the_address(client, monkeypatch, headers, asked_for):
    import harness.api as api
    task = {"prompt": "p", "status": "running", "reason": None, "copy_id": "ab12cd34", "before": None, "after": None,
            "outcome": None, "ask": None, "stop": False}
    seen = []

    def read(task_id, after):
        seen.append(after)
        return {"task": task, "steps": [(after + 1, "model_reply", {"role": "assistant"})], "save_point": "w",
                "answer": None}

    async def once(read_list, read_open, after, pause=1.0):
        """The real stream has no end, which the test client would wait for."""
        async for message in updates(read_list, read_open, after, pause):
            yield message
            if message.event == "task":
                return

    monkeypatch.setattr(api, "read_task", read)
    monkeypatch.setattr(api, "updates", once)
    answer = client.get("/events", params={"task": 7, "after": 2}, headers=headers)
    assert answer.headers["content-type"].startswith("text/event-stream")
    assert seen[-1] == asked_for and f"id: {asked_for + 1}\n" in answer.text
    data = [json.loads(line[6:]) for line in answer.text.splitlines() if line.startswith("data: ")]
    assert data[1]["kind"] == "model_reply" and data[2]["save_point"] == "w"
