import pytest
from fastapi.testclient import TestClient

import harness.database as database
from harness.project_copy import Clash, CopyError, UnknownCopy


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
        raise error("the reason")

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
