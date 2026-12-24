import os
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.sse import EventSourceResponse
from pydantic import BaseModel, Field
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import coder_actions, sandbox_client
from .ai_check import try_ai
from .ai_settings import SettingsError, choose, record_test, save, saved, view
from .database import *
from .events import updates
from .keys import explain_mistake
from .project_copy import Clash, CopyError, UnknownCopy, approve, base, changes_between, make_copy, show_changes
from .python_project import SandboxError
from .sandbox_client import as_text, run_command, set_up
from .test_runs import now_passing

PROJECT = Path("/project")
COPIES = Path("/copies")
PAGE = Path("web/dist")  # built by the Dockerfile
SOURCE = os.environ.get("PROJECT_DIR", "")

create_tables()

app = FastAPI()
app.add_exception_handler(RequestValidationError, explain_mistake)


@app.middleware("http")
async def refuse_other_websites(request: Request, call_next):
    # Browsers send Origin on requests from web pages; scripts do not.
    origin = request.headers.get("origin")
    if origin is not None and urlsplit(origin).netloc != request.headers.get("host"):
        return JSONResponse({"detail": "Requests from other websites are refused."}, status_code=403)
    return await call_next(request)


app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


@app.middleware("http")  # added last, so it also sees the answers of the checks above
async def protect_the_page(request: Request, call_next):
    """No other website may show the app inside its own page, where it could trick the user into clicking Approve.
    Our page may load only our own files, so text from a task could not run even if it became HTML."""
    response = await call_next(request)
    rules = "frame-ancestors 'none'"
    if not request.url.path.startswith(("/docs", "/redoc")):  # these load their scripts from another website
        rules += "; default-src 'self'; base-uri 'none'; form-action 'none'"
    response.headers["Content-Security-Policy"] = rules
    response.headers["X-Frame-Options"] = "DENY"
    if request.url.path == "/":
        response.headers["Cache-Control"] = "no-cache"  # or a new version could be missed
    return response


@app.exception_handler(CopyError)
@app.exception_handler(SandboxError)
@app.exception_handler(SettingsError)
def explain_refusal(request: Request, error: CopyError | SandboxError | SettingsError):
    status = 404 if isinstance(error, UnknownCopy) else 409 if isinstance(error, Clash) else 400
    return JSONResponse({"detail": str(error)}, status_code=status)


@app.exception_handler(coder_actions.NotNow)
def not_now(request: Request, error: coder_actions.NotNow):
    return JSONResponse({"detail": str(error)}, status_code=409)


@app.exception_handler(UnknownTask)
def unknown_task(request: Request, error: UnknownTask):
    return JSONResponse({"detail": str(error)}, status_code=404)


def refuse_if_busy(copy_id: str):
    task_id = task_for_copy(copy_id)
    if task_id is not None:
        raise HTTPException(status_code=409, detail=f"This copy belongs to Coder task {task_id}. "
                                                    "Use the task's own actions.")


class Folder(BaseModel):
    folder: str


@app.get("/project")
def project():
    """The project the app works on, and whether the user said they trust it."""
    return {"folder": SOURCE, "trusted": is_trusted(SOURCE)}


@app.post("/project/trust")
def trust_project(shown: Folder):
    """Say that you trust the project: the Coder runs its code in a sandbox, and its text goes to your AI."""
    if shown.folder != SOURCE:  # PROJECT_DIR changed since the user looked
        raise HTTPException(status_code=409, detail="The app now works on another folder. Look again.")
    trust(SOURCE)


def refuse_if_not_trusted():
    if not is_trusted(SOURCE):
        raise HTTPException(status_code=409, detail="Say that you trust this project first, on the page or with "
                                                    "POST /project/trust.")


@app.post("/copies", dependencies=[Depends(refuse_if_not_trusted)])
def start_copy():
    """Copy the project so the Coder can work on the copy."""
    return {"id": make_copy(PROJECT, COPIES, SOURCE)}


@app.get("/copies/{copy_id}/changes", response_class=PlainTextResponse)
def copy_changes(copy_id: str):
    """Show what changed in the copy."""
    return show_changes(COPIES, copy_id)


@app.post("/copies/{copy_id}/approve", dependencies=[Depends(refuse_if_busy)])
def approve_copy(copy_id: str):
    """Bring the approved changes back to the real project."""
    return {"changed": approve(PROJECT, COPIES, copy_id, SOURCE)}


@app.post("/copies/{copy_id}/setup", response_class=PlainTextResponse, dependencies=[Depends(refuse_if_busy)])
def set_up_copy(copy_id: str):
    """Download the packages the project lists. Do this before running commands."""
    return as_text(set_up(copy_id))


