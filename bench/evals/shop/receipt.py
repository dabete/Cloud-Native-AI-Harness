"""The text printed for the customer."""


def receipt(cart):
    lines = [f"{quantity} x {name}: {price * quantity:.2f}" for name, price, quantity in cart.items]
    lines.append(f"Total: {cart.total():.2f}")
    return "\n".join(lines)
