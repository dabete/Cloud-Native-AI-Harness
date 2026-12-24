from contextlib import contextmanager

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


@pytest.fixture(autouse=True)
def trusted(api, monkeypatch):
    """The folders the user trusts. The project is one, except where a test empties this."""
    folders = {"C:/project"}
    monkeypatch.setattr(api, "SOURCE", "C:/project")
    monkeypatch.setattr(api, "is_trusted", lambda folder: folder in folders)
    monkeypatch.setattr(api, "trust", folders.add)
    return folders


class Row(dict):
    """The AI settings in the database. Leaving the block with an error saves nothing."""
    locked = False

    @contextmanager
    def lock(self):
        self.locked, before = True, dict(self)
        try:
            yield self
        except BaseException:
            self.clear()
            self.update(before)
            raise
        finally:
            self.locked = False


@pytest.fixture(autouse=True)
def ai(api, monkeypatch):
    row = Row(address="https://a.example/v1", key="secret-of-a", model="m", message_tokens=6000, env_hash=None,
              env_problem=None, tested=None)
    monkeypatch.setattr(api, "read_ai_settings", lambda: row, raising=False)
    monkeypatch.setattr(api, "locked_ai_settings", row.lock, raising=False)
    monkeypatch.setattr(api, "list_coder_tasks", lambda: [(1, "a", "waiting"), (2, "b", "done")])
    return row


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


BUSY = {"detail": "This copy belongs to Coder task 7. Use the task's own actions."}


@pytest.fixture(autouse=True)
def copy_is_free(api, monkeypatch):
    monkeypatch.setattr(api, "task_for_copy", lambda copy_id: None)


def test_coder_task_gets_its_own_copy(api, client, monkeypatch):
    added = []
    monkeypatch.setattr(api, "make_copy", lambda project, copies, source: "ab12cd34")
    monkeypatch.setattr(api, "add_coder_task", lambda prompt, copy_id: added.append((prompt, copy_id)) or 7)
    response = client.post("/coder-tasks", json={"prompt": "Fix it"})
    assert response.json() == {"id": 7, "copy_id": "ab12cd34"}
    assert added == [("Fix it", "ab12cd34")]


def test_no_task_without_a_copy(api, client, monkeypatch):
    def refuse(*args):
        raise CopyError("no commits")

    monkeypatch.setattr(api, "make_copy", refuse)
    monkeypatch.setattr(api, "add_coder_task", lambda *args: pytest.fail("a task was added"))
    assert client.post("/coder-tasks", json={"prompt": "Fix it"}).status_code == 400


def test_coder_task_shows_its_result(api, client, monkeypatch):
    steps = [{"role": "assistant", "tool_calls": []}, {"role": "tool", "content": "x"},
             {"role": "assistant", "content": "I fixed it."}]
    task = {
        "prompt": "Fix it", "status": "done", "reason": None, "copy_id": "ab12cd34", "before": {"status": "failed", "failing": ["t::a"]}, "after": {"status": "passed", "failing": []},
        "outcome": "finished", "stop": False,
        "ask": None}
    monkeypatch.setattr(api, "get_coder_task", lambda task_id: task)
    monkeypatch.setattr(api, "last_save_point", lambda task_id: "work")
    monkeypatch.setattr(api, "build_steps_from_task", lambda task_id: steps)
    assert client.get("/coder-tasks/7").json() == {
        "id": 7, "prompt": "Fix it", "copy_id": "ab12cd34", "status": "done", "state": "ready to review",
        "ask": None, "can": ["write", "approve", "discard"], "outcome": "finished", "reason": None,
        "summary": "I fixed it.", "tests": {"before": {"status": "failed", "failing": ["t::a"]},
                                            "after": {"status": "passed", "failing": []}, "now_passing": ["t::a"]},
        "save_point": "work", "stopping": False, "steps": steps}
    # an answer that is still being checked is not a summary yet
    task["status"] = "running"
    assert client.get("/coder-tasks/7").json()["summary"] is None
    task["status"] = "done"
    monkeypatch.setattr(api, "build_steps_from_task", lambda task_id: steps[:2])
    assert client.get("/coder-tasks/7").json()["summary"] is None


