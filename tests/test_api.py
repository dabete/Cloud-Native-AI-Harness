import pytest
from fastapi.testclient import TestClient

import harness.database as database
from harness.project_copy import Clash, CopyError, UnknownCopy
from harness.python_project import SandboxError


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(database, "create_tables", lambda: None)  # runs when api is imported
    import harness.api as api
    return api


@pytest.fixture
def client(api):
    return TestClient(api.app, base_url="http://localhost:8000")


def test_copy_changes_and_approve(api, client, monkeypatch):
    monkeypatch.setattr(api, "make_copy", lambda project, copies, source: "ab12cd34")
    monkeypatch.setattr(api, "show_changes", lambda copies, copy_id: f"changes in {copy_id}")
    monkeypatch.setattr(api, "approve", lambda project, copies, copy_id, source: ["app.py"])
    assert client.post("/copies").json() == {"id": "ab12cd34"}
    assert client.get("/copies/ab12cd34/changes").text == "changes in ab12cd34"
    assert client.post("/copies/ab12cd34/approve").json() == {"changed": ["app.py"]}


@pytest.mark.parametrize("error, status", [(UnknownCopy, 404), (Clash, 409), (CopyError, 400)])
def test_refusals_explain_themselves(api, client, monkeypatch, error, status):
    def refuse(*args):
        raise error("the reason", [], "u", "w", "m") if error is Clash else error("the reason")


    monkeypatch.setattr(api, "approve", refuse)
    response = client.post("/copies/ab12cd34/approve")
    assert (response.status_code, response.json()) == (status, {"detail": "the reason"})


@pytest.mark.parametrize("headers, status", [
    ({"Origin": "http://localhost:8000"}, 200),
    ({}, 200),
    ({"Origin": "https://evil.example"}, 403),
    ({"Origin": "http://localhost:3000"}, 403),
    ({"Origin": "null"}, 403),
    ({"Host": "evil.example"}, 400),
])
def test_other_websites_are_refused(api, client, monkeypatch, headers, status):
    copies_made = []
    monkeypatch.setattr(api, "make_copy", lambda *args: copies_made.append(1) or "ab12cd34")
    assert client.post("/copies", headers=headers).status_code == status
    assert len(copies_made) == (status == 200)


def test_setup_and_run_show_the_result(api, client, monkeypatch):
    monkeypatch.setattr(api, "set_up", lambda copy_id: {"passed": True, "exit_code": 0, "output": "installed"})
    monkeypatch.setattr(api, "run_command",
                        lambda copy_id, command: {"passed": False, "exit_code": 1, "output": f"{command} failed"})
    assert client.post("/copies/ab12cd34/setup").text == "Passed (exit code 0)\n\ninstalled"
    assert client.post("/copies/ab12cd34/run", params={"command": "pytest"}).text == (
        "Failed (exit code 1)\n\npytest failed")


def test_command_stopped_for_time_has_no_exit_code(api, client, monkeypatch):
    monkeypatch.setattr(api, "run_command",
                        lambda copy_id, command: {"passed": False, "exit_code": None, "output": "slow"})
    assert client.post("/copies/ab12cd34/run", params={"command": "x"}).text == "Failed\n\nslow"


def test_sandbox_refusals_explain_themselves(api, client, monkeypatch):
    def refuse(copy_id):
        raise SandboxError("the reason")

    monkeypatch.setattr(api, "set_up", refuse)
    response = client.post("/copies/ab12cd34/setup")
    assert (response.status_code, response.json()) == (400, {"detail": "the reason"})


BUSY = {"detail": "The Coder is still working on this copy."}


@pytest.fixture(autouse=True)
def copy_is_free(api, monkeypatch):
    monkeypatch.setattr(api, "copy_is_busy", lambda copy_id: False)


def test_coder_task_gets_its_own_copy(api, client, monkeypatch):
    added = []
    monkeypatch.setattr(api, "make_copy", lambda project, copies, source: "ab12cd34")
    monkeypatch.setattr(api, "add_coder_task", lambda prompt, copy_id: added.append((prompt, copy_id)) or 7)
    response = client.post("/coder-tasks", params={"prompt": "Fix it"})
    assert response.json() == {"id": 7, "copy_id": "ab12cd34"}
    assert added == [("Fix it", "ab12cd34")]


def test_no_task_without_a_copy(api, client, monkeypatch):
    def refuse(*args):
        raise CopyError("no commits")

    monkeypatch.setattr(api, "make_copy", refuse)
    monkeypatch.setattr(api, "add_coder_task", lambda *args: pytest.fail("a task was added"))
    assert client.post("/coder-tasks", params={"prompt": "Fix it"}).status_code == 400


def test_coder_task_shows_its_result(api, client, monkeypatch):
    steps = [{"role": "assistant", "tool_calls": []}, {"role": "tool", "content": "x"},
             {"role": "assistant", "content": "I fixed it."}]
    monkeypatch.setattr(api, "get_task", lambda task_id: (7, "Fix it", "done", None))
    monkeypatch.setattr(api, "get_coder_task", lambda task_id: {
        "copy_id": "ab12cd34", "before": {"status": "failed"}, "after": {"status": "passed"}, "outcome": "finished"})
    monkeypatch.setattr(api, "build_steps_from_task", lambda task_id: steps)
    assert client.get("/coder-tasks/7").json() == {
        "id": 7, "prompt": "Fix it", "copy_id": "ab12cd34", "status": "done", "outcome": "finished", "reason": None,
        "summary": "I fixed it.", "tests": {"before": {"status": "failed"}, "after": {"status": "passed"}},
        "steps": steps}
    # an answer that is still being checked is not a summary yet
    monkeypatch.setattr(api, "get_task", lambda task_id: (7, "Fix it", "running", None))
    assert client.get("/coder-tasks/7").json()["summary"] is None
    monkeypatch.setattr(api, "get_task", lambda task_id: (7, "Fix it", "done", None))
    monkeypatch.setattr(api, "build_steps_from_task", lambda task_id: steps[:2])
    assert client.get("/coder-tasks/7").json()["summary"] is None


def test_unknown_or_old_style_task_is_not_a_coder_task(api, client, monkeypatch):
    monkeypatch.setattr(api, "get_coder_task", lambda task_id: None)
    assert client.get("/coder-tasks/1").status_code == 404


@pytest.mark.parametrize("action, function", [("approve", "approve"), ("setup", "set_up"), ("run", "run_command")])
def test_busy_copy_is_left_alone(api, client, monkeypatch, action, function):
    monkeypatch.setattr(api, "copy_is_busy", lambda copy_id: copy_id == "ab12cd34")
    monkeypatch.setattr(api, function, lambda *args: pytest.fail("it ran"))
    response = client.post(f"/copies/ab12cd34/{action}")
    assert (response.status_code, response.json()) == (409, BUSY)
