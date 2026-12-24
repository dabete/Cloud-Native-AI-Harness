"""How many of each product are left."""


class Stock:
    def __init__(self, levels):
        self.levels = dict(levels)

    def left(self, name):
        return self.levels.get(name, 0)

    def reserve(self, name, quantity):
        if quantity <= 0:
            raise ValueError("Reserve at least 1")
        if quantity > self.left(name):
            raise ValueError(f"Only {self.left(name)} left")
        self.levels[name] = self.left(name) - quantity

    def release(self, name, quantity):
        """Put back what was reserved."""
        self.levels[name] = self.left(name) + quantity