def test_task_that_starts_waiting_while_it_is_opened(api, client, monkeypatch):
    """Its status and its question must come from one moment."""
    monkeypatch.setattr(api, "get_coder_task", lambda task_id: {
        "prompt": "Fix it", "status": "running", "reason": None, "copy_id": "ab12cd34", "before": None, "after": None,
        "outcome": None, "ask": None, "stop": False})
    monkeypatch.setattr(api, "last_save_point", lambda task_id: None)
    monkeypatch.setattr(api, "get_task", lambda task_id: (7, "Fix it", "waiting", None))  # a moment later
    monkeypatch.setattr(api, "build_steps_from_task", lambda task_id: [])
    task = client.get("/coder-tasks/7").json()
    assert (task["status"], task["ask"], task["can"]) == ("running", None, ["stop"])


def test_unknown_or_old_style_task_is_not_a_coder_task(api, client, monkeypatch):
    monkeypatch.setattr(api, "get_coder_task", lambda task_id: None)
    assert client.get("/coder-tasks/1").status_code == 404


@pytest.mark.parametrize("action, function", [("approve", "approve"), ("setup", "set_up"), ("run", "run_command")])
def test_busy_copy_is_left_alone(api, client, monkeypatch, action, function):
    monkeypatch.setattr(api, "task_for_copy", lambda copy_id: 7 if copy_id == "ab12cd34" else None)

    monkeypatch.setattr(api, function, lambda *args: pytest.fail("it ran"))
    response = client.post(f"/copies/ab12cd34/{action}")
    assert (response.status_code, response.json()) == (409, BUSY)


@pytest.mark.parametrize("path, body, call", [
    ("write", {"text": "Percent"}, ("write", 7, "Percent")),
    ("stop", {}, ("stop", 7)),
    ("continue", {}, ("carry_on", 7)),
    ("packages", {"allow": True, "digest": "ab"}, ("answer_packages", 7, True, "", "ab")),
    ("packages", {"allow": False, "reason": "big"}, ("answer_packages", 7, False, "big", "")),
    ("internet", {"allow": True, "ask_id": "ab"}, ("answer_internet", 7, True, "", False, "ab", "")),
    ("internet", {"allow": True, "ask_id": "ab", "key_name": "A_KEY"},
     ("answer_internet", 7, True, "", False, "ab", "A_KEY")),
    ("internet", {"allow": True, "again": True, "ask_id": "ab"}, ("answer_internet", 7, True, "", True, "ab", "")),
    ("internet", {"allow": False, "reason": "no"}, ("answer_internet", 7, False, "no", False, "", "")),
    ("approve", {"save_point": "work"}, ("approve_task", 7, "work")),
    ("approve", {"save_point": None}, ("approve_task", 7, None)),
    ("discard", {}, ("discard", 7)),
])
def test_actions_reach_the_task(api, client, monkeypatch, path, body, call):
    called = []
    monkeypatch.setattr(api.coder_actions, call[0], lambda *args: called.append((call[0], *args)) or {"ok": 1})
    assert client.post(f"/coder-tasks/7/{path}", json=body).status_code == 200
    assert called == [call]


def test_words_in_the_address_are_not_accepted(client):
    """Addresses are written to the server's log."""
    assert client.post("/coder-tasks", params={"prompt": "Fix it"}).status_code == 422
    assert client.post("/coder-tasks/7/write", params={"text": "x"}).status_code == 422


def test_approve_must_name_the_work(client):
    assert client.post("/coder-tasks/7/approve", json={}).status_code == 422


def test_refused_actions_say_why(api, client, monkeypatch):
    def refuse(task_id):
        raise api.coder_actions.NotNow("Stop it first.")

    def unknown(task_id):
        raise api.UnknownTask("There is no Coder task with that ID.")

    monkeypatch.setattr(api.coder_actions, "stop", refuse)
    response = client.post("/coder-tasks/7/stop")
    assert (response.status_code, response.json()) == (409, {"detail": "Stop it first."})
    monkeypatch.setattr(api.coder_actions, "stop", unknown)
    assert client.post("/coder-tasks/7/stop").status_code == 404


@pytest.mark.parametrize("prompt", ["", "x" * 4001])
def test_task_length(api, client, prompt):
    assert client.post("/coder-tasks", json={"prompt": prompt}).status_code == 422


