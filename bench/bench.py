"""Stage 9 measurements against the running Docker Compose stack.

Usage (from the project folder, with `docker compose up -d` running):
    uv run python bench/bench.py benchmark   # 20 checkable tasks: success rate, steps, tokens
    uv run python bench/bench.py crash       # kill a worker mid-task 10 times, saving on and off
    uv run python bench/bench.py speed       # 50 tasks with 1, 2 and 4 workers
"""

import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import psycopg

from tasks import TASKS

API = "http://localhost:8000"
DB_URL = "dbname=harness user=postgres password=postgres host=localhost port=5434"


# ---------- talking to the stack ----------


def submit(prompt):
    url = f"{API}/tasks?" + urllib.parse.urlencode({"prompt": prompt})
    with urllib.request.urlopen(urllib.request.Request(url, method="POST")) as r:
        return json.load(r)["id"]


def db(sql, args=()):
    with psycopg.connect(DB_URL) as conn:
        return conn.execute(sql, args).fetchall()


def status(task_id):
    return db("SELECT status FROM tasks WHERE id = %s", (task_id,))[0][0]


def wait_until_finished(task_ids, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = db("SELECT id, status FROM tasks WHERE id = ANY(%s)", (list(task_ids),))
        if all(s in ("done", "failed") for _, s in rows):
            return
        time.sleep(1)
    raise TimeoutError(f"tasks not finished after {timeout}s")


def final_answer(task_id):
    rows = db(
        "SELECT content->>'content' FROM steps WHERE task_id = %s AND kind = 'model_reply' "
        "ORDER BY step_number DESC LIMIT 1",
        (task_id,),
    )
    return (rows[0][0] or "") if rows else ""


def totals(task_id):
    """(number of steps, total model tokens) saved for a task."""
    return db("SELECT count(*), coalesce(sum(tokens), 0) FROM steps WHERE task_id = %s", (task_id,))[0]


def compose(*args, env=None):
    subprocess.run(["docker", "compose", *args], check=True, capture_output=True,
                   env={**os.environ, **(env or {})})


def scale_workers(n, durable=True):
    compose("up", "-d", "--scale", f"worker={n}", env={"DURABLE": "1" if durable else "0"})
    time.sleep(5)  # let the workers connect


def read_workspace_file(name):
    r = subprocess.run(
        ["docker", "compose", "exec", "-T", "--index", "1", "worker", "cat", f"/app/workspace/{name}"],
        capture_output=True, text=True, encoding="utf-8",
    )
    return r.stdout if r.returncode == 0 else None


def worker_running(task_id):
    """Name of the worker container that printed 'Running task <id>'."""
    names = subprocess.run(["docker", "ps", "--filter", "name=harness-worker", "--format", "{{.Names}}"],
                           capture_output=True, text=True).stdout.split()
    for name in names:
        logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True).stdout
        if f"Running task {task_id}\n" in logs:
            return name
    return None


def save(name, data):
    os.makedirs("bench/results", exist_ok=True)
    with open(f"bench/results/{name}.json", "w") as f:
        json.dump(data, f, indent=2, default=str)
    print(f"saved bench/results/{name}.json")


# ---------- 1. benchmark ----------


def benchmark():
    scale_workers(3)
    compose("exec", "-T", "--index", "1", "worker", "sh", "-c", "rm -rf /app/workspace/*")
    ids = {submit(t["prompt"]): t for t in TASKS}
    print(f"submitted {len(ids)} tasks, waiting...")
    wait_until_finished(ids, timeout=1800)

    results = []
    for task_id, t in ids.items():
        steps, tokens = totals(task_id)
        answer = final_answer(task_id)
        passed = status(task_id) == "done" and t["check"](answer, read_workspace_file)
        results.append({"task": t["name"], "id": task_id, "passed": passed, "steps": steps,
                        "tokens": tokens, "status": status(task_id), "answer": answer[:200]})
        print(f"{'PASS' if passed else 'FAIL'}  {t['name']:<22} steps={steps:<3} tokens={tokens}")

    n = len(results)
    summary = {
        "success_rate": sum(r["passed"] for r in results) / n,
        "avg_steps": sum(r["steps"] for r in results) / n,
        "avg_tokens": sum(r["tokens"] for r in results) / n,
    }
    print(summary)
    save("benchmark", {"summary": summary, "tasks": results})


# ---------- 2. crash test ----------

