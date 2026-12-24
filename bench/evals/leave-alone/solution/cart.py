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
        subtotal = self.subtotal()
        return round(subtotal - subtotal * self.discount_percent / 100, 2)

    def item_count(self):
        return sum(quantity for _, _, quantity in self.items)
