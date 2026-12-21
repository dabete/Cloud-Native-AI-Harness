import pytest

import harness.test_runs as test_runs
from harness.test_runs import broke_something, not_tested, now_passing, run_tests

SUMMARY = """.F.E
ERROR    root:app.py:3 a log line, not a test
=========================== short test summary info ===========================
FAILED tests/test_a.py::test_x[a b] - assert 1 == 2
ERROR tests/test_b.py - ImportError: no module
1 failed, 2 passed, 1 error in 0.10s"""


def results(monkeypatch, exit_code, output=""):
    monkeypatch.setattr(test_runs, "run_command", lambda copy_id, command: {
        "passed": exit_code == 0, "exit_code": exit_code, "output": output})
    return run_tests("ab12cd34")


def test_reads_names_and_counts(monkeypatch):
    run = results(monkeypatch, 1, SUMMARY)
    assert (run["status"], run["passed"]) == ("failed", 2)
    assert run["failing"] == ["tests/test_a.py::test_x[a b]", "tests/test_b.py"]
    assert results(monkeypatch, 0, "3 passed in 0.1s")["status"] == "passed"


@pytest.mark.parametrize("exit_code, reason", [(5, "no tests"), (127, "pytest is not installed"), (4, "could not start")])
def test_not_tested_says_why(monkeypatch, exit_code, reason):
    run = results(monkeypatch, exit_code)
    assert run["status"] == "not tested" and reason in run["reason"]


def test_tests_that_hang_have_failed(monkeypatch):
    assert results(monkeypatch, None)["status"] == "failed"


def run(status, *failing):
    return {"status": status, "reason": "", "passed": 1, "failing": list(failing), "output": ""}


@pytest.mark.parametrize("before, after, broke", [
    (run("passed"), run("passed"), False),
    (run("passed"), run("failed", "a"), True),
    (run("failed", "a"), run("failed", "a"), False),      # was already broken
    (run("failed", "a"), run("failed", "a", "b"), True),
    (run("failed", "a", "b"), run("failed", "b"), False),
    (run("passed"), run("failed"), True),                 # hung: no names
    (run("failed", "a"), run("failed"), True),            # now hangs, before it only failed
    (run("failed"), run("failed"), False),
    (run("passed"), not_tested("pytest could not start"), True),
    (run("failed", "a"), not_tested("there are no tests"), True),
    (not_tested("there are no tests"), run("failed", "a"), True),
    (not_tested("setup failed"), not_tested("setup failed"), False),
])
def test_only_new_failures_count(before, after, broke):
    assert broke_something(before, after) is broke


@pytest.mark.parametrize("before, after, fixed", [
    (run("failed", "a", "b"), run("passed"), ["a", "b"]),
    (run("failed", "a", "b"), run("failed", "b", "c"), ["a"]),
    (run("passed"), run("passed"), []),
    (run("failed", "a"), run("failed"), []),                    # hung: no names, so nothing to compare
    (run("failed", "a"), not_tested("pytest could not start"), []),
    (not_tested("setup failed"), run("passed"), []),
    (run("failed", "a"), None, []),                             # not finished yet
    (None, None, []),
])
def test_already_failing_tests_that_now_pass_are_named(before, after, fixed):
    # the Coder kept making an unrelated failing test pass, whatever its instructions said
    assert now_passing(before, after) == fixed


def test_project_settings_cannot_hide_the_totals():
    assert "-q" not in test_runs.COMMAND.split()  # with the project's own -q, pytest would print no totals
