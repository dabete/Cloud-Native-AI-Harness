import httpx
import pytest
from fastapi.testclient import TestClient

import harness.sandbox_client as sandbox_client
import harness.sandbox_service as service
import harness.tool_definitions as tool_definitions
from harness.python_project import SandboxBusy, SandboxError, SandboxUnavailable

# the test client warns about the time limits the real client sets
pytestmark = pytest.mark.filterwarnings("ignore:You should not use the 'timeout'")

RESULT = {"passed": True, "exit_code": 0, "output": "ok"}


@pytest.fixture
def connected(monkeypatch):
    cleaned = []
    monkeypatch.setattr(service, "remove_leftovers", lambda: cleaned.append("containers"))
    monkeypatch.setattr(service, "clear_websites", lambda: cleaned.append("websites"))
    with TestClient(service.app, raise_server_exceptions=False) as client:
        assert cleaned == ["containers", "websites"]  # what the last run left behind goes when the service starts
        monkeypatch.setattr(sandbox_client, "_http", client)
        yield


def test_requests_reach_the_sandbox(connected, monkeypatch):
    monkeypatch.setattr(service, "set_up", lambda copy_id, relock: {**RESULT, "output": f"{copy_id} {relock}"})
    monkeypatch.setattr(service, "run_command", lambda copy_id, command, internet, key: {
        **RESULT, "output": f"{copy_id} {command} {internet} {key}"})
    monkeypatch.setattr(service, "run_python", lambda code: f"ran {code}")
    assert sandbox_client.set_up("ab12cd34") == {**RESULT, "output": "ab12cd34 False"}
    assert sandbox_client.set_up("ab12cd34", relock=True) == {**RESULT, "output": "ab12cd34 True"}
    assert sandbox_client.run_command("ab12cd34", "pytest") == {**RESULT, "output": "ab12cd34 pytest False None"}
    assert sandbox_client.run_command("ab12cd34", "curl x", internet=True) == {
        **RESULT, "output": "ab12cd34 curl x True None"}
    assert sandbox_client.run_command("ab12cd34", "x", key="A_KEY") == {**RESULT, "output": "ab12cd34 x False A_KEY"}
    assert tool_definitions.run_python("1") == "ran 1"


def test_refusals_come_back_as_they_are(connected, monkeypatch):
    def refuse(copy_id, relock):
        raise SandboxError("the reason")

    monkeypatch.setattr(service, "set_up", refuse)
    with pytest.raises(SandboxError, match="^the reason$"):
        sandbox_client.set_up("ab12cd34")


def test_unexpected_failure_is_explained(connected, monkeypatch):
    monkeypatch.setattr(service, "set_up", lambda copy_id, relock: 1 / 0)

    with pytest.raises(SandboxUnavailable, match="sandbox service failed"):
        sandbox_client.set_up("ab12cd34")


def test_service_down_does_not_end_the_task(monkeypatch):
    def down(request):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(sandbox_client, "_http",
                        httpx.Client(transport=httpx.MockTransport(down), base_url="http://sandbox"))
    call = {"function": {"name": "run_python", "arguments": '{"code": "1"}'}}
    assert tool_definitions.execute_tool_call(call).startswith("Error: Could not reach the sandbox service")
    with pytest.raises(SandboxUnavailable):
        sandbox_client.set_up("ab12cd34")


def test_stop_reaches_the_sandbox(connected, monkeypatch):
    stopped = []
    monkeypatch.setattr(service, "stop", stopped.append)
    assert sandbox_client.stop("ab12cd34") is None
    assert stopped == ["ab12cd34"]


def test_result_as_text():
    assert sandbox_client.as_text(RESULT) == "Passed (exit code 0)\n\nok"
    assert sandbox_client.as_text({"passed": False, "exit_code": None, "output": "slow"}) == "Failed\n\nslow"


def test_remove_packages_reaches_the_sandbox(connected, monkeypatch):
    removed = []
    monkeypatch.setattr(service, "remove_packages", removed.append)
    assert sandbox_client.remove_packages("ab12cd34") is None
    assert removed == ["ab12cd34"]


def test_keys_reach_the_store(connected, monkeypatch, tmp_path):
    monkeypatch.setattr(service.keys, "KEYS", tmp_path)
    assert sandbox_client.save_key("A_KEY", "secret-value", ["a.com"]) is None
    assert sandbox_client.list_keys() == {"A_KEY": ["a.com"]}
    assert sandbox_client.remove_key("A_KEY") is None
    assert sandbox_client.list_keys() == {}
    with pytest.raises(SandboxError, match="no saved key"):
        sandbox_client.remove_key("A_KEY")


@pytest.mark.parametrize("body", [{"name": "A_KEY", "value": "secret-value"}, "secret-value",
                                  {"name": "A_KEY", "value": ["secret-value"], "websites": "secret-value"}])
def test_mistakes_do_not_repeat_the_key(connected, body):
    response = sandbox_client._http.post("/keys/save", json=body)
    assert response.status_code == 422 and "secret-value" not in response.text


def test_busy_comes_back_as_busy(connected, monkeypatch):
    def busy(*args):
        raise SandboxBusy("Another command with a key is running.")

    monkeypatch.setattr(service, "run_command", busy)
    with pytest.raises(SandboxBusy, match="Another command"):
        sandbox_client.run_command("ab12cd34", "x", key="A_KEY")