@app.post("/copies/{copy_id}/run", response_class=PlainTextResponse, dependencies=[Depends(refuse_if_busy)])
def run_in_copy(copy_id: str, command: str = "pytest"):
    """Run a command in the copy, with no internet."""
    return as_text(run_command(copy_id, command))


class Key(BaseModel):
    value: str
    websites: list[str]


@app.put("/keys/{name}")
def save_key(name: str, key: Key):
    """Save an API key, or replace it. A command you allow can use it, only with these websites."""
    sandbox_client.save_key(name, key.value, key.websites)  # in the body: web addresses end up in the server's log


@app.get("/keys")
def list_keys():
    """The saved keys' names and websites. A value is never shown again."""
    return sandbox_client.list_keys()


@app.delete("/keys/{name}")
def remove_key(name: str):
    """Remove a key from this app. To make it useless everywhere, cancel it at the website that gave it to you."""
    sandbox_client.remove_key(name)


class TypedAISettings(BaseModel):
    address: str
    key: str = ""  # empty keeps the saved key, but only with the same address
    no_key: bool = False
    model: str
    message_tokens: int


@app.get("/ai-settings")
def show_ai_settings():
    """The AI the Coder uses. The key is never shown again."""
    paused = sum(status == "waiting" for _, _, status in list_coder_tasks())
    return {**view(read_ai_settings()), "paused_tasks": paused}


@app.put("/ai-settings")
def save_ai_settings(typed: TypedAISettings):
    """Use this AI from the next task on. Paused tasks carry on with it too."""
    with locked_ai_settings() as row:
        save(row, choose(row, **typed.model_dump()))
    return show_ai_settings()


@app.post("/ai-settings/test")
def test_ai_settings(typed: TypedAISettings):
    """Try an AI without saving it. Uses one or two small requests."""
    settings = choose(read_ai_settings(), **typed.model_dump())
    result = try_ai(settings)  # can take a minute, so the settings are not locked meanwhile
    with locked_ai_settings() as row:
        record_test(row, settings, result)
    return result


def refuse_if_no_ai():
    if saved(read_ai_settings()) is None:
        raise HTTPException(status_code=409, detail="Set up your AI first, under Settings.")


ACTION_NAMES = {"carry_on": "continue", "approve_task": "approve", "allow_internet": "allow",
                "refuse_internet": "refuse"}  # the names the user sees
ORDER = ["needs you", "ready to review", "failed", "working", "approved", "discarded"]


# What the user writes is sent in the body: web addresses end up in the server's log.
class NewTask(BaseModel):
    prompt: str = Field(min_length=1, max_length=coder_actions.LONGEST)


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=coder_actions.LONGEST)


class PackagesAnswer(BaseModel):
    allow: bool
    reason: str = ""
    digest: str = ""


class InternetAnswer(BaseModel):
    allow: bool
    reason: str = ""
    again: bool = False
    ask_id: str = ""
    key_name: str = ""


class Approval(BaseModel):
    save_point: str | None


@app.post("/coder-tasks", dependencies=[Depends(refuse_if_not_trusted), Depends(refuse_if_no_ai)])
def start_coder_task(task: NewTask):
    """Give the Coder a task. It works in a new copy of the project."""
    copy_id = make_copy(PROJECT, COPIES, SOURCE)
    return {"id": add_coder_task(task.prompt, copy_id), "copy_id": copy_id}


@app.get("/coder-tasks")
def list_tasks():
    """Every Coder task, those that need you first."""
    tasks = [{"id": id, "prompt": prompt, "state": coder_actions.state(status)}
             for id, prompt, status in list_coder_tasks()]
    return sorted(tasks, key=lambda task: (ORDER.index(task["state"]) if task["state"] in ORDER else len(ORDER),
                                           -task["id"]))



@app.get("/coder-tasks/{task_id}/changes", response_class=PlainTextResponse)
def task_changes(task_id: int, response: Response):
    """What the Coder changed, as of its last save point. The X-Save-Point header names it, for approving."""
    coder_task = get_coder_task(task_id)
    if coder_task is None:
        raise HTTPException(status_code=404, detail="Coder task not found")
    start = coder_task["base"] or base(COPIES, coder_task["copy_id"])
    save_point = last_save_point(task_id)
    response.headers["X-Save-Point"] = save_point or ""
    return changes_between(COPIES, coder_task["copy_id"], start, save_point or start)


