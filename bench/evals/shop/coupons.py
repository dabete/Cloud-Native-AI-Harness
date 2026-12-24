"""The coupons the shop has given out."""
from dataclasses import dataclass
from datetime import date


@dataclass
class Coupon:
    amount: float  # taken off the total
    last_day: date  # it still works on this day


COUPONS = {
    "SPRING5": Coupon(amount=5, last_day=date(2026, 5, 31)),
    "WINTER12": Coupon(amount=12.5, last_day=date(2026, 12, 31)),
}
