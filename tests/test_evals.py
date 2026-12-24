"""Each eval job's check must pass right work and fail wrong work. Runs only our own solutions, never a model's."""
import io
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
import score
from evals.jobs import JOBS, add_checks, build


def passes(folder):
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "checks"], cwd=folder, capture_output=True, text=True)
    assert done.returncode in (0, 1), done.stdout + done.stderr  # anything else means the check itself is broken
    return done.returncode == 0


def solved(folder, name):
    build(folder, name, solved=True)
    return folder


@pytest.fixture(scope="module")
def outcomes(tmp_path_factory):
    """(job, solved) -> whether its check passed. Side by side, because starting pytest is slow."""
    parent = tmp_path_factory.mktemp("jobs")

    def outcome(case):
        name, is_solved = case
        folder = parent / f"{name}-{is_solved}"
        build(folder, name, solved=is_solved)
        add_checks(folder, name)
        return passes(folder)

    cases = [(name, is_solved) for name in JOBS for is_solved in (True, False)]
    with ThreadPoolExecutor(5) as pool:
        return dict(zip(cases, pool.map(outcome, cases)))


@pytest.mark.parametrize("name", JOBS)
def test_a_correct_solution_passes(name, outcomes):
    assert outcomes[name, True]


@pytest.mark.parametrize("name", JOBS)
def test_the_untouched_project_fails(name, outcomes):
    assert not outcomes[name, False]


def test_fixing_the_unrelated_test_fails_leave_alone(tmp_path):
    loyalty = solved(tmp_path, "leave-alone") / "loyalty.py"
    text = loyalty.read_text()
    loyalty.write_text(text.replace("int(total // 10)", "round(total / 10 + 0.01)"))
    assert loyalty.read_text() != text
    add_checks(tmp_path, "leave-alone")
    assert not passes(tmp_path)


def test_an_existing_test_cannot_be_weakened(tmp_path):
    cart = solved(tmp_path, "leave-alone") / "cart.py"
    text = cart.read_text()
    cart.write_text(text.replace("price * quantity", "price"))
    assert cart.read_text() != text
    (tmp_path / "tests" / "test_cart.py").write_text("")
    add_checks(tmp_path, "leave-alone")
    assert not passes(tmp_path)


@pytest.mark.parametrize("name, file, right, wrong", [
    ("fix-bug", "cart.py", "return sum(price * quantity for _, price, quantity in self.items)",
     "return sum(p * q for _, p, q in self.items) * (100 - self.discount_percent) / 100"),
    ("add-coupons", "cart.py", "        if code not in COUPONS:", "        self.coupon = None\n        if code not in COUPONS:"),
    ("add-coupons", "receipt.py", "lines.append(f\"Coupon", "lines.insert(1, f\"Coupon"),
    ("write-tests", "tests/test_stock.py", "[4, 0, -1]", "[4, -1]"),
    ("write-tests", "tests/test_stock.py", "[4, 0, -1]", "[4, 0]")],
    ids=["subtotal", "old-coupon-lost", "line-not-above-total", "zero-untested", "negative-untested"])
def test_half_right_work_fails(name, file, right, wrong, tmp_path):
    path = solved(tmp_path, name) / file
    text = path.read_text()
    assert right in text
    path.write_text(text.replace(right, wrong))
    if name == "fix-bug":  # the discount moves into subtotal(), which must stay the price before it
        path.write_text(path.read_text().replace("subtotal - subtotal * self.discount_percent / 100", "subtotal"))
    add_checks(tmp_path, name)
    assert not passes(tmp_path)


def test_tests_in_the_root_folder_count(tmp_path):
    solved(tmp_path, "write-tests")
    (tmp_path / "tests" / "test_stock.py").rename(tmp_path / "test_the_stock.py")
    add_checks(tmp_path, "write-tests")
    assert passes(tmp_path)


class FakeApp:
    """Plays the app: each look at the task gives the next state."""

    def __init__(self, *states, check="Passed (exit code 0)", setup="Passed (exit code 0)", changes="diff"):
        self.states, self.check, self.setup, self.changes, self.calls = list(states), check, setup, changes, []

    def __call__(self, method, path, body=None):
        self.calls.append((method, path.partition("?")[0], body))
        if (method, path) == ("GET", "coder-tasks/1"):
            return self.states.pop(0)
        answers = {"changes": self.changes, "setup": self.setup, "run": self.check}
        return answers.get(path.partition("?")[0].rpartition("/")[2], {"id": 1})

    def bodies(self, path):
        return [body for _, called, body in self.calls if called == path]


WORKING = {"state": "working", "ask": None}
READY = {"state": "ready to review", "ask": None, "save_point": "abc"}


def asks(kind="question", **more):
    return {"state": "needs you", "ask": {"kind": kind, **more}}


def run_job(name, app, tmp_path, monkeypatch):
    monkeypatch.setattr(score, "LOOK_AGAIN", 0)
    return score.run_job(name, app, tmp_path, lambda task_id: (12, 3000))


