import threading
import os
import time
from .ai_settings import AISettings, bring_in, saved
from .budget_enforcement import Budget
from .coder import put_back, run_coder_task
from .config import Config
from .conversation import run_task, resume
from .database import *
from .logger import Logger
from .model_client import OpenAICompatibleClient


MAX_PICKUPS = 5


def heartbeat_loop(task_id, pickup, stop):
    while not stop.wait(5):
        heartbeat(task_id, pickup)


def next_task() -> tuple[tuple, AISettings] | None:
    """A task, with the AI to use until this worker lets it go."""
    if saved(read_ai_settings()) is None:
        return None  # the user has not set up an AI yet
    task = claim_task()
    # read again: the user may have saved others just before this task was taken
    return task and (task, saved(read_ai_settings()))


def run_claimed(task, settings: AISettings, budget, logger, durable):
    (task_id, prompt, pickup) = task
    print(f"Running task {task_id}")

    # heartbeat on a separate thread
    stop = threading.Event()
    thread = threading.Thread(target=heartbeat_loop, args=(task_id, pickup, stop))
    thread.start()

    is_coder = False
    try:
        client = OpenAICompatibleClient(settings)
        coder_task = get_coder_task(task_id)
        is_coder = coder_task is not None
        # every user action starts the count again, so only crashes in a row count
        if pickup - (coder_task["crashes_from"] if is_coder else 0) > MAX_PICKUPS:

            raise RuntimeError(f"This task stopped a worker {MAX_PICKUPS} times, so it was not tried again.")
        if is_coder:
            run_coder_task(task_id, prompt, pickup, client, logger, settings.message_tokens)
            return
        # a new task has no saved steps, so this is a fresh start; a reaped task carries on
        if not durable:
            delete_steps(task_id)
        (saved, last_step_number, models_last_reply) = resume(task_id)
        messages = [{"role": "user", "content": prompt}] + saved
        run_task(
            messages,
            client,
            budget,
            logger,
            task_id,
            start_step=last_step_number,
            pending_reply=models_last_reply,
            pickup=pickup,
        )
        update_task_status(task_id, "done", pickup)
    except LostTask as e:
        print(e)
    except Exception as e:
        print(f"Task {task_id} failed: {e}")
        try:
            if is_coder:
                try:
                    put_back(task_id, pickup)
                except LostTask:
                    raise
                except Exception as problem:
                    print(f"Could not put back the files of task {task_id}: {problem}")
            update_task_status(task_id, "failed", pickup, reason=str(e))
        except LostTask as lost:
            print(lost)
    finally:
        stop.set()
        thread.join()


def main():
    # setup
    # sized for Groq's free tier: 8000 tokens/min shared by all workers
    config = Config(max_llm_calls=15, max_tool_calls=10, max_seconds=300.0, max_tokens=20000)
    # DURABLE=0 throws away saved progress when a task is picked up again;
    # it only exists so the crash benchmark can compare against a harness without durable execution
    durable = os.environ.get("DURABLE", "1") != "0"
    budget = Budget(config)
    logger = Logger("logs/run.jsonl")
    create_tables()
    with locked_ai_settings() as row:
        bring_in(row, os.environ)
    if row["env_problem"]:
        print(row["env_problem"])

    while True:
        # reap tasks
        reaped = reap_tasks()
        if reaped:
            print(f"Put {reaped} stuck task(s) back to pending")

        taken = next_task()
        if taken is None:
            time.sleep(1)
            continue

        task, settings = taken
        run_claimed(task, settings, budget, logger, durable)


if __name__ == "__main__":
    main()
