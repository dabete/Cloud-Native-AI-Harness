import os
import time

from .tools import *
from .tool_definitions import *

from groq import Groq
from groq import RateLimitError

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


# outer loop asks questions
while True:
    my_input = input("> ")
    messages.append({"role": "user", "content": my_input})

    # inner loop makes tool calls
    reply = None
    for step in range(10):
        response = create_with_retry(
            messages=messages, tools=tools, model="openai/gpt-oss-20b"
        )
        reply = response.choices[0].message
        messages.append(reply)

        if not reply.tool_calls:
            break

        for tool_call in reply.tool_calls:
            function_response = execute_tool_call(tool_call)
            # add tool result to messages
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "name": tool_call.function.name,
                    "content": str(function_response),
                }
            )
    else:
        print("Stopped: hit the 10-step limit for tool calls")

    if reply is not None:
        print(reply.content)
