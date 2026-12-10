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

## Results

Measured on a laptop with Docker Desktop, using Groq's free tier (`openai/gpt-oss-20b`,
8000 tokens per minute and 1000 requests per day, shared by all workers).
Raw results are in `bench/results/`. To rerun, with the stack up:
`uv run python bench/bench.py benchmark` (or `crash`, or `speed`).

### Benchmark: 20 tasks with checkable answers (3 workers)

| Run | Success | Avg steps | Avg tokens per task |
|---|---|---|---|
| First run | 17 / 20 (85%) | 3.6 | 1042 |
| After fixing the two harness bugs it found | **19 / 20 (95%)** | **3.6** | **1126** |

The first run found two harness bugs: retries gave up after 5 tries while 3 workers shared one
rate limit, and a malformed tool call from the model crashed the whole task. Both are fixed
(10 tries, and malformed tool calls are retried). The remaining failure is the model ending
without an answer.

### Crash test: worker killed at a random step, 10 times each

| | Saving on | Saving off |
|---|---|---|
| Tokens of finished work redone per crash (avg) | **0** | **1939** |
| Recovery time (kill until another worker takes over) | **28.8 s** | 29.0 s |
| Correct answer after recovery | 10 / 10 | 10 / 10 |
| Tools run twice | 0 | 0 |

Recovery time is set by the reaper: a task is taken back once its heartbeat is 30 seconds old.
Not counted: a model call in progress at the moment of the kill is lost either way.

### Speed test: 50 tasks

Each task asks the model to run a 6-second script in the sandbox, standing in for real tool work.

| Workers | Total time |
|---|---|
| 1 | 326 s |
| 2 | **232 s** (1.4x faster) |
| 4 | 230 s |

Going from 2 to 4 workers changes nothing because the workers hit Groq's free-tier rate limit:
during the 4-worker run they waited on it about 40 times. With a higher rate limit, more workers
would keep helping.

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
