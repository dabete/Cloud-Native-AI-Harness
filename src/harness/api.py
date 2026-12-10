from fastapi import FastAPI, HTTPException
from .database import *

create_tables()

app = FastAPI()


@app.post("/tasks")
def submit_task(prompt: str):
    return {"id": add_task(prompt, "pending")}


@app.get("/tasks/{task_id}")
def check_task(task_id: int):
    task = get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")

    (id, prompt, status) = task
    return {
        "id": id,
        "prompt": prompt,
        "status": status,
        "steps": build_steps_from_task(task_id),
    }
