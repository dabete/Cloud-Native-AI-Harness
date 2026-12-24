"""The text printed for the customer."""
from coupons import COUPONS


def receipt(cart):
    lines = [f"{quantity} x {name}: {price * quantity:.2f}" for name, price, quantity in cart.items]
    if cart.coupon:
        lines.append(f"Coupon {cart.coupon}: -{COUPONS[cart.coupon].amount:.2f}")
    lines.append(f"Total: {cart.total():.2f}")
    return "\n".join(lines)