def test_task_list_puts_what_needs_you_first(api, client, monkeypatch):
    monkeypatch.setattr(api, "list_coder_tasks", lambda: [
        (1, "a", "running"), (2, "b", "done"), (3, "c", "waiting"), (4, "d", "approved"), (5, "e", "failed"),
        (6, "f", "waiting")])
    listed = client.get("/coder-tasks").json()
    assert [(t["id"], t["state"]) for t in listed] == [
        (6, "needs you"), (3, "needs you"), (2, "ready to review"), (5, "failed"), (1, "working"), (4, "approved")]


def test_task_changes_come_from_save_points(api, client, monkeypatch):
    monkeypatch.setattr(api, "get_coder_task", lambda task_id: {"copy_id": "ab12cd34", "base": "user"})
    monkeypatch.setattr(api, "last_save_point", lambda task_id: "work")
    monkeypatch.setattr(api, "changes_between", lambda copies, copy_id, old, new: f"{copy_id} {old}..{new}")
    changes = client.get("/coder-tasks/7/changes")
    assert (changes.text, changes.headers["x-save-point"]) == ("ab12cd34 user..work", "work")
    monkeypatch.setattr(api, "last_save_point", lambda task_id: None)  # nothing was saved yet
    changes = client.get("/coder-tasks/7/changes")
    assert (changes.text, changes.headers["x-save-point"]) == ("ab12cd34 user..user", "")


SECRET = "sk-secret-value"


def test_no_answer_holds_the_key(api, client, monkeypatch):
    saved = {}
    monkeypatch.setattr(api.sandbox_client, "save_key", lambda name, value, websites: saved.update({name: (value, websites)}))
    monkeypatch.setattr(api.sandbox_client, "list_keys", lambda: {name: sites for name, (_, sites) in saved.items()})
    monkeypatch.setattr(api.sandbox_client, "remove_key", saved.pop)
    put = client.put("/keys/A_KEY", json={"value": SECRET, "websites": ["a.com"]})
    assert put.status_code == 200 and saved == {"A_KEY": (SECRET, ["a.com"])}
    listed = client.get("/keys")
    assert listed.json() == {"A_KEY": ["a.com"]}
    removed = client.delete("/keys/A_KEY")
    assert removed.status_code == 200 and saved == {}
    assert SECRET not in put.text + listed.text + removed.text


@pytest.mark.parametrize("body", [{"value": SECRET}, {"value": [SECRET], "websites": ["x.com"]},
                                  {"value": SECRET, "websites": SECRET}, SECRET])
def test_mistakes_do_not_repeat_the_key(client, body):
    response = client.put("/keys/A_KEY", json=body)
    assert response.status_code == 422 and SECRET not in response.text
    broken = client.put("/keys/A_KEY", content='{"value": "%s", oops' % SECRET, headers={"content-type": "application/json"})
    assert broken.status_code == 422 and SECRET not in broken.text


TYPED = {"address": "https://b.example/v1", "key": SECRET, "model": "m2", "message_tokens": 9000}


def test_ai_settings_never_return_the_key(api, client, monkeypatch, ai):
    monkeypatch.setattr(api, "try_ai", lambda settings: {"works": True, "text": "Works"})
    put = client.put("/ai-settings", json=TYPED)
    assert ai["key"] == SECRET
    tried = client.post("/ai-settings/test", json={**TYPED, "key": ""})
    assert tried.json() == {"works": True, "text": "Works"}
    shown = client.get("/ai-settings")
    tested = shown.json().pop("tested")
    assert tested["works"] is True and set(tested) == {"works", "text", "at"}
    assert shown.json() | {"tested": None} == put.json() == {
        "set_up": True, "address": "https://b.example/v1", "model": "m2", "message_tokens": 9000, "has_key": True,
        "tested": None, "problem": None, "paused_tasks": 1}
    assert SECRET not in put.text + tried.text + shown.text


@pytest.mark.parametrize("method, path", [("PUT", "/ai-settings"), ("POST", "/ai-settings/test")])
def test_ai_setting_mistakes_do_not_repeat_the_key(client, ai, method, path):
    before = dict(ai)
    for body in ({"key": SECRET}, {**TYPED, "message_tokens": SECRET}, {**TYPED, "key": [SECRET]}, SECRET):
        answer = client.request(method, path, json=body)
        assert answer.status_code == 422 and SECRET not in answer.text
    answer = client.request(method, path, json={**TYPED, "address": SECRET})  # pasted in the wrong place
    assert answer.status_code == 400 and SECRET not in answer.text
    assert ai == before


