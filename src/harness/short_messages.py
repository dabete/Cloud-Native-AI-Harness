"""Fit a conversation into the size an AI accepts. The saved steps are never changed, only what is sent."""
import json

LEFT_OUT = "[Left out to save space]"
READ_AGAIN = "[Left out to save space: call the tool again if you need it]"  # only for tools that change nothing
CUT = "\n[The rest was cut to save space]"
CUT_ARGUMENT = " [The rest is left out here to save space. The tool got all of it]"
READ_ONLY = ("list_files", "search", "read_file")
SHORTEST = 300  # characters: enough for an error message


def tokens(value) -> int:
    """A rough size that errs on the high side for code."""
    return len(json.dumps(value)) // 3


def _cut(text: str, size: int, note: str) -> str:
    return text if len(text) <= size + len(note) else text[:size] + note


def _shorten_arguments(message: dict, keep: frozenset = frozenset()) -> None:
    calls = []
    for call in message.get("tool_calls") or []:
        function = call["function"]
        if call["id"] in keep:
            calls.append(call)
            continue
        try:
            arguments = {name: _cut(value, SHORTEST, CUT_ARGUMENT) if isinstance(value, str) else value
                         for name, value in json.loads(function["arguments"]).items()}
            function = {**function, "arguments": json.dumps(arguments)}
        except (ValueError, AttributeError):
            pass  # not valid arguments, so left as they are
        calls.append({**call, "function": function})
    if calls:
        message["tool_calls"] = calls


def _asked_for(messages: list[dict], kept: frozenset[int]) -> frozenset[str]:
    """The IDs of the calls whose results are the user's words."""
    return frozenset(messages[i]["tool_call_id"] for i in kept if messages[i]["role"] == "tool")


def kept_size(messages: list[dict], kept: frozenset[int]) -> int:
    """The size of the user's words, with the question each answer belongs to."""
    ids = _asked_for(messages, kept)
    calls = [call for message in messages for call in message.get("tool_calls") or [] if call["id"] in ids]
    return sum(tokens(messages[i]) for i in kept) + sum(tokens(call) for call in calls)


def _remnants(sent: list[dict], start: int, end: int, kept: frozenset[int]) -> list[dict]:
    """What must stay of a dropped exchange: the user's words, and a kept answer's question."""
    left = []
    for i in range(start, end):
        if i not in kept:
            continue
        if sent[i]["role"] == "tool":
            calls = [call for call in sent[start]["tool_calls"] if call["id"] == sent[i]["tool_call_id"]]
            left.append({key: value for key, value in sent[start].items() if key != "reasoning"} | {"tool_calls": calls})
        left.append(sent[i])
    return left


def fit(messages: list[dict], limit: int, kept: frozenset[int] = frozenset()) -> list[dict]:
    """Shorten the oldest parts first. The task, the newest exchange and the `kept` messages (what the user
    wrote, by index) always stay word for word."""
    replies = [i for i, message in enumerate(messages) if message["role"] == "assistant"]
    if not replies or tokens(messages) <= limit:
        return list(messages)
    first, newest = replies[0], replies[-1]
    keep_ids = _asked_for(messages, kept)
    sent = [dict(message) for message in messages]

    for message in sent[:newest]:
        message.pop("reasoning", None)
    for i, message in enumerate(sent[:newest]):
        if tokens(sent) <= limit:
            return sent
        if i in kept:
            continue
        if message["role"] == "tool":
            note = READ_AGAIN if message.get("name") in READ_ONLY else LEFT_OUT
            if len(message["content"]) > max(len(note), SHORTEST):
                message["content"] = note
        else:
            _shorten_arguments(message, keep_ids)

    # An exchange is a reply and everything up to the next reply, so no call loses its result.
    shortened = sent
    for n, start in enumerate(replies[1:], 1):
        if tokens(sent) <= limit:
            return sent
        dropped = [m for a, b in zip(replies[:n], replies[1:n + 1]) for m in _remnants(shortened, a, b, kept)]
        sent = shortened[:first] + dropped + shortened[start:]

    if tokens(sent) > limit:
        for message in sent:
            if message["role"] == "assistant":
                _shorten_arguments(message, keep_ids)
    users = [message for i, message in enumerate(shortened) if i in kept]
    results = [message for message in sent if message["role"] == "tool" and not any(m is message for m in users)]

    full = [message["content"] for message in results]
    share = limit * 3 // max(len(results), 1)
    while results and tokens(sent) > limit and share >= SHORTEST:
        for message, content in zip(results, full):
            message["content"] = _cut(content, share, CUT)
        share = share * 9 // 10
    return sent
