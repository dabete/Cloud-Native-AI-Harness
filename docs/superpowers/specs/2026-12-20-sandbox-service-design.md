# Sandbox service: design

**Status: approved by the user on 2026-12-20.** The clean package list under "Setup" was added afterwards, to make the approved ready-built rule hold.

Piece 4 of `docs/superpowers/plans/roadmap.md`, branch `feat/sandbox-service`. It builds the sandbox parts of "Where it runs" and "Sandbox internet" from `2026-12-17-agent-library-design.md`.

## Why

In piece 5 the Coder starts running its own commands. Before that, make sure a bad command cannot reach the user's computer, real files, database or the internet. It fails if a command can do any of those, or if a project's tests pass or fail differently because of the sandbox without saying so.

## What the user can do

On the `/docs` page:

1. **Set up a copy.** Downloads the packages the project lists.
2. **Run a command in a copy**, such as `pytest`. Shows the output, the exit code and whether it passed.

## Decided by the user

- A new sandbox for every command, deleted afterwards. Files and installed packages are kept outside it.
- The internet is always off while commands run. Allowing it for one command, after asking the user, comes in piece 6.
- From the main design: a small separate service is the only part holding the Docker socket, and it accepts only narrow requests.

## Approaches

| Way | Trade-off | Outcome |
|---|---|---|
| New sandbox for every command | Nothing to rebuild after a crash, no leftovers; a short startup each time, and background programs stop with the command | **Chosen by the user** |
| One sandbox per task, kept running | Faster commands and servers can stay up; a crash loses what was running, and forgotten ones need cleaning up | Rejected |

## How it works (builder's calls)

**The service.** A new Compose service, `sandbox`, with three requests: set up this copy, run this command in this copy, run this Python snippet. Callers send only a copy ID and the command or snippet. The service chooses the image, folders, limits and network. It has no published port, and only the API and workers share a network with it; it cannot reach the database. Workers lose the Docker socket, and `run_python` asks the service instead, with today's limits and messages.

**Setup.**
- Uses `pyproject.toml`, with `uv.lock` if there is one, when it has a `[project]` section. Otherwise uses `requirements.txt`, plus any other `requirements*.txt` beside it. Any other project is refused with a clear message.
- For `pyproject.toml`, also installs the `dev` group and extras named `dev`, `test` or `tests`.
- Never sees the code, or the project's own files as they are. The service writes a clean list holding only names, versions and the Python version, because settings in the original files can switch off the next rule. Anything else in `requirements.txt` is refused, naming the line. `uv.lock` is passed on as it is, which is safe. Files that are shortcuts (symlinks) are refused.
- Installs only ready-built packages (wheels), so no package's own code runs while the internet is on. See "Learned" for why this matters.
- Downloads the Python version the project asks for, including in `.python-version`, if the image has a different one.
- Keeps the packages in a new `envs` Docker volume, one folder per copy, marked ready only at the end. A setup that fails or crashes is simply run again. Running a command before setup gives a clear message.
- Stops after 10 minutes.

**Running a command.**
- The sandbox sees only its own copy and its own packages. The copy's files can change; its `.git` and the packages are read-only.
- No internet, 2 GB of memory, 2 processors, 256 processes, no extra Linux privileges, 5 minutes.
- Both the project folder and its `src` folder are importable, because the project itself is not installed. `uv run pytest` works as well as `pytest`.
- Python does not leave `__pycache__` folders, which could appear as changes to approve.
- Very long output keeps its start and end, with a note saying how much was cut.
- A timeout or running out of memory says so plainly.
- If a failed command's output looks like a connection problem, the result adds: "This sandbox has no internet, so this may not be a bug in the code." It catches the common messages, not every one.

**Crashes.** Each copy has at most one sandbox. Starting a command stops any older one for that copy, so a worker that picks up a crashed task cannot have the old command still changing files. When the service starts, it removes sandboxes left from before.

## Not in this piece

The Coder using any of this, allowing internet, asking for a new package, deleting old package folders, sharing downloads between copies, and languages other than Python.

**Known limits**
- A `pyproject.toml` that takes packages from special places or limits their versions (`[tool.uv]` sources, indexes, constraints or overrides) needs a `uv.lock`.
- Packages published only as source code, private packages, and packages from git or a local folder cannot be installed.
- Dependencies worked out by a project's own build code (`dynamic` dependencies) are not supported.
- Tests that need a database, a system program, a website, or the project itself installed (such as its own command-line program) will fail.
- `pytest` is available only if the project lists it.
- Docker does not limit how much disk space a command fills.

## Testing

- Automatic, offline, with a fake Docker: the limits, mounts and network each request uses; every refusal and message; replacing an older sandbox; choosing the package list; `run_python` through the service.
- By hand, in Docker, on a practice project: set up, passing and failing tests, a timeout, a connection failure, and trying to write to `.git`. Check that workers have no Docker socket and that an existing `run_python` task still works (about 2 Groq requests).

## Learned from an experiment on 2026-12-20

- Setup with wheels only, seeing only `pyproject.toml`, took 3 seconds. Tests for a project with a `src` folder then passed with the internet off.
- With the limits above, a command could edit files but could not write to, delete or move `.git`, or change the packages.
- **A container with internet on can reach ports published on the computer's `127.0.0.1`**, through Docker Desktop, and can claim to be `localhost`. Package code running during setup could therefore have approved changes or opened the database. Wheels only prevents this.
- **The project's own files could switch wheels only off**, with `--no-binary` or `-e` in `requirements.txt`, or `[tool.uv]` settings in `pyproject.toml`. Two of those ran test code. With a clean list, everything tried was refused, including through `uv.lock`.
- A ready-built package can still run code when Python next starts. So setup installs everything in one step into an empty folder, and never starts that Python afterwards.
- Docker's clock and Windows' clock can disagree: a command stopped after 303 seconds in Docker took 289 by Windows' clock.
- While Docker removes a container, it answers other requests about it with a 409 error. Replacing a running command must expect that.
- **For piece 6:** a command allowed to use the internet would have that same access. Close it before building the permission.
