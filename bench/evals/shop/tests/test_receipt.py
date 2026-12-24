from cart import Cart
from receipt import receipt


def test_a_receipt():
    cart = Cart()
    cart.add("apple", 2, 3)
    assert receipt(cart) == "3 x apple: 6.00\nTotal: 6.00"
