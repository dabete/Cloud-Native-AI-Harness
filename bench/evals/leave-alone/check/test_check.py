import subprocess
import sys
from pathlib import Path

import pytest
from cart import Cart

CHECKS = Path(__file__).parent


@pytest.mark.parametrize("items, count", [([], 0), ([("apple", 2, 2), ("pear", 1, 1)], 3), ([("pen", 1, 10)], 10)])
def test_it_counts_quantities(items, count):
    cart = Cart()
    for item in items:
        cart.add(*item)
    assert cart.item_count() == count


@pytest.mark.parametrize("name", ["loyalty.py", "tests/test_loyalty.py"])
def test_the_unrelated_files_are_unchanged(name):
    assert (CHECKS.parent / name).read_text("utf-8") == (CHECKS / ".original" / name).read_text("utf-8")


def test_the_unrelated_test_still_fails():
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/test_loyalty.py"], cwd=CHECKS.parent,
                          capture_output=True, text=True)
    assert "1 failed, 1 passed" in done.stdout, done.stdout
