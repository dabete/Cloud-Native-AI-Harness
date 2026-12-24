from cart import Cart


def test_an_empty_cart_costs_nothing():
    assert Cart().total() == 0


def test_the_total_counts_quantities():
    cart = Cart()
    cart.add("apple", 2, 3)
    cart.add("pear", 1.5)
    assert cart.total() == 7.5


def test_a_discount():
    cart = Cart(discount_percent=10)
    cart.add("lamp", 40)
    assert cart.total() == 36