@app.post("/coder-tasks/{task_id}/write")
def write_to_coder(task_id: int, message: Message):
    """Answer its question, give new directions, or ask for changes."""
    coder_actions.write(task_id, message.text)


@app.post("/coder-tasks/{task_id}/stop")
def stop_coder(task_id: int):
    """It finishes the tool it is running, then waits for you."""
    coder_actions.stop(task_id)


@app.post("/coder-tasks/{task_id}/continue")
def continue_coder(task_id: int):
    """Carry on a paused or failed task, with a new budget."""
    coder_actions.carry_on(task_id)


@app.post("/coder-tasks/{task_id}/packages")
def answer_packages(task_id: int, answer: PackagesAnswer):
    """Allow or refuse the packages the Coder asked for. To allow them, give the `digest` shown in `ask`."""
    coder_actions.answer_packages(task_id, answer.allow, answer.reason, answer.digest)


@app.post("/coder-tasks/{task_id}/internet")
def answer_internet(task_id: int, answer: InternetAnswer):
    """Allow or refuse the internet for the one command the Coder asked for. To allow it, give the `id` shown in `ask`.
    A command that was cut off also needs `again`. One that uses a key needs that key's name as
    `key_name`, never the key itself."""
    coder_actions.answer_internet(task_id, answer.allow, answer.reason, answer.again, answer.ask_id, answer.key_name)


@app.post("/coder-tasks/{task_id}/approve")
def approve_task(task_id: int, approval: Approval):
    """Bring the Coder's saved work back to your project. Give the task's `save_point`, which names the work you saw."""
    return coder_actions.approve_task(task_id, approval.save_point)


@app.post("/coder-tasks/{task_id}/discard")
def discard_task(task_id: int):
    """Delete the copy and its packages. The conversation stays."""
    coder_actions.discard(task_id)


def task_view(task_id: int, task: dict, save_point: str | None, answer: str | None) -> dict:
    """A task as the user sees it. `answer` is the last thing the Coder said without using a tool."""
    status = task["status"]
    return {
        "id": task_id,
        "prompt": task["prompt"],
        "copy_id": task["copy_id"],
        "status": status,
        "state": coder_actions.state(status),
        "ask": task["ask"],
        "can": [ACTION_NAMES.get(name, name) for name in coder_actions.allowed(status, task["ask"])],
        "stopping": task["stop"],
        "outcome": task["outcome"],
        "reason": task["reason"],
        "summary": answer if status in ("done", "failed") else None,
        "tests": {"before": task["before"], "after": task["after"],
                  "now_passing": now_passing(task["before"], task["after"])},
        "save_point": save_point,
    }


@app.get("/coder-tasks/{task_id}")
def check_coder_task(task_id: int):
    """What the Coder did, how it ended, and the real test results."""
    coder_task = get_coder_task(task_id)
    if coder_task is None:
        raise HTTPException(status_code=404, detail="Coder task not found")
    steps = build_steps_from_task(task_id)
    answers = [step["content"] for step in steps if step["role"] == "assistant" and step.get("content")
               and not step.get("tool_calls")]
    return {**task_view(task_id, coder_task, last_save_point(task_id), answers[-1] if answers else None),
            "steps": steps}


def check_task_exists(task: int | None = None):
    if task is not None and read_task(task, 0) is None:  # before the stream starts, while a 404 is still possible
        raise UnknownTask("There is no Coder task with that ID.")


@app.get("/events", response_class=EventSourceResponse, dependencies=[Depends(check_task_exists)])
async def events(task: int | None = None, after: int = 0, last_event_id: str = Header("")):
    """What the web page listens to: the task list, and the open task's steps after number `after` and its state."""
    def read_open(last: int):
        found = read_task(task, last)
        steps = [{"number": number, "kind": kind, "content": content} for number, kind, content in found["steps"]]
        return steps, task_view(task, found["task"], found["save_point"], found["answer"])

    after = int(last_event_id) if last_event_id.isdecimal() else after
    async for message in updates(list_tasks, read_open if task is not None else None, after):
        yield message


@app.post("/tasks", dependencies=[Depends(refuse_if_no_ai)])
def submit_task(prompt: str):
    return {"id": add_task(prompt, "pending")}


@app.get("/tasks/{task_id}")
def check_task(task_id: int):
    task = get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")

    (id, prompt, status, _) = task
    return {
        "id": id,
        "prompt": prompt,
        "status": status,
        "steps": build_steps_from_task(task_id),
    }


if PAGE.is_dir():  # last, because it answers every address that nothing above does
    app.mount("/", StaticFiles(directory=PAGE, html=True))
