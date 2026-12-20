import json
from pathlib import Path

from .tools import *
from .sandbox_client import run_python as rp

WORKSPACE = Path("workspace").resolve()


def add(a, b):
    return a + b


def safe_path(name: str) -> Path:
    target = (WORKSPACE / name).resolve()
    if not target.is_relative_to(WORKSPACE):
        raise ValueError(f"{name} is outside the workspace")
    return target


# can only work inside a workspace/ folder
def list_files():
    return [f.name for f in WORKSPACE.iterdir()]


def read_file(name):
    return safe_path(name).read_text()


def write_file(name, content):
    target = safe_path(name)
    target.parent.mkdir(parents=True, exist_ok=True)  # makes missing folders
    target.write_text(content)
    return f"Wrote {name}"


def edit_file(name, old_text, new_text):
    # need this because write-file rewrites the entire file, wastes tokens
    pass


def run_python(code):
    return rp(code)


available_functions = {
    "add": add,
    "list_files": list_files,
    "read_file": read_file,
    "write_file": write_file,
    "run_python": run_python,
    # add more tools here as you build them
}


def execute_tool_call(tool_call):
    """Parse and execute a single tool call"""
    function_name = tool_call["function"]["name"]
    if function_name not in available_functions:
        return f"Error: no tool called {function_name}"  # in case it hallucinates a function
    function_to_call = available_functions[function_name]
    # call the function with unpacked arguments
    try:
        function_args = json.loads(tool_call["function"]["arguments"])
        return function_to_call(**function_args)
    except Exception as e:
        print(f"Tool error in {function_name}: {e}")
        return f"Error: {e}"
