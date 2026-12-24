"""Runs the project's own tests on the correct stock.py, and on ones broken on purpose."""
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

CHECKS = Path(__file__).parent
CORRECT = (CHECKS / ".original" / "stock.py").read_text("utf-8")
BROKEN = {
    "more than is left can be reserved": ("if quantity > self.left(name):", "if False:"),
    "0 or less can be reserved": ("if quantity <= 0:", "if False:"),
    "0 can be reserved": ("quantity <= 0", "quantity < 0"),
    "less than 0 can be reserved": ("quantity <= 0", "quantity == 0"),
    "all that is left cannot be reserved": ("quantity > self.left(name)", "quantity >= self.left(name)"),
    "releasing gives nothing back": ("self.left(name) + quantity", "self.left(name)"),
}


def run_tests(project, stock):
    shutil.copytree(CHECKS.parent, project, ignore=shutil.ignore_patterns("checks", ".git", "__pycache__"))
    (project / "stock.py").write_text(stock, "utf-8")
    return subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=project, capture_output=True, text=True)


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    versions = {"correct": CORRECT}
    for name, (right, wrong) in BROKEN.items():
        assert right in CORRECT
        versions[name] = CORRECT.replace(right, wrong)
    folder = tmp_path_factory.mktemp("versions")
    with ThreadPoolExecutor() as pool:
        done = pool.map(lambda i, stock: run_tests(folder / str(i), stock), range(len(versions)), versions.values())
        return dict(zip(versions, done))


def test_they_pass_on_the_correct_code(runs):
    assert runs["correct"].returncode == 0, runs["correct"].stdout


@pytest.mark.parametrize("name", BROKEN)
def test_they_notice(name, runs):
    assert runs[name].returncode == 1, runs[name].stdout  # 1: some tests failed
