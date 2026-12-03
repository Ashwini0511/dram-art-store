"""Order lifecycle. Stock is reserved when the order is created and released if payment fails,
so two buyers can never both pay for the last original.

pending --(verified payment)--> paid
pending --(failure / replaced by a newer checkout)--> failed (order cancelled, stock released)

Every change of state or stock is a single conditional UPDATE, so two requests arriving together
(browser callback + webhook, a double click) can't both apply it.

A paid order marked "needs_review" never holds stock: the money arrived after the goods had gone.
"""
from datetime import timedelta

from flask import current_app
from sqlalchemy import update

from ..extensions import db
from ..models import CartItem, CommissionRequest, Order, OrderItem, Painting, now
from . import payments

STATUS_LABELS = {"placed": "Order placed", "processing": "Being prepared", "shipped": "Shipped",
                 "delivered": "Delivered", "cancelled": "Cancelled", "needs_review": "Being checked"}


class OrderError(ValueError):
    """Raised with a customer-safe message when an order can't be created or changed."""


def locked_painting(pid):
    """Current database row, locked until commit (populate_existing: never a stale cached copy)."""
    return db.session.query(Painting).filter_by(id=pid).populate_existing().with_for_update().one_or_none()


def _update_where(model, values, *conditions):
    result = db.session.execute(update(model).where(*conditions).values(**values),
                                execution_options={"synchronize_session": "fetch"})
    return result.rowcount == 1


def _take_stock(painting_id, qty):
    return _update_where(Painting, {"stock_quantity": Painting.stock_quantity - qty},
                         Painting.id == painting_id, Painting.stock_quantity >= qty)


def _release_stock(order):
    for item in order.items:
        if item.painting_id:
            _update_where(Painting, {"stock_quantity": Painting.stock_quantity + item.quantity},
                          Painting.id == item.painting_id)


def _new_order(user, totals, form, **extra):
    if totals.total < 1:
        raise OrderError("This order comes to ₹0, so it can't be paid online. Please message Ram.")
    return Order(
        user_id=user.id, subtotal=totals.items_subtotal, shipping=totals.shipping, gst=totals.gst_included,
        total_amount=totals.total, contact_email=form["email"], contact_phone=form["phone"],
        shipping_address=form["address"], pin_code=form["pin_code"], delivery_method=form["delivery_method"],
        payment_method=form["payment_method"], payment_status="pending", order_status="placed", **extra)


def _save_new(order):
    db.session.add(order)
    db.session.flush()
    order.order_number = f"DRM-{1000 + order.id}"
    db.session.commit()


def create_order(user, lines, totals, form, coupon=None):
    """Create a pending order + reserve stock, atomically. Raises OrderError on any problem."""
    if not lines:
        raise OrderError("Your bag is empty.")
    # Replace any earlier unpaid checkout by this user, releasing its stock first.
    release_pending(user, "replaced by a newer checkout")
    try:
        order = _new_order(user, totals, form, discount=totals.discount, coupon_id=coupon.id if coupon else None,
                           gift_wrap=bool(form["gift_wrap"]) and totals.gift_wrap > 0)
        for line in lines:
            if line.kind == "painting":
                p = locked_painting(line.painting.id)
                if p is None or not p.is_published or p.listing_type == "made_to_order":
                    raise OrderError(f"'{line.painting.title}' is no longer available.")
                if not _take_stock(p.id, line.qty):
                    raise OrderError(f"'{p.title}' is no longer available in that quantity.")
                order.items.append(OrderItem(painting_id=p.id, title=p.title, frame=line.frame,
                                             quantity=line.qty, unit_price=p.price))
            else:
                c = line.commission
                if c.user_id != user.id or c.stage != "draft":
                    raise OrderError("A custom painting in your bag can't be paid for.")
                order.items.append(OrderItem(commission_id=c.id, kind="token", title="Custom painting · token",
                                             quantity=1, unit_price=c.token_amount))
        _save_new(order)
    except Exception as exc:
        db.session.rollback()
        if not isinstance(exc, OrderError):
            current_app.logger.exception("Order creation failed")
        raise
    current_app.logger.info("Order %s created (pending) total=%s", order.order_number, order.total_amount)
    return order


def create_balance_order(user, commission, form, totals):
    """Order for the remaining balance of an approved custom painting (+ shipping)."""
    if commission.user_id != user.id or commission.stage != "final" or commission.balance_paid:
        raise OrderError("There is no balance to pay on this painting.")
    release_pending(user, "replaced by a newer checkout")
    try:
        order = _new_order(user, totals, form, discount=0, gift_wrap=False)
        order.items.append(OrderItem(commission_id=commission.id, kind="balance",
                                     title="Custom painting · balance", quantity=1,
                                     unit_price=totals.items_subtotal))
        _save_new(order)
    except Exception:
        db.session.rollback()
        raise
    current_app.logger.info("Balance order %s created for commission %s", order.order_number, commission.id)
    return order


