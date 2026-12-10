import os
import time

from .tools import *
from .tool_definitions import *
from .config import Config
from .budget_enforcement import Budget
from .database import *

from groq import Groq
from groq import BadRequestError, RateLimitError
from groq.types.chat import ChatCompletionMessage
from .logger import Logger
from .logger import LogKind

MODEL = "openai/gpt-oss-20b"
# several workers share one per-minute token limit, so allow enough tries to outlast a minute
MAX_TRIES = 10


# helper method
def create_with_retry(client, **kwargs):
    for attempt in range(MAX_TRIES):
        try:
            return client.chat.completions.create(**kwargs)
        except RateLimitError as e:
            wait = e.response.headers.get("retry-after")
            wait = (
                float(wait) if wait else 2**attempt
            )  # if no wait then use exponential backoff
            print(f"Rate limited, waiting {wait}s...")
            time.sleep(wait)
        except BadRequestError as e:
            # the model wrote a tool call that doesn't match the tool's schema; asking again usually fixes it
            if "tool_use_failed" not in str(e):
                raise
            print("Model wrote an invalid tool call, asking again...")
    raise RuntimeError(f"Model call still failing after {MAX_TRIES} tries")


def check_budget_violated(budget, include_tool_calls=True):
    # budget enforcement
    (constraints_violated, issues) = budget.constraints_violated(include_tool_calls)
    if constraints_violated:
        print("Budget enforced. Constraints violated:")
        for issue in issues:
            print(issue)

    return (constraints_violated, issues)


def run_task(
    messages, client, budget, logger, task_id, start_step=0, pending_reply=None
):
    """Run the agent loop until the model answers or the budget stops it. Returns the last reply."""
    budget.reset()
    logger.start_run()

    # inner loop makes tool calls
    reply = None
    step_number = start_step
    while True:
        # tool limit skipped here so the model can still answer from the tool results it already has
        (constraints_violated, issues) = check_budget_violated(
            budget, include_tool_calls=False
        )
        if constraints_violated:
            logger.log(LogKind.STOP, budget, reason=issues)
            break

        if pending_reply is not None:
            # resumed: finish the model's last request before asking it anything new
            reply = pending_reply
            pending_reply = None
        else:
            budget.increment_llm_calls()
            response = create_with_retry(
                client, messages=messages, tools=tools, model=MODEL
            )
            reply = response.choices[0].message
            budget.update_tokens(response.usage.total_tokens)
            logger.log(
                LogKind.MODEL_CALL,
                budget,
                tokens=response.usage.total_tokens,
                finish_reason=response.choices[0].finish_reason,
            )
            step_number += 1
            add_step(
                task_id=task_id,
                step_number=step_number,
                kind="model_reply",
                content=reply.model_dump(exclude_none=True),
                tokens=response.usage.total_tokens,
            )
            messages.append(reply)

        if not reply.tool_calls:
            logger.log(LogKind.STOP, budget, reason="done")
            break

        # check once per batch: every tool call must get a result or the API rejects the history
        (constraints_violated, issues) = check_budget_violated(budget)
        for tool_call in reply.tool_calls:
            if fetch_saved_result(task_id, tool_call.id) is not None:
                continue  # already ran before a crash, and resume put it back in messages
            if constraints_violated:
                content = "Not run: budget exceeded"
            else:
                budget.increment_tool_calls()
                content = str(execute_tool_call(tool_call))
            logger.log(
                LogKind.TOOL_CALL,
                budget,
                tool=tool_call.function.name,
                input=tool_call.function.arguments,
                result_size=len(content),
                error=content if content.startswith("Error:") else None,
            )
            # add tool result to messages
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "name": tool_call.function.name,
                    "content": content,
                }
            )
            step_number += 1
            add_step(
                task_id=task_id,
                step_number=step_number,
                kind="tool_result",
                content=messages[-1],  # whole message so resume can rebuild it
                tokens=None,
            )

        if constraints_violated:
            logger.log(LogKind.STOP, budget, reason=issues)
            break

    return reply


def resume(task_id):
    # resumes the task if agent was cut off mid way - durable execution
    # rebuilds messages; a task with no saved steps comes back empty, which is a fresh start
    saved = build_steps_from_task(task_id=task_id)
    models_last_reply = None
    for i in range(len(saved) - 1, -1, -1):
        if saved[i]["role"] == "assistant":
            models_last_reply = ChatCompletionMessage.model_validate(saved[i])
            break
    last_step_number = len(saved)

    return (saved, last_step_number, models_last_reply)


def main():
    config = Config(25, 10, 120.0, 2000)
    budget = Budget(config)
    logger = Logger("logs/run.jsonl")
    client = Groq(api_key=os.environ.get("GROQ_API_KEY"))
    create_tables()

    # outer loop asks questions
    while True:
        my_input = input("> ")
        if my_input == "resume":
            row = retrieve_last_task()
            if row is None:
                print("Nothing to resume: every task is finished.")
                continue
            (task_id, prompt) = row
            (saved, last_step_number, models_last_reply) = resume(task_id)
            messages = [{"role": "user", "content": prompt}] + saved
            reply = run_task(
                messages,
                client,
                budget,
                logger,
                task_id,
                start_step=last_step_number,
                pending_reply=models_last_reply,
            )
        else:
            messages = [{"role": "user", "content": my_input}]
            task_id = add_task(my_input, "running")
            reply = run_task(messages, client, budget, logger, task_id)
        # only reached if run_task returned; a crash leaves the task 'running' so it can be resumed
        update_task_status(task_id, "done")
        if reply is not None and reply.content is not None:
            print(reply.content)


if __name__ == "__main__":
    main()
