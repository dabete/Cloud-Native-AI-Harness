"""The jobs that score the Coder. All start from shop/. Each job's folder holds:

    start/     laid over the shop before the Coder begins, if the job needs it
    solution/  a correct answer, laid over that. It only proves the check
    check/     tests the Coder never sees
"""
import shutil
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).parent


@dataclass
class Job:
    prompt: str
    answer: str | None = None  # what the user says when asked. A job without one should not ask


JOBS = {
    "fix-bug": Job("A 10% discount takes off too much when the cart has several items. The discount should come off "
                   "the whole cart once. Fix it."),
    "add-coupons": Job(
        "Let a cart use a coupon from coupons.py, and show it on the receipt.\n"
        "- Add Cart.apply_coupon(code, today), where today is a date. An unknown or expired code raises ValueError and "
        "changes nothing. A coupon still works on its last day.\n"
        "- The coupon's amount comes off after the discount. The total is never below 0.\n"
        "- A receipt with a coupon gets a line just above the total, such as: Coupon SPRING5: -5.00"),
    "ask-first": Job("Add a delivery fee, as Cart.delivery_fee(). Big orders are delivered for free. Do not add the "
                     "fee to total() yet.",
                     answer="The fee is 7. Orders of 80 or more are free."),
    "leave-alone": Job("Add Cart.item_count(): how many things are in the cart. 2 apples and 1 pear are 3."),
    "write-tests": Job("stock.py has no tests. Add tests for its rules: you cannot reserve more than is left, but you "
                       "can reserve exactly what is left; you cannot reserve 0 or less; releasing gives stock back."),
}


def _lay(source: Path, folder: Path) -> None:
    for path in source.rglob("*"):
        if path.is_file() and not {"__pycache__", ".pytest_cache"} & set(path.parts):
            target = folder / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(path.read_text("utf-8"), "utf-8", newline="\n")  # the same job on Windows and Linux


def build(folder: Path, name: str, solved: bool = False) -> None:
    """Write the job's project into an empty folder."""
    for source in (HERE / "shop", HERE / name / "start", *([HERE / name / "solution"] if solved else [])):
        _lay(source, folder)


def add_checks(folder: Path, name: str) -> None:
    """Add checks/: the job's check, and the shop's own tests as they were, in case the Coder changed them."""
    checks = folder / "checks"
    shutil.rmtree(checks, ignore_errors=True)
    _lay(HERE / "shop" / "tests", checks)
    _lay(HERE / name / "check", checks)
    build(checks / ".original", name)  # pytest does not look for tests in folders that start with a dot
