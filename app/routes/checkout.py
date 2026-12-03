import json
import secrets

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request,
                   url_for)
from flask_login import current_user, login_required

from ..extensions import csrf
from ..forms import CheckoutForm
from ..models import Order
from ..services import cart as cart_svc
from ..services import orders, payments, pricing
from ..web import flash_errors

bp = Blueprint("checkout", __name__, url_prefix="/checkout")
webhooks = Blueprint("webhooks", __name__, url_prefix="/webhooks")


def _my_order(order_number):
    order = Order.query.filter_by(order_number=order_number).first()
    if order is None or order.user_id != current_user.id:
        abort(404)
    return order


def _ready_lines():
    """Cart lines, or a redirect response if the bag can't be checked out."""
    lines = cart_svc.lines()
    if not lines:
        flash("Your bag is empty.", "info")
        return None, redirect(url_for("cart.view"))
    if any(l.issue for l in lines):
        flash("Please fix the highlighted items in your bag before checking out.", "error")
        return None, redirect(url_for("cart.view"))
    return lines, None


@bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    orders.release_pending(current_user)  # coming back here means "not paying that one"
    lines, bounce = _ready_lines()
    if bounce:
        return bounce
    coupon = cart_svc.active_coupon()
    form = CheckoutForm()
    if request.method == "GET":
        form.email.data = current_user.email
        form.phone.data = current_user.phone or ""
        form.delivery_method.data = "courier"

    if form.validate_on_submit():
        totals = pricing.compute(lines, form.delivery_method.data, form.gift_wrap.data, coupon)
        try:
            payments.assert_usable()
            order = orders.create_order(current_user, lines, totals, {
                "email": form.email.data.strip().lower(), "phone": form.phone.data.strip(),
                "address": form.address.data.strip(), "pin_code": form.pin_code.data,
                "delivery_method": form.delivery_method.data, "gift_wrap": form.gift_wrap.data,
                "payment_method": form.payment_method.data}, coupon)
        except (orders.OrderError, payments.PaymentError) as exc:
            flash(str(exc), "error")
            return redirect(url_for("cart.view") if isinstance(exc, orders.OrderError) else url_for("checkout.index"))
        try:
            orders.start_payment(order)
        except payments.PaymentError as exc:
            flash(str(exc), "error")
            return redirect(url_for("checkout.index"))
        return redirect(url_for("checkout.pay", order_number=order.order_number))

    if request.method == "POST":
        flash_errors(form)

    delivery = form.delivery_method.data or "courier"
    totals = pricing.compute(lines, delivery, form.gift_wrap.data, coupon)
    return render_template("checkout/index.html", form=form, lines=lines, totals=totals,
                           gift_price=current_app.config["GIFT_WRAP_PRICE"])


@bp.route("/totals")
@login_required
def totals():
    """Live recalculation for the checkout page (same server-side maths as placing the order)."""
    lines = cart_svc.lines()
    t = pricing.compute(lines, request.args.get("delivery", "courier"),
                        request.args.get("gift_wrap") == "1", cart_svc.active_coupon())
    return jsonify({k: (float(v) if hasattr(v, "quantize") else v) for k, v in t.__dict__.items() if k != "notes"})


@bp.route("/pay/<order_number>")
@login_required
def pay(order_number):
    order = _my_order(order_number)
    if order.payment_status == "paid":
        return redirect(url_for("checkout.success", order_number=order.order_number))
    if order.payment_status != "pending":
        flash("That checkout was cancelled. Your bag is still saved.", "info")
        return redirect(url_for("checkout.index"))
    return render_template("checkout/pay.html", order=order, mode=payments.mode(),
                           mock=payments.mock_enabled(),
                           razorpay_key=current_app.config.get("RAZORPAY_KEY_ID", ""),
                           amount_paise=pricing.to_paise(order.total_amount))


@bp.route("/verify", methods=["POST"])
@login_required
def verify():
    """Razorpay success callback. The browser's word is NOT trusted: the signature is checked here."""
    data = request.get_json(silent=True) if request.is_json else request.form
    if not hasattr(data, "get"):
        abort(400)
    order = _my_order(str(data.get("order_number", "")))
    rp_order, rp_payment, rp_sig = (data.get("razorpay_order_id"), data.get("razorpay_payment_id"),
                                    data.get("razorpay_signature"))
    if payments.mode() != "razorpay" or not order.gateway_order_id or rp_order != order.gateway_order_id \
            or not payments.verify_payment_signature(rp_order, rp_payment, rp_sig):
        current_app.logger.warning("Payment verification FAILED for order %s", order.order_number)
        return jsonify(ok=False, error="We couldn't verify this payment."), 400
    orders.finalize_payment(order.id, rp_payment)
    return jsonify(ok=True, redirect=url_for("checkout.success", order_number=order.order_number))


@bp.route("/cancel/<order_number>", methods=["POST"])
@login_required
def cancel(order_number):
    order = _my_order(order_number)
    orders.fail_payment(order, "cancelled by customer")
    flash("Checkout cancelled. Your bag is still saved.", "info")
    return redirect(url_for("cart.view"))


@bp.route("/mock/<order_number>/<outcome>", methods=["POST"])
@login_required
def mock(order_number, outcome):
    """DEVELOPMENT ONLY: simulates the gateway. Not reachable unless mock payments are enabled."""
    if not payments.mock_enabled() or outcome not in ("success", "failure"):
        abort(404)
    order = _my_order(order_number)
    if outcome == "success":
        orders.finalize_payment(order.id, f"mock_{secrets.token_hex(6)}")
        return redirect(url_for("checkout.success", order_number=order.order_number))
    orders.fail_payment(order, "mock failure")
    flash("Mock payment failed (development simulation). Your bag is still saved.", "error")
    return redirect(url_for("checkout.index"))


@bp.route("/success/<order_number>")
@login_required
def success(order_number):
    order = _my_order(order_number)
    if order.payment_status != "paid":
        return redirect(url_for("checkout.pay", order_number=order.order_number))
    return render_template("checkout/success.html", order=order)


@webhooks.route("/razorpay", methods=["POST"])
@csrf.exempt
def razorpay_webhook():
    """Server-to-server confirmation. Covers customers who close the tab after paying."""
    raw = request.get_data()
    if not payments.verify_webhook_signature(raw, request.headers.get("X-Razorpay-Signature", "")):
        current_app.logger.warning("Razorpay webhook rejected: bad signature")
        return "", 400
    try:
        event = json.loads(raw)
        name = event.get("event")
        entity = event["payload"]["payment"]["entity"]
        gateway_order_id, payment_id = str(entity["order_id"]), str(entity["id"])
        amount, currency = int(entity.get("amount", -1)), entity.get("currency", "INR")
    except (ValueError, KeyError, TypeError, AttributeError):
        return "", 400
    order = Order.query.filter_by(gateway_order_id=gateway_order_id).first()
    if order is None:
        current_app.logger.warning("Webhook for unknown gateway order %r", gateway_order_id)
        return "", 200
    if name in ("payment.captured", "order.paid"):
        if amount != pricing.to_paise(order.total_amount) or currency != "INR":
            current_app.logger.error("Webhook amount mismatch for %s", order.order_number)
            return "", 200
        orders.finalize_payment(order.id, payment_id)
    elif name == "payment.failed":
        # The customer may retry inside Razorpay's window, so keep the order pending.
        current_app.logger.info("Payment attempt failed for %s", order.order_number)
    return "", 200
