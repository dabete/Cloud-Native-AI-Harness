"""Fit a conversation into the size an AI accepts. The saved steps are never changed, only what is sent."""
import json

LEFT_OUT = "[Left out to save space: call the tool again if you need it]"
CUT = "\n[The rest was cut to save space]"


def tokens(value) -> int:
    """A rough size that errs on the high side for code."""
    return len(json.dumps(value)) // 3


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
            message["content"] = LEFT_OUT

    # An exchange is a reply and everything up to the next reply, so no call loses its result.
    for start in replies[1:]:
        if tokens(sent) <= limit:
            return sent
        sent = sent[:first] + sent[len(sent) - (len(messages) - start):]

    results = [message for message in sent if message["role"] == "tool"]
    full = [message["content"] for message in results]
    share = limit * 3 // max(len(results), 1)
    while results and tokens(sent) > limit and share > 0:
        for message, content in zip(results, full):
            message["content"] = content if len(content) <= share else content[:share] + CUT
        share = share * 9 // 10
    return sent