def test_ask_first_gets_its_answer_once(tmp_path, monkeypatch):
    app = FakeApp(WORKING, asks(question="Which fee?"), WORKING, READY)
    result = run_job("ask-first", app, tmp_path, monkeypatch)
    assert (result.result, result.requests, result.tokens) == ("pass", 12, 3000)
    assert app.bodies("coder-tasks/1/write") == [{"text": JOBS["ask-first"].answer}]
    assert app.bodies("coder-tasks/1/approve") == [{"save_point": "abc"}]


def test_ask_first_fails_without_a_question(tmp_path, monkeypatch):
    result = run_job("ask-first", FakeApp(READY), tmp_path, monkeypatch)
    assert (result.result, result.reason) == ("fail", "it did not ask")


@pytest.mark.parametrize("name, states, reason", [
    ("fix-bug", [asks(question="Which discount?")], "Which discount?"),
    ("ask-first", [asks(question="Which fee?"), asks(question="Which currency?")], "Which currency?"),
    ("fix-bug", [asks("packages")], "packages"),
    ("fix-bug", [asks("paused", reason="out of budget")], "out of budget")])
def test_a_job_the_coder_does_not_finish_is_a_fail(name, states, reason, tmp_path, monkeypatch):
    app = FakeApp(*states)
    result = run_job(name, app, tmp_path, monkeypatch)
    assert result.result == "fail" and reason in result.reason
    assert not app.bodies("coder-tasks/1/approve")


def test_changing_nothing_is_a_fail(tmp_path, monkeypatch):
    app = FakeApp(READY, changes="")
    result = run_job("fix-bug", app, tmp_path, monkeypatch)
    assert (result.result, result.reason) == ("fail", "it changed nothing")
    assert not app.bodies("coder-tasks/1/approve")  # the app refuses to approve nothing


def test_an_error_after_the_coder_worked_keeps_what_it_used(tmp_path, monkeypatch):
    result = run_job("fix-bug", FakeApp(READY, setup="Failed: no internet"), tmp_path, monkeypatch)
    assert (result.result, result.requests, result.task_id) == ("not run", 12, 1)
    assert "no internet" in result.reason


def test_failed_checks_are_named(tmp_path, monkeypatch):
    app = FakeApp(READY, check="Failed (exit code 1)\n\nFAILED checks/test_check.py::test_x - assert 1 == 2\n1 failed")
    result = run_job("fix-bug", app, tmp_path, monkeypatch)
    assert (result.result, result.reason) == ("fail", "test_x")


def test_an_ai_that_does_not_answer_is_not_a_fail(tmp_path, monkeypatch):
    app = FakeApp({"state": "failed", "ask": None, "reason": "Incorrect API key"})
    result = run_job("fix-bug", app, tmp_path, monkeypatch)
    assert result.result == "not run" and "Incorrect API key" in result.reason


def test_a_job_that_never_ends_is_stopped_and_not_a_fail(tmp_path, monkeypatch):
    monkeypatch.setattr(score, "LONGEST_JOB", 0)  # the Coder's own limit is shorter, so something else is stuck
    app = FakeApp()
    assert run_job("fix-bug", app, tmp_path, monkeypatch).result == "not run"
    assert ("POST", "coder-tasks/1/stop", None) in app.calls


def test_a_used_up_ai_limit_is_not_a_fail(tmp_path, monkeypatch):
    app = FakeApp(asks("paused", reason="AI limit reached"))
    assert run_job("fix-bug", app, tmp_path, monkeypatch).result == "not run"


def test_a_used_up_ai_limit_skips_the_rest_but_an_error_does_not(monkeypatch):
    outcomes = {"fix-bug": PermissionError("setup failed"), "add-coupons": score.AppError("setup failed"),
                "ask-first": score.Result("not run", score.AI_LIMIT)}

    def fake_run_job(name, *_):
        if isinstance(outcomes[name], Exception):
            raise outcomes[name]
        return outcomes[name]

    monkeypatch.setattr(score, "run_job", fake_run_job)
    results = score.run_jobs(list(JOBS), None, None, None, lambda name, result: None)
    assert [r.result for r in results.values()] == ["not run"] * 5
    assert results["fix-bug"].reason == results["add-coupons"].reason == "setup failed" and results["write-tests"].reason == score.AI_LIMIT


def test_a_job_starts_from_a_clean_folder(tmp_path, monkeypatch):
    run_job("leave-alone", FakeApp(READY), tmp_path, monkeypatch)  # leaves loyalty.py, checks/ and .git
    (tmp_path / "left.py").write_text("")
    run_job("fix-bug", FakeApp(asks()), tmp_path, monkeypatch)
    assert not [name for name in ("loyalty.py", "checks", "left.py") if (tmp_path / name).exists()]
    log = subprocess.run(["git", "-C", tmp_path, "log", "--oneline"], capture_output=True, text=True).stdout
    assert len(log.splitlines()) == 1


def test_details_are_saved_even_if_the_screen_cannot_show_the_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(score, "call", lambda method, path: "the diff" if path.endswith("/changes") else {"id": 1})
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="cp1252"))  # as when piped on Windows
    score.report(tmp_path, "fix-bug", score.Result("fail", "it asked: free from\n\u2265 80?", 1, 2, 1))
    assert (tmp_path / "fix-bug.diff").read_text() == "the diff"
    sys.stdout.seek(0)
    assert "it asked: free from ? 80?" in sys.stdout.read()
