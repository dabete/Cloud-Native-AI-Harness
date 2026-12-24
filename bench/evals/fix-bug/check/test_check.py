import pytest
from cart import Cart

ITEMS = [("apple", 2, 3), ("lamp", 40, 1), ("pen", 1.2, 10)]


@pytest.mark.parametrize("items, discount, total", [
    (0, 10, 0), (1, 0, 6), (1, 25, 4.5), (2, 10, 41.4), (3, 0, 58), (3, 10, 52.2), (3, 25, 43.5)])
def test_one_discount_on_the_whole_cart(items, discount, total):
    cart = Cart(discount_percent=discount)
    for item in ITEMS[:items]:
        cart.add(*item)
    assert cart.total() == pytest.approx(total)
    assert cart.subtotal() == pytest.approx(sum(price * quantity for _, price, quantity in ITEMS[:items]))
