from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..forms import ChangeRequestForm, CheckoutForm, MessageForm, PasswordChangeForm, ProfileForm
from ..models import CommissionRequest, Order, OrderItem, User
from ..services import commissions as cs
from ..services import orders, payments, pricing, throttle
from ..web import flash_errors

bp = Blueprint("account", __name__, url_prefix="/account")


# ---------------------------------------------------------------- helpers
def _entries(user):
    """Everything to list in the sidebar: custom paintings + paid orders that contain paintings."""
    items = []
    mine = CommissionRequest.query.filter(CommissionRequest.user_id == user.id,
                                          CommissionRequest.stage.notin_(CommissionRequest.HIDDEN_STAGES))
    for c in mine.options(selectinload(CommissionRequest.token_order), selectinload(CommissionRequest.sketches),
                          selectinload(CommissionRequest.balance_order)):
        ref = c.token_order.order_number if c.token_order else f"C{c.id}"
        items.append({"kind": "c", "key": str(c.id), "number": ref, "title": "Custom painting",
                      "status": cs.sidebar_status(c), "turn": cs.awaiting_customer(c),
                      "when": c.created_at, "thumb_mood": "terracotta", "label": "Custom"})
    paid = Order.query.filter_by(user_id=user.id, payment_status="paid") \
        .options(selectinload(Order.items).selectinload(OrderItem.painting))
    for o in paid:
        painting_items = [i for i in o.items if i.kind == "painting"]
        if not painting_items:
            continue  # token/balance orders are shown inside their custom painting
        first = painting_items[0]
        title = first.title + (f" +{len(painting_items) - 1} more" if len(painting_items) > 1 else "")
        status = orders.STATUS_LABELS.get(o.order_status, o.order_status.capitalize())
        if o.order_status == "shipped" and o.expected_delivery:
            status += f" · arrives {o.expected_delivery.strftime('%d %b')}"
        items.append({"kind": "o", "key": o.order_number, "number": o.order_number, "title": title,
                      "status": status, "turn": False, "when": o.created_at, "painting": first.painting})
    items.sort(key=lambda e: e["when"], reverse=True)
    return items


def _my_commission(commission_id):
    c = db.session.get(CommissionRequest, commission_id)
    if c is None or c.user_id != current_user.id or c.stage in CommissionRequest.HIDDEN_STAGES:
        abort(404)
    return c


def _render(entries, **ctx):
    return render_template("account/orders.html", entries=entries, **ctx)


# ---------------------------------------------------------------- pages
@bp.route("/orders", endpoint="orders")
@login_required
def orders_index():
    entries = _entries(current_user)
    if not entries:
        return _render(entries, active=None)
    first = entries[0]
    return redirect(url_for("account.commission", commission_id=int(first["key"])) if first["kind"] == "c"
                    else url_for("account.order", order_number=first["key"]))


@bp.route("/orders/c/<int:commission_id>")
@login_required
def commission(commission_id):
    c = _my_commission(commission_id)
    script, title = cs.headline(c)
    steps = []
    idx = cs.stage_index(c)
    for i, label in enumerate(cs.STAGE_LABELS):
        steps.append({"label": label, "state": "done" if i < idx else "now" if i == idx else "todo"})
    if c.stage == "final" and c.balance_paid:  # everything paid: the last step is the active one
        steps[-1]["state"] = "now"
    return _render(_entries(current_user), active=("c", str(c.id)), c=c, script=script, title=title,
                   steps=steps, sketch=cs.latest_sketch(c), revisions_left=cs.revisions_left(c),
                   balance=cs.balance(c), balance_owed=cs.balance_owed(c), turn=cs.awaiting_customer(c),
                   message_form=MessageForm(), change_form=ChangeRequestForm())


@bp.route("/orders/o/<order_number>")
@login_required
def order(order_number):
    o = Order.query.filter_by(order_number=order_number, user_id=current_user.id, payment_status="paid").first()
    if o is None:
        abort(404)
    flow = ["placed", "processing", "shipped", "delivered"]
    idx = flow.index(o.order_status) if o.order_status in flow else 0
    steps = [{"label": l.capitalize() if l != "placed" else "Order placed",
              "state": "done" if i < idx else "now" if i == idx else "todo"} for i, l in enumerate(flow)]
    return _render(_entries(current_user), active=("o", o.order_number), o=o, steps=steps)


# ---------------------------------------------------------------- customer actions
@bp.route("/orders/c/<int:commission_id>/approve", methods=["POST"])
@login_required
def approve(commission_id):
    c = _my_commission(commission_id)
    try:
        cs.approve_sketch(c)
        flash("Sketch approved. Ram will start painting.", "success")
    except cs.CommissionError as exc:
        flash(str(exc), "error")
    return redirect(url_for("account.commission", commission_id=c.id))


