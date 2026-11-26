import os
import time

from .tools import *
from .tool_definitions import *
from .config import Config
from .budget_enforcement import Budget

from groq import Groq
from groq import RateLimitError

config = Config(25, 10, 120.0, 2000)
budget = Budget(config)

messages = []

client = Groq(
    api_key=os.environ.get("GROQ_API_KEY"),
)


# helper method
def create_with_retry(**kwargs):
    for attempt in range(5):
        try:
            return client.chat.completions.create(**kwargs)
        except RateLimitError as e:
            wait = e.response.headers.get("retry-after")
            wait = (
                float(wait) if wait else 2**attempt
            )  # if no wait then use exponential backoff
            print(f"Rate limited, waiting {wait}s...")
            time.sleep(wait)
    raise RuntimeError("Still rate limited after 5 tries")


def check_budget_violated(include_tool_calls=True):
    # budget enforcement
    (constraints_violated, issues) = budget.constraints_violated(include_tool_calls)
    if constraints_violated:
        print("Budget enforced. Constraints violated:")
        for issue in issues:
            print(issue)

    return constraints_violated


# outer loop asks questions
while True:
    my_input = input("> ")
    budget.reset()
    messages.append({"role": "user", "content": my_input})

    # inner loop makes tool calls
    reply = None
    while True:
        # tool limit skipped here so the model can still answer from the tool results it already has
        constraints_violated = check_budget_violated(include_tool_calls=False)
        if constraints_violated:
            break

        budget.increment_llm_calls()
        response = create_with_retry(
            messages=messages, tools=tools, model="openai/gpt-oss-20b"
        )
        reply = response.choices[0].message
        budget.update_tokens(response.usage.total_tokens)
        messages.append(reply)

        if not reply.tool_calls:
            break

        # check once per batch: every tool call must get a result or the API rejects the history
        constraints_violated = check_budget_violated()
        for tool_call in reply.tool_calls:
            if constraints_violated:
                content = "Not run: budget exceeded"
            else:
                budget.increment_tool_calls()
                content = str(execute_tool_call(tool_call))
            # add tool result to messages
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "name": tool_call.function.name,
                    "content": content,
                }
            )

        if constraints_violated:
            break

    if reply is not None and reply.content is not None:
        print(reply.content)
