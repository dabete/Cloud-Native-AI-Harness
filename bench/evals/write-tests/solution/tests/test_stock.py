import pytest
from stock import Stock


def test_reserving_takes_stock():
    stock = Stock({"lamp": 3})
    stock.reserve("lamp", 2)
    assert stock.left("lamp") == 1


def test_everything_left_can_be_reserved():
    stock = Stock({"lamp": 3})
    stock.reserve("lamp", 3)
    assert stock.left("lamp") == 0


@pytest.mark.parametrize("quantity", [4, 0, -1])
def test_a_refused_quantity(quantity):
    stock = Stock({"lamp": 3})
    with pytest.raises(ValueError):
        stock.reserve("lamp", quantity)
    assert stock.left("lamp") == 3


def test_releasing_gives_stock_back():
    stock = Stock({"lamp": 3})
    stock.release("lamp", 2)
    assert stock.left("lamp") == 5