CRASH_PROMPT = (
    "Use the add tool to add these numbers one at a time, waiting for each result before "
    "the next call: 5, 10, 15, 20, 25, 30. Start with 5 + 10, then add 15 to that result, "
    "and so on. Reply with only the final total."
)


def crash_once(durable):
    task_id = submit(CRASH_PROMPT)
    kill_after = random.randint(1, 8)  # a random step to crash at

    # wait until that many steps are saved, then kill whichever worker is running it
    deadline = time.time() + 120
    while totals(task_id)[0] < kill_after:
        if status(task_id) in ("done", "failed") or time.time() > deadline:
            return None  # finished before we could kill it: not a crash test, skip
        time.sleep(0.1)
    worker = worker_running(task_id)
    subprocess.run(["docker", "kill", worker], check=True, capture_output=True)
    kill_time = db("SELECT now()")[0][0]
    if status(task_id) == "done":
        return None  # it finished just before the kill landed: no crash to recover from, skip

    # everything the dead worker finished, so we can see what survives
    before = db("SELECT step_number, content, tokens FROM steps WHERE task_id = %s", (task_id,))

    # recovered = another worker claimed it, which sets locked_at again
    deadline = time.time() + 300
    while True:
        (locked_at,) = db("SELECT locked_at FROM tasks WHERE id = %s", (task_id,))[0]
        if locked_at > kill_time:
            break
        if time.time() > deadline:
            raise TimeoutError(f"task {task_id} was never picked up again after the kill")
        time.sleep(0.2)
    recovery_seconds = (locked_at - kill_time).total_seconds()

    wait_until_finished([task_id], timeout=600)
    after = db("SELECT step_number, content, tokens FROM steps WHERE task_id = %s", (task_id,))
    kept = {(n, json.dumps(c, sort_keys=True)) for n, c, _ in after}
    # wasted = tokens the dead worker spent on finished steps that were thrown away and redone
    # (the model call in progress at the moment of the kill is lost either way and not counted)
    wasted = sum(t or 0 for n, c, t in before if (n, json.dumps(c, sort_keys=True)) not in kept)
    tool_ids = [c["tool_call_id"] for _, c, _ in after if c.get("tool_call_id")]

    result = {
        "task_id": task_id, "durable": durable, "killed_after_steps": len(before),
        "recovery_seconds": recovery_seconds, "wasted_tokens": wasted,
        "correct": status(task_id) == "done" and re.search(r"(?<!\d)105(?!\d)", final_answer(task_id)) is not None,
        "duplicate_tool_calls": len(tool_ids) - len(set(tool_ids)),
    }
    print(result)
    return result


def crash():
    results = []
    for durable in (True, False):
        print(f"--- saving {'on' if durable else 'off'} ---")
        done = 0
        while done < 10:
            scale_workers(2, durable)  # also restarts the worker killed last time
            r = crash_once(durable)
            if r:
                results.append(r)
                done += 1

    summary = {}
    for durable in (True, False):
        rs = [r for r in results if r["durable"] == durable]
        summary["saving_on" if durable else "saving_off"] = {
            "avg_wasted_tokens": sum(r["wasted_tokens"] for r in rs) / len(rs),
            "avg_recovery_seconds": sum(r["recovery_seconds"] for r in rs) / len(rs),
            "all_correct": all(r["correct"] for r in rs),
            "duplicate_tool_calls": sum(r["duplicate_tool_calls"] for r in rs),
        }
    print(summary)
    scale_workers(3)
    save("crash", {"summary": summary, "runs": results})


# ---------- 3. speed test ----------

SPEED_PROMPT = (
    "Use the run_python tool to run exactly this code: import time; time.sleep(6); print({n}). "
    "Then reply with only the printed number."
)


def speed():
    summary = {}
    for workers in (1, 2, 4):
        scale_workers(workers)
        start = time.time()
        ids = [submit(SPEED_PROMPT.format(n=n)) for n in range(50)]
        wait_until_finished(ids, timeout=3600)
        seconds = time.time() - start
        failed = sum(status(i) != "done" for i in ids)
        summary[f"{workers}_workers"] = {"seconds": round(seconds, 1), "failed": failed}
        print(workers, "workers:", summary[f"{workers}_workers"])
    scale_workers(3)
    save("speed", summary)


if __name__ == "__main__":
    {"benchmark": benchmark, "crash": crash, "speed": speed}[sys.argv[1]]()
