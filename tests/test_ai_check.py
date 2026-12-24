import json

import httpx
import pytest

from harness.ai_check import try_ai
from harness.ai_settings import AISettings

KEY = "secret-of-a"
CALL = {"id": "1", "type": "function", "function": {"name": "report_word", "arguments": '{"word": "ready"}'}}
IN_WORDS = "It answered but did not use the tool. Test again: if this stays, the Coder cannot work with it."
NO_TOOLS = "It answers but cannot use tools, so the Coder cannot work with it."
NO_MODEL = "There is no such model at this address, or the address is incomplete. Many end in /v1."
NOT_AN_AI = "Something answered, but not like an AI. Check the address: many end in /v1."
NOTHING = "Nothing answered at this address."


def says(**message):
    return httpx.Response(200, json={"choices": [
        {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": None, **message}}]})


def refuses(status, text="no"):
    return httpx.Response(status, json={"error": {"message": text}})


def result(*answers, address="http://a.example/v1"):
    answers, asked = list(answers), []

    def handle(request):
        asked.append(json.loads(request.content))
        answer = answers.pop(0)  # one request too many fails here
        if isinstance(answer, type):
            raise answer("problem", request=request)
        return answer

    done = try_ai(AISettings(address, KEY, "m"), httpx.Client(transport=httpx.MockTransport(handle)))
    assert not answers and "tools" in asked[0] and all("tools" not in request for request in asked[1:])
    return done


def test_works():
    assert result(says(tool_calls=[CALL])) == {"works": True, "text": "Works: it answers and can use tools."}


@pytest.mark.parametrize("answers, text", [
    ([says(content="ready")], IN_WORDS),
    ([refuses(400, "tool_use_failed: bad call")], IN_WORDS),
    ([refuses(400), says(content="hello")], NO_TOOLS),
    ([refuses(404), says(content="hello")], NO_TOOLS),
    ([refuses(401)], "The key was refused."),
    ([refuses(404), refuses(404)], NO_MODEL),
    ([refuses(429)], "The AI's usage limit is reached, so it could not be tested. Try again later."),
    ([refuses(400), refuses(429)], "The AI's usage limit is reached, so it could not be tested. Try again later."),
    ([httpx.Response(200, text="<html>hello</html>", headers={"content-type": "text/html"})], NOT_AN_AI),
    ([httpx.Response(200, text="not json", headers={"content-type": "application/json"})], NOT_AN_AI),
    ([httpx.Response(200, json={})], NOT_AN_AI),
    ([httpx.Response(200, json={"choices": []})], NOT_AN_AI),
    ([httpx.ConnectError], NOTHING),
    ([httpx.ReadTimeout], "Nothing answered within 60 seconds."),
])
def test_says_what_is_wrong(answers, text):
    assert result(*answers) == {"works": False, "text": text}


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
def test_localhost_is_the_app_itself(host):
    assert result(httpx.ConnectError, address=f"http://{host}:11434/v1")["text"] == (
        f"{NOTHING} For an AI on this computer, use host.docker.internal in place of {host}.")


def test_other_errors_are_shown_without_the_key():
    done = result(refuses(400), refuses(400, f"broken {KEY} " + "x" * 2000))
    assert done["works"] is False and done["text"].startswith("The AI refused: ")
    assert "[AI key hidden]" in done["text"] and KEY not in done["text"] and len(done["text"]) <= 500
    # not always the key: also a model or a country the account may not use
    assert "model not allowed" in result(refuses(403, "model not allowed"))["text"]
    assert result(refuses(500, "overloaded"))["text"].startswith("The AI refused: ")
