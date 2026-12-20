import os
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .database import *
from .project_copy import Clash, CopyError, UnknownCopy, approve, make_copy, show_changes
from .python_project import SandboxError
from .sandbox_client import run_command, set_up

PROJECT = Path("/project")
COPIES = Path("/copies")
SOURCE = os.environ.get("PROJECT_DIR", "")

create_tables()

app = FastAPI()


@app.middleware("http")
async def refuse_other_websites(request: Request, call_next):
    # Browsers send Origin on requests from web pages; scripts do not.
    origin = request.headers.get("origin")
    if origin is not None and urlsplit(origin).netloc != request.headers.get("host"):
        return JSONResponse({"detail": "Requests from other websites are refused."}, status_code=403)
    return await call_next(request)


app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


@app.exception_handler(CopyError)
@app.exception_handler(SandboxError)
def explain_refusal(request: Request, error: CopyError | SandboxError):
    status = 404 if isinstance(error, UnknownCopy) else 409 if isinstance(error, Clash) else 400
    return JSONResponse({"detail": str(error)}, status_code=status)


@app.post("/copies")
def start_copy():
    """Copy the project so the Coder can work on the copy."""
    return {"id": make_copy(PROJECT, COPIES, SOURCE)}


@app.get("/copies/{copy_id}/changes", response_class=PlainTextResponse)
def copy_changes(copy_id: str):
    """Show what changed in the copy."""
    return show_changes(COPIES, copy_id)


@app.post("/copies/{copy_id}/approve")
def approve_copy(copy_id: str):
    """Bring the approved changes back to the real project."""
    return {"changed": approve(PROJECT, COPIES, copy_id, SOURCE)}


def _as_text(result) -> str:
    code = "" if result["exit_code"] is None else f" (exit code {result['exit_code']})"
    return f"{'Passed' if result['passed'] else 'Failed'}{code}\n\n{result['output']}"


@app.post("/copies/{copy_id}/setup", response_class=PlainTextResponse)
def set_up_copy(copy_id: str):
    """Download the packages the project lists. Do this before running commands."""
    return _as_text(set_up(copy_id))


@app.post("/copies/{copy_id}/run", response_class=PlainTextResponse)
def run_in_copy(copy_id: str, command: str = "pytest"):
    """Run a command in the copy, with no internet."""
    return _as_text(run_command(copy_id, command))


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
