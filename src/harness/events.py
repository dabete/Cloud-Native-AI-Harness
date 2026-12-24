"""What an open page is told: the task list, and one task's new steps and state."""
import asyncio

from fastapi.concurrency import run_in_threadpool
from fastapi.sse import ServerSentEvent


async def updates(read_list, read_open, after: int, pause: float = 1.0):
    """Look again and again, and send only what is new. Steps go first, so a question never arrives before the work
    that led to it. A step's number is the message's ID: after a lost connection, the browser gives the last one."""
    sent_list = sent_task = None  # nothing yet, so a new connection always gets both
    while True:
        tasks = await run_in_threadpool(read_list)
        if tasks != sent_list:
            sent_list = tasks
            yield ServerSentEvent(event="tasks", data=tasks)
        if read_open:
            steps, task = await run_in_threadpool(read_open, after)
            for step in steps:
                after = step["number"]
                yield ServerSentEvent(event="step", id=str(after), data=step)
            if task != sent_task:
                sent_task = task
                yield ServerSentEvent(event="task", data=task)
        await asyncio.sleep(pause)
