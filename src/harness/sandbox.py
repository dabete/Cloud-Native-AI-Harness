import docker
import requests


def run_python(code):
    client = docker.from_env()
    container = client.containers.run(
        "python:3.12-slim",
        ["python", "-u", "-c", code],
        detach=True,
        network_mode="none",
        mem_limit="256m",
        memswap_limit="256m",
        nano_cpus=1_000_000_000,
    )
    try:
        status = container.wait(timeout=10)["StatusCode"]
        output = container.logs(stdout=True, stderr=True).decode()
        # "Error:" prefix is what the logger in conversation.py detects
        return output if status == 0 else f"Error: exit {status}\n{output}"
    except requests.exceptions.ConnectionError:  # what wait() raises on timeout
        return (
            "Error: code timed out after 10 seconds and was stopped. "
            "Check for infinite loops or make the code do less work."
        )
    finally:
        container.remove(force=True)
