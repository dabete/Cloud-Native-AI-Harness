"""What a customer is about to buy."""


class Cart:
    def __init__(self, discount_percent=0):
        self.discount_percent = discount_percent
        self.items = []  # (name, price, quantity)

    def add(self, name, price, quantity=1):
        self.items.append((name, price, quantity))

    def subtotal(self):
        """The price of everything, before the discount."""
        return sum(price * quantity for _, price, quantity in self.items)

    def total(self):
        """What the customer pays."""
        total = 0
        for _, price, quantity in self.items:
            total += price * quantity
            total -= total * self.discount_percent / 100
        return round(total, 2)
