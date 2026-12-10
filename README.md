# Cloud-Native AI Harness

## Run it

```
docker compose up --build
```

Before the first run, create a `.env` file in this folder with your Groq API key:

```
GROQ_API_KEY=your-key-here
```

Then open http://localhost:8000/docs to submit a task and check its status.

## Security trade-off: the Docker socket

Workers run inside containers, but `run_python` needs to start a new sandbox container
for every piece of code. To allow that, `compose.yaml` shares the Docker socket
(`/var/run/docker.sock`) with the workers.

The socket gives full control of Docker, and through Docker, of the host machine.
If someone took control of a worker, they could do anything Docker can do.

What limits the risk:
- The model's code never runs in the worker. It runs in a separate sandbox container
  that does not get the socket.
- Sandboxes have no network, 256 MB of memory, 1 CPU, and are stopped after 10 seconds.

What it does not cover: a bug or compromise in the worker itself. A safer design would
move sandbox creation into a small separate service that is the only thing with the socket.