def start_payment(order):
    """Create the gateway-side order. On failure the order is cancelled and PaymentError re-raised."""
    try:
        order.gateway_order_id = payments.create_gateway_order(order)
        db.session.commit()
    except payments.PaymentError:
        fail_payment(order, "gateway order creation failed")
        raise


def fail_payment(order, reason="payment failed"):
    """Mark an unpaid order failed and release its stock. No-op if already paid/failed."""
    claimed = _update_where(Order, {"payment_status": "failed", "order_status": "cancelled"},
                            Order.id == order.id, Order.payment_status == "pending")
    if not claimed:
        return False
    _release_stock(order)
    db.session.commit()
    current_app.logger.info("Order %s marked failed: %s", order.order_number, reason)
    return True


def release_pending(user, reason="customer returned to bag"):
    """Release this customer's own unpaid orders."""
    for old in Order.query.filter_by(user_id=user.id, payment_status="pending").all():
        fail_payment(old, reason)


def expire_stale():
    """Release stock held by orders that were never paid. Cheap enough to run on shop requests."""
    cutoff = now() - timedelta(minutes=current_app.config["PENDING_ORDER_MINUTES"])
    for old in Order.query.filter(Order.payment_status == "pending", Order.created_at < cutoff).all():
        fail_payment(old, "expired unpaid")


def _paid_elsewhere(item, order):
    """Has this custom painting's token / balance already been paid by a different order?"""
    c = db.session.get(CommissionRequest, item.commission_id)
    if c is None:
        return False
    if item.kind == "balance":
        return c.balance_paid and c.balance_order_id != order.id
    return c.token_paid and c.order_id != order.id


def _reclaim(order):
    """A cancelled order got paid after all. Take the stock back, all or nothing."""
    if any(i.commission_id and _paid_elsewhere(i, order) for i in order.items):
        return False
    taken = []
    for item in order.items:
        if item.painting_id:
            if not _take_stock(item.painting_id, item.quantity):
                for done in taken:
                    _update_where(Painting, {"stock_quantity": Painting.stock_quantity + done.quantity},
                                  Painting.id == done.painting_id)
                return False
            taken.append(item)
    return True


def finalize_payment(order_id, payment_id, method=None):
    """Mark an order paid after a VERIFIED payment. Idempotent. Returns the order."""
    late = False
    if not _update_where(Order, {"payment_status": "paid"}, Order.id == order_id, Order.payment_status == "pending"):
        late = _update_where(Order, {"payment_status": "paid"}, Order.id == order_id, Order.payment_status == "failed")
        if not late:
            db.session.commit()
            return db.session.get(Order, order_id)  # already paid

    order = db.session.get(Order, order_id)
    if late:
        if _reclaim(order):
            order.order_status = "placed"
        else:
            order.order_status = "needs_review"
            current_app.logger.error("PAID BUT UNFULFILLABLE: order %s payment %s needs a manual refund",
                                     order.order_number, payment_id)
    order.payment_ref = payment_id
    if method:
        order.payment_method = method
    for item in order.items:
        if not item.commission_id or _paid_elsewhere(item, order):
            continue
        c = db.session.get(CommissionRequest, item.commission_id)
        if c is None:
            continue
        if item.kind == "balance":
            c.balance_paid = True
            c.balance_order_id = order.id
        else:
            if not c.token_paid:
                c.stage = "received"
            c.token_paid = True
            c.order_id = order.id
    paid_ids = [i.painting_id for i in order.items if i.painting_id]
    if paid_ids:
        CartItem.query.filter(CartItem.user_id == order.user_id,
                              CartItem.painting_id.in_(paid_ids)).delete(synchronize_session=False)
    db.session.commit()
    current_app.logger.info("Order %s paid (ref %s)", order.order_number, payment_id)
    return order


def change_fulfilment(order, new_status):
    """Admin status change on a paid order. Returns True if this call cancelled it. Caller commits."""
    old = order.order_status
    if new_status == old:
        return False
    if old == "cancelled":
        raise OrderError("A cancelled order can't be reopened. Ask the customer to order again.")
    if old == "needs_review" and new_status != "cancelled":
        raise OrderError("This order has no stock behind it. Refund the customer, then set it to Cancelled.")
    if new_status != "cancelled":
        order.order_status = new_status
        return False
    if not _update_where(Order, {"order_status": "cancelled"}, Order.id == order.id, Order.order_status == old):
        raise OrderError("This order changed while you were editing it. Please check it again.")
    if old != "needs_review":
        _release_stock(order)
    for item in order.items:  # a cancelled balance payment is owed again
        if item.kind == "balance" and item.commission_id:
            c = db.session.get(CommissionRequest, item.commission_id)
            if c is not None and c.balance_order_id == order.id:
                c.balance_paid, c.balance_order_id = False, None
    return True
