# Cloud-Native AI Harness

An AI agent runtime where tasks survive crashes. You submit a task over HTTP, a pool of
workers runs it with an LLM and real tools, and every step is saved to PostgreSQL. If a
worker dies halfway through, another worker picks the task up and carries on from the
last saved step, without running any tool twice or paying for finished work again.

Built from scratch in Python, without agent frameworks, to understand every layer.

**Highlights** (measured, details in [Results](#results)):
- **0 tokens of finished work redone per crash**, down from 1,939 without step saving, across 10 random worker kills
- **~29 s recovery** after a worker dies
- **95% success** on a 20-task benchmark, averaging 3.6 steps per task
- Model-written code runs in **throwaway containers with no network**, 256 MB memory, 1 CPU and a 10 s limit

## How it works

```mermaid
flowchart LR
    You -->|POST /tasks| API[FastAPI service]
    API -->|saves task as pending| DB[(PostgreSQL<br/>queue + every step)]
    DB <-->|claim task, save each step| W[Workers x3]
    W <-->|next step?| LLM[any OpenAI-compatible AI]
    W -->|run code| S[Sandbox containers<br/>no network, 10 s limit]
    W -->|install packages, or one command you allowed| O[Sandbox with internet]
    O -->|only way out| D[Door<br/>refuses private addresses]
    D --> I((Public<br/>websites))
    W -->|one command you allowed to use a key| K[Sandbox with a key]
    K -->|only way out| KD[Key door<br/>opens only that key's websites]
    KD --> I
```

- **Agent loop:** the model either answers or asks for a tool. The worker runs the tool,
  sends back the result, and repeats until the task is done or a budget (tokens, time,
  calls) runs out.
- **Queue:** workers claim tasks with `FOR UPDATE SKIP LOCKED`, so two workers never
  get the same task.
- **Durable execution:** every model reply and tool result is saved the moment it happens.
  Before running a tool, the worker checks whether that tool call's result is already saved.
- **Crash recovery:** a running worker updates a heartbeat every 5 seconds. A reaper puts
  any task whose heartbeat is older than 30 seconds back in the queue, and the next worker
  resumes it from its saved steps.
- **Sandbox:** code from the model runs in a fresh Docker container that is deleted afterwards.

**Stack:** Python 3.13, PostgreSQL, Docker and Docker Compose, FastAPI, any OpenAI-compatible AI
(Groq's `openai/gpt-oss-20b` by default), pytest.

## Run it

```
docker compose up --build
```

Before the first run, copy `.env.example` to `.env` and set the project the app may work on:

```
PROJECT_DIR=C:/path/to/your/project
```

The project must use git and have at least one commit. It is the only folder of yours the app can
open. Check the spelling: Docker Desktop on Windows creates a missing folder instead of complaining.
To switch projects, change the line and run `docker compose up` again.

Then open http://localhost:8000 and choose your AI under Settings.

### Your AI

Any AI that accepts the OpenAI-compatible format and can use tools works. Settings takes its address, key, model and
message size. **Test** says whether it answers and can use tools, with one or two small requests, and does not save.

| | Groq (free tier: 100 requests a day in December 2026) | Ollama on your own computer |
|---|---|---|
| Address | `https://api.groq.com/openai/v1` | `http://host.docker.internal:11434/v1` |
| Key | yours | none: tick "This AI needs no key" |
| Model | `openai/gpt-oss-20b`, or the larger `openai/gpt-oss-120b` | one that supports tools |

- With Docker Desktop, `host.docker.internal` is how a container reaches your own computer. `localhost` would be the app.
- The message size is the most the Coder sends at once. 6,000 tokens suits Groq's limit of 8,000 a minute. Raise it for
  another AI, so the Coder can see more of its work.
- A change counts from the next task on, and paused tasks carry on with the new AI. A task being worked on keeps its AI
  until it pauses.
- The key is never shown again, and a new address needs its key typed again. It is stored unencrypted in the app's
  database, so programs on your computer that can open that database can read it.

You can also set the AI in `.env`, with `GROQ_API_KEY`, or with `AI_BASE_URL`, `AI_API_KEY`, `AI_MODEL` and
`AI_MESSAGE_TOKENS`. The latest change wins: after you edit these, the next `docker compose up` replaces all of what
the page saved, and the page shows it.

### The page

Start a task, watch the Coder work, answer its questions, and approve what it did. The first time you use a project,
it asks whether you trust it: the Coder runs its code in a sandbox, and its text goes to your AI.

- **Left:** your tasks, those that need you first. **Middle:** the conversation, with one line for each thing the Coder
  did; click a line to see its input and result. **Right:** its question, a permission it wants or the finished work,
  and in a second tab the exact changes.
- New steps appear within a second. If the connection drops, the page says so, connects again by itself and shows
  what it missed.
- "Turn on notifications" tells you when a task needs you, is ready or has failed. It works while the page is open,
  also in the background.
- Your files change only when you approve, and only by the changes the page showed you. If the work changed since, or
  you edited the same lines, nothing is applied.
- Browsers allow about 6 connections to one address, so keep at most 5 tabs of the page open.

The page is React and TypeScript in `web/`, built when Docker builds the image. Everything it does is also at
http://localhost:8000/docs, described below.

### The Coder

`POST /coder-tasks` gives a coding task to the Coder. It works in its own copy of your project, with tools
to list, search, read, edit, write and delete files and to run commands in the sandbox. The app runs the
project's tests before it starts and again when it says it is done. Anything it broke goes back to it, up to
2 times. `GET /coder-tasks/{id}` shows its summary and the real test results. Its `now_passing` list names
tests that failed before it started and no longer fail, because the Coder tends to make unrelated failing
tests pass with code that only satisfies them. Nothing reaches your project until you approve.

Every change is a save point (a git commit in the copy), stored with the step that made it. If a worker
dies, another one puts the files back to the last save point and carries on.

Each task shows one state, and `GET /coder-tasks` lists those that need you first:

| State | What you can do (`POST /coder-tasks/{id}/...`) |
|---|---|
| Working | `stop`: it finishes the tool it is running, then waits |
| Needs you | It asked a question, wants packages, wants the internet for one command, or paused. `write` (your answer or new directions), `packages`, `internet`, `continue`, `approve` (paused only), `discard` |
| Ready to review | `approve`, `write` (to ask for changes), `discard`. See the changes at `GET /coder-tasks/{id}/changes` |
| Failed | `write`, `continue`, `discard` |
| Approved, Discarded | Nothing; the conversation stays |

- Actions read their details from a JSON body, because web addresses are written to the server's log. `approve` needs
  the `save_point` that `GET /coder-tasks/{id}` shows, and allowing `packages` needs the `digest` in `ask`. If the work
  or the list has changed since you looked, the action is refused.
- A task pauses after 25 AI requests, 30 minutes or 100,000 tokens (more with a message size above 6,000,
  in proportion). Writing to it, or `continue`, gives it a
  new budget; answering its question does not. Waiting for you uses no tokens and survives restarts.
- A message can be up to 4,000 characters. Everything you write to one task is always sent to the AI, so a
  task holds about 2/5 of the message size of your writing (about 7,000 characters on Groq's free tier).
  A short answer to a question, up to 300 characters, is always accepted.
- New packages need your permission. You see what the list really adds, not the Coder's description. If the
  project has a `uv.lock`, run `uv lock` after approving.
- Commands have no internet. The Coder can ask for it for one command: you see the exact command, its reason,
  the files the Coder changed, and any files git ignores, which no diff shows. Allow it with the `id` of the
  request, so an old click cannot allow a later command. That command can read and send anything in the project copy, so read it first. The
  next command has no internet again. If a crash cuts the command off, you are asked again, because it may
  already have done its work: answer `internet` with `"again": true` to repeat it.
- A command can also use an API key, without the AI seeing it. Save the key on the `/docs` page (`PUT /keys/{name}`)
  or on the page, under a name such as `WEATHER_KEY`, with the websites it is for. The Coder asks for it by name, and you allow both
  at once: `internet` with `"key_name": "WEATHER_KEY"`. The command finds the key in the environment variable
  with that name, reaches only those websites, and cannot change the project's files. `GET /keys` lists names and
  websites, never values.
- If you changed the same lines yourself, approving applies nothing. Your files become the copy's starting
  point, the Coder fits its changes around yours, and the task comes back to you to approve again.
- `discard` deletes the copy and its packages.


### Copies by hand

The same page can copy your project (`POST /copies`), show what changed in the copy, and approve the
changes, which puts them in your real project uncommitted. If you and the copy changed the same lines,
nothing is applied.

It can also run a Python project's tests in a copy. First set the copy up (`POST /copies/{id}/setup`),
which downloads the packages listed in `pyproject.toml` or `requirements.txt`. Then run a command such as
`pytest` (`POST /copies/{id}/run`). Commands have no internet, 2 GB of memory and 5 minutes. The project
must list `pytest` itself, and packages published only as source code cannot be installed.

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

### Score the Coder

Five small jobs in a made-up shop, each checked by tests the Coder never sees: fix a bug, add a feature across files,
ask when something only the user knows is missing, leave an unrelated failing test alone, and write tests that notice
broken code. Rerun them after a change, or with another AI.

First score, on 2026-12-24 with `openai/gpt-oss-20b` on Groq's free tier, one run of each job: **5 of 5 passed**.

| Job | Result | Requests | Tokens |
|---|---|---|---|
| `fix-bug` | Pass | 9 | 15,682 |
| `add-coupons` | Pass | 11 | 23,888 |
| `ask-first` | Pass | 13 | 24,225 |
| `leave-alone` | Pass | 11 | 26,057 |
| `write-tests` | Pass | 5 | 7,180 |
| **Total** | **5 / 5** | **49** | **97,032** |

The checks measure whether the work is right, not whether it is tidy. Reading the changes showed two weaknesses: the
Coder added no tests for the four jobs that changed the shop's code, and in `ask-first` it left three lines that never
run.

```
uv run python bench/score.py                      # all jobs
uv run python bench/score.py fix-bug ask-first    # only these
```

- It prints pass, fail or not run for each job, with the requests and tokens used, and keeps each conversation and its
  changes in `logs/score/`.
- "Not run" means something other than the Coder stopped the job, such as a refused key or a used-up AI limit. Run
  that job again.
- It uses the AI in `.env`, not the one saved on the page, and that AI's quota: about 50 requests for all jobs in the
  first score. On a free plan with a daily limit, you can spread the jobs over two days.
- It starts its own stack on port 8020 with a throwaway project and removes both afterwards. Your project and tasks
  are not touched.
- Each job runs once, and an AI does not do the same thing every time, so small differences between two scores mean
  little.

## Security: who can control Docker

Starting a sandbox needs the Docker socket (`/var/run/docker.sock`), which gives full control of Docker
and, through it, of the host machine. Only the small `sandbox` service has it. Workers and the API ask
that service only to set up a copy, run a command in a copy, stop it, remove its packages, run a Python snippet, or
save, list and remove API keys. To run something they send only a copy ID, the command or code, and a key's name. The service chooses the image, folders, limits and
network. It has no published port and cannot reach the database.

What limits a sandbox:
- Every command gets a new container, deleted afterwards, with no network and no extra Linux privileges. The only
  exception to "no network" is a Coder command you allowed.
- A command in a copy can change that copy's files, but not its `.git` or its installed packages.
- Setup, and a command you allowed, can use the internet only through the `door` service, a small proxy. It refuses
  every address that is not public, so they cannot reach apps on your own computer or home network. Programs that
  ignore the proxy get no connection. This needs Docker 28 or newer. `docker compose logs door` lists the websites.
- A command with a key goes through its own door, `key-door`, which opens only the websites saved with that key, only
  by `https://`. One such command runs at a time. Only the sandbox service can read a saved key. It replaces the key
  in the command's output before anything else sees it, and the project is read-only for that command.
- Setup runs no code from packages or the project: it installs only ready-built packages, from a clean list the
  service writes. So the packages themselves cannot use its connection.

What it does not cover: the door limits where a command connects, not what it sends, and anything you published on
the internet from home counts as public. Two sandboxes with internet at the same moment could reach each other. Nor
does it cover a flaw in the sandbox service itself, in uv or in Docker. Disk space is not limited.

For keys: a command that disguises a key before printing it, for example backwards, gets it past the hiding, as do
pieces shorter than 8 characters. A command can misuse a key on its own websites. Some websites share servers with
others, and the door cannot see inside `https://`, so a command built for it might reach another website on the same
servers. Keys are stored unencrypted on your computer. Use test keys with low limits.
