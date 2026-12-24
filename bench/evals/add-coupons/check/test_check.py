from datetime import date

import pytest
from cart import Cart
from receipt import receipt


def filled(price=100, discount=0):
    cart = Cart(discount_percent=discount)
    cart.add("lamp", price)
    return cart


@pytest.mark.parametrize("code, today, total", [
    ("SPRING5", date(2026, 3, 1), 95), ("SPRING5", date(2026, 5, 31), 95), ("WINTER12", date(2026, 6, 1), 87.5)])
def test_a_valid_coupon(code, today, total):
    cart = filled(price=90)
    cart.add("pen", 5, 2)
    cart.apply_coupon(code, today)
    assert cart.total() == pytest.approx(total)
    assert receipt(cart).splitlines() == [
        "1 x lamp: 90.00", "2 x pen: 10.00", f"Coupon {code}: -{100 - total:.2f}", f"Total: {total:.2f}"]


@pytest.mark.parametrize("code, today", [("SPRING5", date(2026, 6, 1)), ("NOPE", date(2026, 3, 1))])
def test_a_refused_coupon_changes_nothing(code, today):
    cart = filled()
    with pytest.raises(ValueError):
        cart.apply_coupon(code, today)
    assert cart.total() == 100
    assert receipt(cart) == "1 x lamp: 100.00\nTotal: 100.00"


def test_a_refused_coupon_keeps_the_one_before():
    cart = filled()
    cart.apply_coupon("SPRING5", date(2026, 3, 1))
    with pytest.raises(ValueError):
        cart.apply_coupon("NOPE", date(2026, 3, 1))
    assert cart.total() == pytest.approx(95)
    assert "Coupon SPRING5: -5.00" in receipt(cart)


def test_it_comes_off_after_the_discount():
    cart = filled(discount=10)
    cart.apply_coupon("SPRING5", date(2026, 3, 1))
    assert cart.total() == pytest.approx(85)


def test_the_total_is_never_below_zero():
    cart = filled(price=3)
    cart.apply_coupon("SPRING5", date(2026, 3, 1))
    assert cart.total() == 0
