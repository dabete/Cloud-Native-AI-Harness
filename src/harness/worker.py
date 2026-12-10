import os
import time
from groq import Groq
from .budget_enforcement import Budget
from .config import Config
from .conversation import run_task
from .database import *
from .logger import Logger


def main():
    # setup
    config = Config(25, 10, 120.0, 2000)
    budget = Budget(config)
    logger = Logger("logs/run.jsonl")
    client = Groq(api_key=os.environ.get("GROQ_API_KEY"))
    create_tables()

    while True:
        task = claim_task()
        if task is None:
            time.sleep(1)
            continue

        (task_id, prompt) = task
        print(f"Running task {task_id}")
        messages = [{"role": "user", "content": prompt}]
        try:
            run_task(messages, client, budget, logger, task_id)
            update_task_status(task_id, "done")
        except Exception as e:
            print(f"Task {task_id} failed: {e}")
            update_task_status(task_id, "failed")


if __name__ == "__main__":
    main()
