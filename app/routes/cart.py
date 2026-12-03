from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..services import cart as cart_svc
from ..services import orders
from ..services import pricing, throttle
from ..web import safe_next

bp = Blueprint("cart", __name__, url_prefix="/cart")


@bp.route("/")
def view():
    if current_user.is_authenticated:
        orders.release_pending(current_user)  # their own unpaid reservation shouldn't block them
    lines = cart_svc.lines()
    coupon = cart_svc.active_coupon()
    totals = pricing.compute(lines, coupon=coupon)
    blocked = any(l.issue for l in lines)
    return render_template("cart/view.html", lines=lines, totals=totals, blocked=blocked)


@bp.route("/add", methods=["POST"])
def add():
    try:
        pid = int(request.form.get("painting_id", ""))
    except ValueError:
        flash("That painting doesn't exist.", "error")
        return redirect(url_for("shop.index"))
    ok, msg = cart_svc.add(pid, 1, request.form.get("frame", "none"))
    flash(msg, "success" if ok else "error")
    if not ok:
        return redirect(safe_next(request.referrer, "shop.index"))
    return redirect(url_for("cart.view"))


@bp.route("/update", methods=["POST"])
def update():
    try:
        cart_svc.set_qty(request.form.get("key", ""), int(request.form.get("qty", "1")))
    except (ValueError, TypeError):
        flash("Couldn't update that item.", "error")
    return redirect(url_for("cart.view"))


@bp.route("/remove", methods=["POST"])
def remove():
    try:
        cart_svc.remove(request.form.get("key", ""))
    except (ValueError, TypeError):
        flash("Couldn't remove that item.", "error")
    return redirect(url_for("cart.view"))


@bp.route("/coupon", methods=["POST"])
@throttle.limit_posts("coupon", 20, 10)
def coupon():
    if request.form.get("remove"):
        cart_svc.remove_coupon()
        flash("Coupon removed.", "info")
    else:
        ok, msg = cart_svc.apply_coupon(request.form.get("code"))
        flash(msg, "success" if ok else "error")
    return redirect(safe_next(request.form.get("next"), "cart.view"))