@pytest.mark.parametrize("method, path", [("PUT", "/ai-settings"), ("POST", "/ai-settings/test")])
def test_old_key_never_goes_to_a_new_address(api, client, monkeypatch, ai, method, path):
    before = dict(ai)
    monkeypatch.setattr(api, "try_ai", lambda settings: pytest.fail("the key was sent"), raising=False)
    answer = client.request(method, path, json={**TYPED, "key": ""})
    assert answer.status_code == 400 and "type its key again" in answer.json()["detail"]
    assert ai == before


def test_testing_does_not_save_or_lock_the_settings(api, client, monkeypatch, ai):
    def try_ai(settings):
        assert settings.key == "secret-of-a" and settings.model == "other"
        assert not ai.locked  # a worker that starts now must not wait for the AI
        return {"works": False, "text": "no"}

    monkeypatch.setattr(api, "try_ai", try_ai, raising=False)
    answer = client.post("/ai-settings/test", json={"address": "https://a.example/v1", "model": "other",
                                                    "message_tokens": 6000})
    assert answer.json() == {"works": False, "text": "no"}
    shown = client.get("/ai-settings").json()
    assert shown["model"] == "m" and shown["tested"] is None


def test_no_ai_no_task(api, client, monkeypatch, ai):
    ai.update(address=None, key=None, model=None, message_tokens=None)
    monkeypatch.setattr(api, "make_copy", lambda *args: pytest.fail("it was copied"))
    monkeypatch.setattr(api, "add_task", lambda *args: pytest.fail("it was added"))
    for answer in (client.post("/coder-tasks", json={"prompt": "x"}), client.post("/tasks", params={"prompt": "x"})):
        assert answer.status_code == 409 and answer.json() == {"detail": "Set up your AI first, under Settings."}
    assert client.get("/ai-settings").json()["set_up"] is False


def test_other_websites_cannot_change_the_ai(client, ai):
    before = dict(ai)
    assert client.put("/ai-settings", json=TYPED, headers={"Origin": "https://evil.example"}).status_code == 403
    assert ai == before


@pytest.mark.parametrize("path, headers, status", [
    ("/keys", {}, 200), ("/keys", {"Origin": "https://evil.example"}, 403), ("/keys", {"Host": "evil.example"}, 400),
    ("/docs", {}, 200)])
def test_no_other_website_can_show_an_answer_inside_its_own(api, client, monkeypatch, path, headers, status):
    """Or it could trick the user into clicking Approve."""
    monkeypatch.setattr(api.sandbox_client, "list_keys", dict)
    answer = client.get(path, headers=headers)
    assert answer.status_code == status
    assert "frame-ancestors 'none'" in answer.headers["content-security-policy"]
    assert answer.headers["x-frame-options"] == "DENY"


def test_the_page_runs_only_its_own_scripts(api, client, monkeypatch):
    monkeypatch.setattr(api.sandbox_client, "list_keys", dict)
    assert "default-src 'self'" in client.get("/keys").headers["content-security-policy"]
    assert "default-src" not in client.get("/docs").headers["content-security-policy"]  # its scripts are elsewhere


@pytest.mark.parametrize("path, body", [("/copies", None), ("/coder-tasks", {"prompt": "Fix it"})])
def test_nothing_is_copied_before_the_project_is_trusted(api, client, monkeypatch, trusted, path, body):
    trusted.clear()
    monkeypatch.setattr(api, "make_copy", lambda *args: pytest.fail("it was copied"))
    answer = client.post(path, json=body)
    assert answer.status_code == 409
    assert answer.json() == {"detail": "Say that you trust this project first, on the page or with POST /project/trust."}


def test_trusting_another_folder_than_was_shown_is_refused(client, trusted):
    trusted.clear()
    assert client.post("/project/trust", json={"folder": "C:/other"}).status_code == 409
    assert trusted == set()


def test_trust_is_asked_once(api, client, monkeypatch, trusted):
    trusted.clear()
    monkeypatch.setattr(api, "make_copy", lambda *args: "ab12cd34")
    monkeypatch.setattr(api, "add_coder_task", lambda prompt, copy_id: 7)
    assert client.get("/project").json() == {"folder": "C:/project", "trusted": False}
    assert client.post("/project/trust", json={"folder": "C:/project"}).status_code == 200
    assert client.get("/project").json() == {"folder": "C:/project", "trusted": True}
    assert client.post("/coder-tasks", json={"prompt": "Fix it"}).status_code == 200
