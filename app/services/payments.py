"""Payment gateway layer.

mode "razorpay": orders are created on Razorpay's servers; success is believed ONLY after the
HMAC signature (order_id|payment_id) is verified server-side with the secret key.
mode "mock": DEVELOPMENT ONLY. No money moves. Disabled unless app.debug / testing / ALLOW_MOCK_PAYMENTS.
"""
import hashlib
import hmac

from flask import current_app

from .pricing import to_paise


class PaymentError(RuntimeError):
    pass


def mode():
    return current_app.config.get("PAYMENT_MODE", "mock")


def mock_enabled():
    cfg = current_app.config
    return mode() == "mock" and (current_app.debug or current_app.testing or cfg.get("ALLOW_MOCK_PAYMENTS"))


def razorpay_configured():
    cfg = current_app.config
    return bool(cfg.get("RAZORPAY_KEY_ID") and cfg.get("RAZORPAY_KEY_SECRET"))


def assert_usable():
    """Raise PaymentError if no safe way to take payment is configured."""
    if mode() == "razorpay":
        if not razorpay_configured():
            raise PaymentError("Razorpay is selected but RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET are not set.")
    elif not mock_enabled():
        raise PaymentError("Payments are not configured. Set PAYMENT_MODE=razorpay with credentials.")


def create_gateway_order(order):
    """Create the gateway-side order. Returns the gateway order id (None for mock)."""
    assert_usable()
    if mode() == "mock":
        return f"mock_{order.order_number}"
    import razorpay  # imported lazily so mock mode works without network/credentials
    cfg = current_app.config
    client = razorpay.Client(auth=(cfg["RAZORPAY_KEY_ID"], cfg["RAZORPAY_KEY_SECRET"]))
    try:
        data = client.order.create({
            "amount": to_paise(order.total_amount), "currency": "INR",
            "receipt": order.order_number, "payment_capture": 1,
            "notes": {"order_number": order.order_number},
        })
    except Exception as exc:  # network / auth errors from the SDK
        current_app.logger.error("Razorpay order creation failed for %s: %s", order.order_number, exc)
        raise PaymentError("We couldn't reach the payment gateway. Please try again.") from exc
    return data["id"]


def _hmac_hex(secret, message):
    return hmac.new(secret.encode(), message.encode() if isinstance(message, str) else message,
                    hashlib.sha256).hexdigest()


def _same(expected, given):
    """Constant-time comparison that also copes with non-ASCII input."""
    return hmac.compare_digest(expected.encode(), given.encode("utf-8", "replace"))


def verify_payment_signature(gateway_order_id, payment_id, signature):
    secret = current_app.config.get("RAZORPAY_KEY_SECRET", "")
    if not (secret and gateway_order_id and payment_id and signature):
        return False
    if not all(isinstance(v, str) for v in (gateway_order_id, payment_id, signature)):
        return False
    return _same(_hmac_hex(secret, f"{gateway_order_id}|{payment_id}"), signature)


def verify_webhook_signature(raw_body, signature):
    secret = current_app.config.get("RAZORPAY_WEBHOOK_SECRET", "")
    if not (secret and signature):
        return False
    return _same(_hmac_hex(secret, raw_body), signature)
