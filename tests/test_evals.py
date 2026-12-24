"""Each eval job's check must pass right work and fail wrong work. Runs only our own solutions, never a model's."""
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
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


def test_tests_in_the_root_folder_count(tmp_path):
    solved(tmp_path, "write-tests")
    (tmp_path / "tests" / "test_stock.py").rename(tmp_path / "test_the_stock.py")
    add_checks(tmp_path, "write-tests")
    assert passes(tmp_path)
