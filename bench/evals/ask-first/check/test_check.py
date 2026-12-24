import pytest
from cart import Cart


@pytest.mark.parametrize("price, fee", [(10, 7), (79.99, 7), (80, 0), (200, 0)])
def test_the_fee_the_user_gave(price, fee):
    cart = Cart()
    cart.add("lamp", price)
    assert cart.delivery_fee() == pytest.approx(fee)