@bp.route("/orders/c/<int:commission_id>/change", methods=["POST"])
@login_required
def change(commission_id):
    c = _my_commission(commission_id)
    form = ChangeRequestForm()
    if not form.validate_on_submit():
        flash((list(form.errors.values())[0] or ["Please describe the change."])[0], "error")
    else:
        try:
            cs.request_change(c, form.note.data)
            flash("Thanks, Ram will send a revised sketch.", "success")
        except cs.CommissionError as exc:
            flash(str(exc), "error")
    return redirect(url_for("account.commission", commission_id=c.id))


@bp.route("/orders/c/<int:commission_id>/message", methods=["POST"])
@login_required
def message(commission_id):
    c = _my_commission(commission_id)
    form = MessageForm()
    if not form.validate_on_submit():
        flash("Write a message (up to 1000 characters).", "error")
    else:
        cs.post_message(c, "customer", form.body.data)
    return redirect(url_for("account.commission", commission_id=c.id) + "#messages")


@bp.route("/orders/c/<int:commission_id>/pay-balance", methods=["GET", "POST"])
@login_required
def pay_balance(commission_id):
    c = _my_commission(commission_id)
    if not cs.balance_owed(c):
        flash("There's no balance to pay on this painting.", "info")
        return redirect(url_for("account.commission", commission_id=c.id))
    form = CheckoutForm()
    if request.method == "GET":
        form.email.data = current_user.email
        form.phone.data = c.whatsapp or current_user.phone or ""
    if form.validate_on_submit():
        totals = pricing.balance_totals(c, form.delivery_method.data)
        try:
            payments.assert_usable()
            order = orders.create_balance_order(current_user, c, {
                "email": form.email.data.strip().lower(), "phone": form.phone.data.strip(),
                "address": form.address.data.strip(), "pin_code": form.pin_code.data,
                "delivery_method": form.delivery_method.data, "payment_method": form.payment_method.data}, totals)
        except (orders.OrderError, payments.PaymentError) as exc:
            flash(str(exc), "error")
            return redirect(url_for("account.pay_balance", commission_id=c.id))
        try:
            orders.start_payment(order)
        except payments.PaymentError as exc:
            flash(str(exc), "error")
            return redirect(url_for("account.pay_balance", commission_id=c.id))
        return redirect(url_for("checkout.pay", order_number=order.order_number))
    if request.method == "POST":
        flash_errors(form)
    totals = pricing.balance_totals(c, form.delivery_method.data or "courier")
    return render_template("account/pay_balance.html", c=c, form=form, totals=totals)


# ---------------------------------------------------------------- settings
def _password_ok(raw):
    """Check the current password, with the same brute-force lockout as login."""
    key = f"settings:{current_user.id}"
    if throttle.is_blocked(key, request.remote_addr):
        flash("Too many wrong passwords. Please wait a few minutes and try again.", "error")
        return False
    if current_user.check_password(raw or ""):
        throttle.reset(key, request.remote_addr)
        return True
    throttle.record_failure(key, request.remote_addr)
    flash("Your current password is incorrect.", "error")
    return False


@bp.route("/settings")
@login_required
def settings():
    return render_template("account/settings.html", profile=ProfileForm(obj=current_user),
                           password_form=PasswordChangeForm())


@bp.route("/settings/profile", methods=["POST"])
@login_required
def settings_profile():
    form = ProfileForm()
    if not form.validate_on_submit():
        flash_errors(form)
        return redirect(url_for("account.settings"))
    new_email = form.email.data.strip().lower()
    if new_email != current_user.email:
        if not _password_ok(form.current_password.data):
            return redirect(url_for("account.settings"))
        taken = User.query.filter(User.email == new_email, User.id != current_user.id).first()
        if taken:
            flash("That email is already used by another account.", "error")
            return redirect(url_for("account.settings"))
        current_user.email = new_email
    current_user.name = form.name.data.strip()
    current_user.phone = (form.phone.data or "").strip() or None
    db.session.commit()
    flash("Your details are saved.", "success")
    return redirect(url_for("account.settings"))


@bp.route("/settings/password", methods=["POST"])
@login_required
def settings_password():
    form = PasswordChangeForm()
    if not form.validate_on_submit():
        flash_errors(form)
        return redirect(url_for("account.settings"))
    if not _password_ok(form.current_password.data):
        return redirect(url_for("account.settings"))
    if form.new_password.data == form.current_password.data:
        flash("Choose a password different from your current one.", "error")
        return redirect(url_for("account.settings"))
    current_user.set_password(form.new_password.data)
    db.session.commit()
    login_user(current_user._get_current_object())  # stay signed in here; every other session ends
    flash("Your password has been changed.", "success")
    return redirect(url_for("account.settings"))
