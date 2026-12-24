"""The only program with the Docker socket. It accepts four narrow requests and chooses everything else itself."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .python_project import SandboxError
from .sandbox import Result, remove_leftovers, remove_packages, run_command, run_python, set_up, stop


@asynccontextmanager
async def lifespan(app: FastAPI):
    remove_leftovers()
    yield


app = FastAPI(lifespan=lifespan)


class CopyRequest(BaseModel):
    copy_id: str


class SetupRequest(BaseModel):
    copy_id: str
    relock: bool = False


class RunRequest(BaseModel):
    copy_id: str
    command: str
    internet: bool = False


class PythonRequest(BaseModel):
    code: str


@app.exception_handler(SandboxError)
def sandbox_error(request: Request, error: SandboxError):
    return JSONResponse({"detail": str(error)}, status_code=400)


@app.post("/setup")
def setup(request: SetupRequest) -> Result:
    return set_up(request.copy_id, request.relock)


@app.post("/run")
def run(request: RunRequest) -> Result:
    return run_command(request.copy_id, request.command, request.internet)


@app.post("/stop")
def stop_command(request: CopyRequest):
    stop(request.copy_id)


@app.post("/remove-packages")
def remove(request: CopyRequest):
    remove_packages(request.copy_id)


@app.post("/python")

def python(request: PythonRequest):
    return {"output": run_python(request.code)}
