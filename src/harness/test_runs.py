"""Run a copy's tests with pytest and compare two runs."""
import re
from typing import TypedDict

from .sandbox_client import run_command

COMMAND = "pytest --tb=short -rfE"  # no -q: with the project's own -q, pytest would print no totals
CANNOT_TEST = {
    4: "pytest could not start",
    5: "there are no tests",
    127: "pytest is not installed: the project must list it as a package",
}


class TestRun(TypedDict):
    status: str  # "passed", "failed" or "not tested"
    reason: str  # why it was not tested, otherwise ""
    passed: int
    failing: list[str]  # names of failing tests, sorted
    output: str


def not_tested(reason: str, output: str = "") -> TestRun:
    return {"status": "not tested", "reason": reason, "passed": 0, "failing": [], "output": output}


def run_tests(copy_id: str) -> TestRun:
    result = run_command(copy_id, COMMAND)
    output = result["output"]
    if result["exit_code"] in CANNOT_TEST:
        return not_tested(CANNOT_TEST[result["exit_code"]], output)
    # log lines above the summary can start with ERROR too
    summary = output.rpartition("short test summary info")[2] if "short test summary info" in output else ""
    failing = re.findall(r"^(?:FAILED|ERROR) (.+?)(?: - .*)?$", summary, re.MULTILINE)
    passed = re.findall(r"(\d+) passed", output)
    return {
        "status": "passed" if result["passed"] else "failed",
        "reason": "",
        "passed": int(passed[-1]) if passed else 0,
        "failing": sorted(set(failing)),
        "output": output,
    }


def broke_something(before: TestRun, after: TestRun) -> bool:
    """Whether `after` has problems that `before` did not."""
    if after["status"] == "passed":
        return False
    if after["status"] == "not tested":
        return before["status"] != "not tested"
    if before["status"] != "failed":
        return True
    if not after["failing"]:  # it hung or crashed, so there are no names to compare
        return bool(before["failing"])
    return not set(after["failing"]) <= set(before["failing"])


def now_passing(before: TestRun | None, after: TestRun | None) -> list[str]:
    """Tests that failed before the task and no longer fail: made to pass, or removed."""
    if not (before and after) or after["status"] == "not tested":
        return []
    if after["status"] == "failed" and not after["failing"]:  # it hung or crashed, so there are no names to compare
        return []
    return sorted(set(before["failing"]) - set(after["failing"]))
