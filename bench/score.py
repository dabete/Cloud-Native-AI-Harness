"""Score the Coder: give it small jobs and check its work with tests it never sees.

Usage (from the project folder, with Docker running):
    uv run python bench/score.py                      # all jobs
    uv run python bench/score.py fix-bug ask-first    # only these

It uses the AI in .env, and its quota: about 60 to 95 requests for all jobs. It starts its own stack with an empty
database, works in a throwaway folder and removes both, so your project and tasks are never touched. The Coder's
conversation and changes are kept in logs/score/.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from evals.jobs import JOBS, add_checks, build

ROOT = Path(__file__).resolve().parents[1]
NAME = "harness-score"
COMPOSE_FILES = [ROOT / "compose.yaml", ROOT / "bench" / "score.compose.yaml"]
API = "http://127.0.0.1:8020"
AI_LIMIT = "AI limit reached"  # coder.py's words
LOOK_AGAIN = 2  # seconds
LONGEST_JOB = 35 * 60  # seconds; the Coder's own limit is 30 minutes, so past this something else is stuck


class AppError(Exception):
    """The app, the AI or the sandbox did not work, which says nothing about the Coder."""


@dataclass
class Result:
    result: str  # "pass", "fail" or "not run"
    reason: str = ""
    requests: int = 0
    tokens: int = 0
    task_id: int | None = None


# ---------- one job ----------


def _empty(folder):
    def force(function, path, error):
        os.chmod(path, stat.S_IWRITE)  # git's files are read-only
        function(path)

    for path in folder.iterdir():  # not the folder itself: the stack has it open
        if path.is_dir():
            shutil.rmtree(path, onexc=force)
        else:
            path.unlink()


def _commit(folder):
    for args in (["init", "-q"], ["config", "core.autocrlf", "false"], ["add", "."], ["commit", "-qm", "start"]):
        subprocess.run(["git", "-C", folder, "-c", "user.name=score", "-c", "user.email=score@example.invalid",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


def _wait_for_coder(task_id, answer, api):
    """The finished task, or why there is none."""
    deadline = time.monotonic() + LONGEST_JOB
    asked = False
    while time.monotonic() < deadline:
        task = api("GET", f"coder-tasks/{task_id}")
        ask = task["ask"] or {}
        if task["state"] == "ready to review":
            return (task, "") if asked or not answer else (None, "it did not ask")
        if task["state"] == "failed":
            raise AppError(f"the task failed: {task['reason']}")  # the AI refused or did not answer, for example
        if task["state"] == "needs you":
            if ask["kind"] == "paused":
                return None, ask["reason"]
            if ask["kind"] != "question" or asked or not answer:
                return None, f"it asked: {ask.get('question') or ask['kind']}"
            api("POST", f"coder-tasks/{task_id}/write", {"text": answer})
            asked = True
        time.sleep(LOOK_AGAIN)
    api("POST", f"coder-tasks/{task_id}/stop")
    raise AppError(f"not finished after {LONGEST_JOB // 60} minutes")


def _check(name, api, folder):
    """Run the hidden checks on the approved work, in the sandbox. Returns what failed, or "" if nothing did."""
    add_checks(folder, name)
    copy_id = api("POST", "copies")["id"]
    setup = api("POST", f"copies/{copy_id}/setup")
    if not setup.startswith("Passed"):
        raise AppError(f"the packages were not installed: {setup[-300:]}")
    output = api("POST", f"copies/{copy_id}/run?" + urllib.parse.urlencode({"command": "pytest -q checks"}))
    if output.startswith("Passed"):
        return ""
    failed = [line.split(" - ")[0].split("::")[-1] for line in output.splitlines()
              if line.startswith(("FAILED ", "ERROR "))]
    return ", ".join(failed) or output[-300:]


def run_job(name, api, folder, usage):
    """`api(method, path, body=None)` calls the app. `usage(task_id)` gives the requests and tokens used."""
    _empty(folder)
    build(folder, name)
    _commit(folder)
    task_id = api("POST", "coder-tasks", {"prompt": JOBS[name].prompt})["id"]
    try:
        task, problem = _wait_for_coder(task_id, JOBS[name].answer, api)
        if task and not api("GET", f"coder-tasks/{task_id}/changes").strip():
            problem = "it changed nothing"
        elif task:
            api("POST", f"coder-tasks/{task_id}/approve", {"save_point": task["save_point"]})
            problem = _check(name, api, folder)
        result = "not run" if problem == AI_LIMIT else "fail" if problem else "pass"
    except AppError as error:
        result, problem = "not run", str(error)
    return Result(result, problem, *usage(task_id), task_id)


def run_jobs(names, api, folder, usage, report):
    results = {}
    limit_reached = False
    for name in names:
        if limit_reached:
            result = Result("not run", AI_LIMIT)
        else:
            try:
                result = run_job(name, api, folder, usage)
            except (AppError, OSError, subprocess.CalledProcessError) as error:  # such as a file Windows has locked
                result = Result("not run", str(error))
            limit_reached = result.reason == AI_LIMIT
        results[name] = result
        report(name, result)
    return results


# ---------- its own stack ----------


def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(f"{API}/{path}", data, {"Content-Type": "application/json"}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=900) as r:
            text = r.read().decode()
            return json.loads(text) if "json" in r.headers["Content-Type"] else text
    except urllib.error.HTTPError as error:
        raise AppError(f"{method} {path.partition('?')[0]}: {error.read().decode()}") from None
    except OSError as error:
        raise AppError(f"{method} {path.partition('?')[0]}: {error}") from None


def compose(folder, *args):
    files = [part for file in COMPOSE_FILES for part in ("-f", str(file))]
    done = subprocess.run(["docker", "compose", "-p", NAME, *files, *args], cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env={**os.environ, "PROJECT_DIR": folder.as_posix()})
    if done.returncode:
        raise AppError(f"docker compose {args[0]} failed:\n{done.stderr[-2000:]}")
    return done.stdout


def usage_of(folder, task_id):
    row = compose(folder, "exec", "-T", "db", "psql", "-U", "postgres", "-d", "harness", "-At", "-c",
                  "SELECT count(*) FILTER (WHERE kind = 'model_reply'), coalesce(sum(tokens), 0) "
                  f"FROM steps WHERE task_id = {int(task_id)}")
    requests, tokens = row.strip().split("|")
    return int(requests), int(tokens)


def remove_stack(folder):
    sandboxes = subprocess.run(["docker", "ps", "-aq", "--filter", "label=harness.score"], capture_output=True,
                               text=True).stdout.split()
    if sandboxes:
        subprocess.run(["docker", "rm", "-f", *sandboxes], capture_output=True)
    compose(folder, "down", "-v", "--rmi", "local", "--remove-orphans", "-t", "2")


def start_stack(folder):
    compose(folder, "up", "-d", "--build", "--wait")
    call("POST", "project/trust", {"folder": folder.as_posix()})
    for _ in range(30):  # the worker brings in .env a moment after it starts
        ai = call("GET", "ai-settings")
        if ai["set_up"] or ai["problem"]:
            break
        time.sleep(1)
    if not ai["set_up"]:
        raise AppError(ai["problem"] or "There is no AI in .env. Add the lines shown in .env.example.")
    print(f"AI: {ai['model']} at {ai['address']}")


def report(kept, name, result):
    """Save the details first: after a crash in printing, the stack that holds them is gone."""
    reason = " ".join(result.reason.split())
    if result.task_id:
        try:
            task = call("GET", f"coder-tasks/{result.task_id}")
            (kept / f"{name}.json").write_text(json.dumps(task, indent=1, ensure_ascii=False), "utf-8")
            (kept / f"{name}.diff").write_text(call("GET", f"coder-tasks/{result.task_id}/changes"), "utf-8")
        except AppError as error:
            reason += f" (details not saved: {error})"
    sys.stdout.reconfigure(errors="replace")  # the Coder's words may hold signs this screen or pipe cannot show
    print(f"{result.result.upper():<8} {name:<12} requests={result.requests:<3} tokens={result.tokens:<7} {reason}",
          flush=True)


def main(names):
    unknown = set(names) - set(JOBS)
    if unknown:
        sys.exit(f"There is no job called {', '.join(sorted(unknown))}. The jobs: {', '.join(JOBS)}")
    if subprocess.run(["docker", "compose", "-p", NAME, "ps", "-aq"], capture_output=True, text=True,
                      check=True).stdout.strip():
        sys.exit("Another score is running, or one was cut off. If it was cut off, remove it with: "
                 f"docker compose -p {NAME} down -v")
    kept = ROOT / "logs" / "score" / time.strftime("%Y%m%d-%H%M%S")
    kept.mkdir(parents=True)

    with tempfile.TemporaryDirectory(prefix="harness-score-", ignore_cleanup_errors=True) as folder:
        folder = Path(folder).resolve()
        try:
            start_stack(folder)
            results = run_jobs(names or list(JOBS), call, folder, lambda task_id: usage_of(folder, task_id),
                               lambda name, result: report(kept, name, result))
        except AppError as error:
            sys.exit(str(error))
        finally:
            remove_stack(folder)
    values = results.values()
    print(f"{sum(r.result == 'pass' for r in values)} of {len(values)} passed, "
          f"{sum(r.requests for r in values)} requests, {sum(r.tokens for r in values)} tokens. Details: {kept}")


if __name__ == "__main__":
    main(sys.argv[1:])
