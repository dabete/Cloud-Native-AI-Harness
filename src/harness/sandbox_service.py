"""The only program with the Docker socket. It accepts a few narrow requests and chooses everything
else itself. It also keeps the user's keys: no answer holds a value."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import keys
from .python_project import SandboxBusy, SandboxError
from .sandbox import Result, clear_websites, remove_leftovers, remove_packages, run_command, run_python, set_up, stop


@asynccontextmanager
async def lifespan(app: FastAPI):
    remove_leftovers()
    clear_websites()
    yield


app = FastAPI(lifespan=lifespan)
app.add_exception_handler(RequestValidationError, keys.explain_mistake)


class CopyRequest(BaseModel):
    copy_id: str


class SetupRequest(BaseModel):
    copy_id: str
    relock: bool = False


class RunRequest(BaseModel):
    copy_id: str
    command: str
    internet: bool = False
    key: str | None = None


class NameRequest(BaseModel):
    name: str


class KeyRequest(NameRequest):
    value: str
    websites: list[str]


class PythonRequest(BaseModel):
    code: str


@app.exception_handler(SandboxError)
def sandbox_error(request: Request, error: SandboxError):
    return JSONResponse({"detail": str(error)}, status_code=409 if isinstance(error, SandboxBusy) else 400)


@app.post("/setup")
def setup(request: SetupRequest) -> Result:
    return set_up(request.copy_id, request.relock)


@app.post("/run")
def run(request: RunRequest) -> Result:
    return run_command(request.copy_id, request.command, request.internet, request.key)


@app.post("/stop")
def stop_command(request: CopyRequest):
    stop(request.copy_id)


@app.post("/remove-packages")
def remove(request: CopyRequest):
    remove_packages(request.copy_id)


@app.post("/keys/save")
def save_key(request: KeyRequest):
    keys.save_key(request.name, request.value, request.websites)


@app.post("/keys/list")
def list_keys() -> dict[str, list[str]]:
    return keys.list_keys()


@app.post("/keys/remove")
def remove_key(request: NameRequest):
    keys.remove_key(request.name)


@app.post("/python")

def python(request: PythonRequest):
    return {"output": run_python(request.code)}
