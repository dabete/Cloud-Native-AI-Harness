import threading
import os
import time
from groq import Groq
from .budget_enforcement import Budget
from .config import Config
from .conversation import run_task, resume
from .database import *
from .logger import Logger


def heartbeat_loop(task_id, stop):
    while not stop.wait(5):
        heartbeat(task_id)


def main():
    # setup
    # sized for Groq's free tier: 8000 tokens/min shared by all workers, 1000 requests/day
    config = Config(max_llm_calls=15, max_tool_calls=10, max_seconds=300.0, max_tokens=20000)
    # DURABLE=0 throws away saved progress when a task is picked up again;
    # it only exists so the crash benchmark can compare against a harness without durable execution
    durable = os.environ.get("DURABLE", "1") != "0"
    budget = Budget(config)
    logger = Logger("logs/run.jsonl")
    client = Groq(api_key=os.environ.get("GROQ_API_KEY"))
    create_tables()

    while True:
        # reap tasks
        reaped = reap_tasks()
        if reaped:
            print(f"Put {reaped} stuck task(s) back to pending")

        task = claim_task()
        if task is None:
            time.sleep(1)
            continue

        (task_id, prompt) = task
        print(f"Running task {task_id}")
        # a new task has no saved steps, so this is a fresh start; a reaped task carries on
        if not durable:
            delete_steps(task_id)
        (saved, last_step_number, models_last_reply) = resume(task_id)
        messages = [{"role": "user", "content": prompt}] + saved

        # heartbeat on a separate thread
        stop = threading.Event()
        thread = threading.Thread(target=heartbeat_loop, args=(task_id, stop))
        thread.start()

        try:
            run_task(
                messages,
                client,
                budget,
                logger,
                task_id,
                start_step=last_step_number,
                pending_reply=models_last_reply,
            )
            update_task_status(task_id, "done")
        except Exception as e:
            print(f"Task {task_id} failed: {e}")
            update_task_status(task_id, "failed")
        finally:
            stop.set()
            thread.join()


if __name__ == "__main__":
    main()
