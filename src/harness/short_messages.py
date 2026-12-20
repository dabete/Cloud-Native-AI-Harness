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


def _shorten_arguments(message: dict) -> None:
    calls = []
    for call in message.get("tool_calls") or []:
        function = call["function"]
        try:
            arguments = {name: _cut(value, SHORTEST, CUT_ARGUMENT) if isinstance(value, str) else value
                         for name, value in json.loads(function["arguments"]).items()}
            function = {**function, "arguments": json.dumps(arguments)}
        except (ValueError, AttributeError):
            pass  # not valid arguments, so left as they are
        calls.append({**call, "function": function})
    if calls:
        message["tool_calls"] = calls


def fit(messages: list[dict], limit: int) -> list[dict]:
    """Shorten the oldest parts first. The task and the newest exchange always stay."""
    replies = [i for i, message in enumerate(messages) if message["role"] == "assistant"]
    if not replies or tokens(messages) <= limit:
        return list(messages)
    first, newest = replies[0], replies[-1]
    sent = [dict(message) for message in messages]

    for message in sent[:newest]:
        message.pop("reasoning", None)
    for message in sent[:newest]:
        if tokens(sent) <= limit:
            return sent
        if message["role"] == "tool":
            note = READ_AGAIN if message.get("name") in READ_ONLY else LEFT_OUT
            if len(message["content"]) > max(len(note), SHORTEST):
                message["content"] = note
        else:
            _shorten_arguments(message)

    # An exchange is a reply and everything up to the next reply, so no call loses its result.
    for start in replies[1:]:
        if tokens(sent) <= limit:
            return sent
        sent = sent[:first] + sent[len(sent) - (len(messages) - start):]

    if tokens(sent) > limit:
        _shorten_arguments(sent[first])
    results = [message for message in sent if message["role"] == "tool"]
    full = [message["content"] for message in results]
    share = limit * 3 // max(len(results), 1)
    while results and tokens(sent) > limit and share >= SHORTEST:
        for message, content in zip(results, full):
            message["content"] = _cut(content, share, CUT)
        share = share * 9 // 10
    return sent
