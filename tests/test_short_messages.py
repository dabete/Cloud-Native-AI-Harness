import copy
import json

import pytest

from harness import ai_settings
from harness.short_messages import fit, tokens

HEAD = [{"role": "system", "content": "rules"}, {"role": "user", "content": "the task"}]


def exchange(n, size, calls=1):
    ids = [f"c{n}_{i}" for i in range(calls)]
    return [{"role": "assistant", "reasoning": "r" * 300, "tool_calls": [
                {"id": i, "type": "function", "function": {"name": "read_file", "arguments": "{}"}} for i in ids]},
            *[{"role": "tool", "tool_call_id": i, "name": "read_file", "content": f"{n}" * size} for i in ids]]


def check_valid(messages):
    """Every tool call is followed by its results, and no result is alone."""
    waiting = []
    for message in messages:
        if message["role"] == "tool":
            assert message["tool_call_id"] == waiting.pop(0)
        else:
            assert waiting == []
            waiting = [c["id"] for c in message.get("tool_calls", [])]
    assert waiting == []


def test_short_conversation_is_sent_whole():
    messages = HEAD + exchange(1, 10)
    assert fit(messages, 6000) == messages


def test_oldest_results_are_shortened_first():
    messages = HEAD + exchange(1, 6000) + exchange(2, 6000) + exchange(3, 6000)
    before = copy.deepcopy(messages)
    sent = fit(messages, 5000)
    check_valid(sent)
    assert tokens(sent) <= 5000 and messages == before
    assert "call the tool again" in sent[3]["content"]
    assert [sent[5]["content"], sent[7]["content"]] == ["2" * 6000, "3" * 6000]


def test_very_long_conversation_keeps_the_task_and_the_newest_steps():
    messages = HEAD + [m for n in range(1, 200) for m in exchange(n, 300)]
    sent = fit(messages, 2000)
    check_valid(sent)
    assert tokens(sent) <= 2000
    assert sent[:2] == HEAD and sent[-2:] == messages[-2:]


def test_several_large_results_at_once_are_cut_to_fit():
    sent = fit(HEAD + exchange(1, 6000, calls=6), 6000)
    check_valid(sent)
    assert tokens(sent) <= 6000
    assert all("cut" in m["content"] for m in sent if m["role"] == "tool")


def test_test_feedback_is_kept():
    feedback = [{"role": "assistant", "content": "Done"}, {"role": "user", "content": "tests failed"}]
    sent = fit(HEAD + exchange(1, 9000) + feedback, 1500)
    check_valid(sent)
    assert sent[-2:] == feedback


def result(n, name, content):
    return [{"role": "assistant", "tool_calls": [{"id": f"x{n}", "type": "function", "function": {
                "name": name, "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": f"x{n}", "name": name, "content": content}]


def test_short_results_stay_and_commands_are_not_suggested_again():
    messages = HEAD + result(1, "edit_file", "Edited a.py") + result(2, "run_command", "y" * 9000) + exchange(3, 6000)
    sent = fit(messages, 3000)
    check_valid(sent)
    assert sent[3]["content"] == "Edited a.py"
    assert "again" not in sent[5]["content"] and len(sent[5]["content"]) < 100


def writes(n, size):
    arguments = json.dumps({"name": "big.py", "content": "z" * size})
    return [{"role": "assistant", "tool_calls": [{"id": f"w{n}", "type": "function", "function": {
                "name": "write_file", "arguments": arguments}}]},
            {"role": "tool", "tool_call_id": f"w{n}", "name": "write_file", "content": "Error: " + "why " * 60}]


@pytest.mark.parametrize("messages", [HEAD + writes(1, 40_000), HEAD + writes(1, 40_000) + exchange(2, 3000)])
def test_large_writes_are_shortened_and_results_stay_readable(messages):
    before = copy.deepcopy(messages)
    sent = fit(messages, 4000)
    check_valid(sent)
    assert tokens(sent) <= 4000 and messages == before
    assert json.loads(sent[2]["tool_calls"][0]["function"]["arguments"])["name"] == "big.py"
    assert sent[3]["content"] == messages[3]["content"]


def asked(n, answer):
    """A reply that reads a file and asks the user; the answer is the last message."""
    return [{"role": "assistant", "reasoning": "r" * 300, "tool_calls": [
                {"id": f"r{n}", "type": "function", "function": {"name": "read_file", "arguments": "{}"}},
                {"id": f"q{n}", "type": "function", "function": {
                    "name": "ask_user", "arguments": json.dumps({"question": "Percent or amount?"})}}]},
            {"role": "tool", "tool_call_id": f"r{n}", "name": "read_file", "content": "x" * 3000},
            {"role": "tool", "tool_call_id": f"q{n}", "name": "ask_user", "content": answer}]


def test_users_words_survive_any_length():
    said = {"role": "user", "content": "Use the shop's own rounding. " * 20}
    messages = (HEAD + exchange(1, 3000) + exchange(2, 3000) + exchange(3, 3000) + [said]
                + exchange(4, 3000) + asked(5, "Percent, " * 50)
                + [m for n in range(6, 31) for m in exchange(n, 3000)])
    kept = frozenset({8, 13})
    assert messages[8] is said and messages[13]["tool_call_id"] == "q5"
    before = copy.deepcopy(messages)
    sent = fit(messages, 1500, kept=kept)  # small enough that the exchange with the question is dropped
    check_valid(sent)
    assert tokens(sent) <= 1500 and messages == before
    assert said in sent and messages[13] in sent
    asking = [m for m in sent if any(c["id"] == "q5" for c in m.get("tool_calls") or [])]
    assert [[c["id"] for c in m["tool_calls"]] for m in asking] == [["q5"]]

    assert json.loads(asking[0]["tool_calls"][0]["function"]["arguments"]) == {"question": "Percent or amount?"}
    assert sent[-1]["tool_call_id"] == "c30_0" and len(sent[-1]["content"]) >= 300



def test_kept_size_counts_the_words_and_their_question():
    from harness.short_messages import kept_size
    messages = HEAD + asked(1, "yes")
    assert kept_size(messages, frozenset({1, 4})) == (
        tokens(messages[1]) + tokens(messages[4]) + tokens(messages[2]["tool_calls"][1]))


@pytest.mark.parametrize("size", [ai_settings.FEWEST, 6_000, 50_000])
def test_full_allowance_still_fits(size):
    import harness.coder as coder
    from harness.short_messages import kept_size
    limit = size - tokens(coder.CoderTools.schemas)
    words = size * 3400 // 6_000
    messages = [{"role": "system", "content": coder.INSTRUCTIONS}, {"role": "user", "content": "p" * words},
                *exchange(1, 3000), {"role": "user", "content": "u" * words}, *exchange(2, 9000)]
    kept = frozenset({1, 4})
    assert kept_size(messages, kept) <= size * 2 // 5
    sent = fit(messages, limit, kept=kept)
    check_valid(sent)
    assert tokens(sent) <= limit and messages[4] in sent and len(sent[-1]["content"]) >= 300
