import docker


def run_python(code):
    client = docker.from_env()
    container = client.containers.run(
        "python:3.12-slim", ["python", "-u", "-c", code], detach=True
    )
    try:
        status = container.wait()["StatusCode"]
        output = container.logs(stdout=True, stderr=True).decode()
        # "Error:" prefix is what the logger in conversation.py detects
        return output if status == 0 else f"Error: exit {status}\n{output}"
    finally:
        container.remove(force=True)
