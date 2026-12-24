import os
from uuid import uuid4

from .tools import *
from .tool_definitions import *
from .ai_settings import bring_in, saved
from .config import Config
from .budget_enforcement import Budget
from .database import *
from .model_client import ModelClient, OpenAICompatibleClient
from .logger import Logger
from .logger import LogKind


def check_budget_violated(budget, include_tool_calls=True):
    # budget enforcement
    (constraints_violated, issues) = budget.constraints_violated(include_tool_calls)
    if constraints_violated:
        print("Budget enforced. Constraints violated:")
        for issue in issues:
            print(issue)

    return (constraints_violated, issues)


STOPPED = "Not run: the user stopped the task"


class NeedsUser(Exception):
    """Raised by a tool that must wait for the user. args[0] is what to save about the wait."""


class BasicTools:
    """What the loop asks of a set of tools. The Coder has its own."""

    schemas = tools

    def in_order(self, calls: list[dict]) -> list[dict]:
        """The order to run one reply's tool calls in."""
        return calls

    def stopped(self) -> bool:
        """Checked before each AI request and each tool. True ends the run."""
        return False

    def messages_to_send(self, messages: list[dict]) -> list[dict]:
        return messages

    def execute(self, tool_call: dict) -> str:
        return str(execute_tool_call(tool_call))

    def save_point(self) -> str | None:
        """Called after each tool, before its step is saved. The ID is saved with the step."""
        return None

    def review(self, messages: list[dict]) -> tuple[str, str] | None:
        """The model gave its answer. None accepts it; (step kind, text) goes back as a user message."""
        return None


def run_task(
    messages,
    client: ModelClient,
    budget,
    logger,
    task_id,
    start_step=0,
    pending_reply: dict | None = None,
    toolset: BasicTools | None = None,
    pickup: int | None = None,
    spent: tuple[int, int, float] = (0, 0, 0.0),
):
    """Run the agent loop until the model answers or the budget stops it. Returns the last reply."""
    toolset = toolset or BasicTools()
    budget.reset()
    budget.restore(*spent)
    logger.start_run()

    def save(kind, content, tokens=None, save_point=None, finish_reason=None):
        nonlocal step_number
        step_number += 1
        add_step(
            task_id=task_id,
            step_number=step_number,
            kind=kind,
            content=content,
            tokens=tokens,
            pickup=pickup,
            save_point=save_point,
            seconds=budget.return_elapsed_time(),
            **({"finish_reason": finish_reason} if finish_reason else {}),
        )

    # inner loop makes tool calls
    reply = None
    step_number = start_step
    while True:
        if pending_reply is not None:
            # resumed: finish the model's last request before asking it anything new
            reply = pending_reply
            pending_reply = None
        else:
            # tool limit skipped here so the model can still answer from the tool results it already has
            (constraints_violated, issues) = check_budget_violated(
                budget, include_tool_calls=False
            )
            if constraints_violated:
                logger.log(LogKind.STOP, budget, reason=issues)
                break
            if toolset.stopped():
                logger.log(LogKind.STOP, budget, reason="stopped by the user")
                break

            budget.increment_llm_calls()
            response = client.ask(toolset.messages_to_send(messages), toolset.schemas)
            reply = response.message
            # the client saw only what was sent, so it can miss an ID from a step that was left out
            used = {call["id"] for m in messages for call in m.get("tool_calls") or []}
            for call in reply.get("tool_calls") or []:
                if call["id"] in used:
                    call["id"] = uuid4().hex[:9]
                used.add(call["id"])
            budget.update_tokens(response.tokens)
            logger.log(
                LogKind.MODEL_CALL,
                budget,
                tokens=response.tokens,
                finish_reason=response.finish_reason,
            )
            save("model_reply", reply, tokens=response.tokens, finish_reason=response.finish_reason)
            messages.append(reply)

        if not reply.get("tool_calls"):
            feedback = toolset.review(messages)
            if feedback is not None:
                kind, text = feedback
                messages.append({"role": "user", "content": text})
                save(kind, messages[-1])
                continue
            logger.log(LogKind.STOP, budget, reason="done")
            break

        # check once per batch: every tool call must get a result or the API rejects the history
        (constraints_violated, issues) = check_budget_violated(budget)
        stopped = False
        for tool_call in toolset.in_order(reply["tool_calls"]):
            if fetch_saved_result(task_id, tool_call["id"]) is not None:
                continue  # already ran before a crash, and resume put it back in messages
            save_point = None
            stopped = stopped or toolset.stopped()
            if constraints_violated:
                content = "Not run: budget exceeded"
            elif stopped:
                content = STOPPED
            else:
                budget.increment_tool_calls()
                content = toolset.execute(tool_call)
                save_point = toolset.save_point()
            logger.log(
                LogKind.TOOL_CALL,
                budget,
                tool=tool_call["function"]["name"],
                input=tool_call["function"]["arguments"],
                result_size=len(content),
                error=content if content.startswith("Error:") else None,
            )
            # add tool result to messages
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call["id"],
                    "name": tool_call["function"]["name"],
                    "content": content,
                }
            )
            save("tool_result", messages[-1], save_point=save_point)  # whole message so resume can rebuild it

        if constraints_violated or stopped:
            logger.log(LogKind.STOP, budget, reason=issues or "stopped by the user")
            break


    return reply


def resume(task_id):
    # resumes the task if agent was cut off mid way - durable execution
    # rebuilds messages; a task with no saved steps comes back empty, which is a fresh start
    saved = build_steps_from_task(task_id=task_id)
    models_last_reply = None
    for i in range(len(saved) - 1, -1, -1):
        if saved[i]["role"] == "user":
            break  # the last answer was sent back, so the model must be asked again
        if saved[i]["role"] == "assistant":
            models_last_reply = saved[i]
            break
    last_step_number = len(saved)

    return (saved, last_step_number, models_last_reply)


def main():
    config = Config(25, 10, 120.0, 2000)
    budget = Budget(config)
    logger = Logger("logs/run.jsonl")
    create_tables()
    with locked_ai_settings() as row:
        bring_in(row, os.environ)
    settings = saved(row)
    if settings is None:
        raise SystemExit(row["env_problem"] or "No AI is set up yet: add AI_API_KEY to the .env file.")
    client = OpenAICompatibleClient(settings)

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
        if reply is not None and reply.get("content") is not None:
            print(reply["content"])


if __name__ == "__main__":
    main()
