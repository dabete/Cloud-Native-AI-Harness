"""What a customer is about to buy."""
from coupons import COUPONS


class Cart:
    def __init__(self, discount_percent=0):
        self.discount_percent = discount_percent
        self.coupon = None  # its code
        self.items = []  # (name, price, quantity)

    def add(self, name, price, quantity=1):
        self.items.append((name, price, quantity))

    def subtotal(self):
        """The price of everything, before the discount."""
        return sum(price * quantity for _, price, quantity in self.items)

    def total(self):
        """What the customer pays."""
        subtotal = self.subtotal()
        total = subtotal - subtotal * self.discount_percent / 100
        if self.coupon:
            total = max(0, total - COUPONS[self.coupon].amount)
        return round(total, 2)

    def apply_coupon(self, code, today):
        if code not in COUPONS:
            raise ValueError(f"There is no coupon {code}")
        if today > COUPONS[code].last_day:
            raise ValueError(f"The coupon {code} has expired")
        self.coupon = code
