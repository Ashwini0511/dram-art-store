"""Custom-painting lifecycle. Every state change goes through here so the rules live in one place.

draft -> received (token paid) -> brief_confirmed (Ram sets the price) -> sketch (Ram uploads v1..vN;
customer approves or requests a change) -> painting -> final (balance due) -> balance paid -> shipped
"""
from decimal import Decimal

from flask import current_app

from ..extensions import db
from ..models import CommissionMessage, CommissionRequest, OrderItem, SketchVersion
from . import pricing, uploads

STAGES = CommissionRequest.STAGES
STAGE_LABELS = ["Received", "Brief confirmed", "Sketch", "Painting", "Final + ship"]


class CommissionError(ValueError):
    """Customer/admin-safe message explaining why an action isn't allowed right now."""


def stage_index(c):
    return STAGES.index(c.stage) if c.stage in STAGES else -1


def latest_sketch(c):
    return c.sketches[-1] if c.sketches else None


def revisions_left(c):
    used = sum(1 for s in c.sketches if s.status == "changes_requested")
    return max(0, current_app.config["SKETCH_REVISIONS"] - used)


def balance(c):
    return pricing.balance_due(c)


def balance_owed(c):
    """True when the painting is finished and the customer still has to pay."""
    b = balance(c)
    return c.stage == "final" and not c.balance_paid and b is not None and b > 0


def awaiting_customer(c):
    s = latest_sketch(c)
    return (c.stage == "sketch" and s is not None and s.status == "pending") or balance_owed(c)


def headline(c):
    """(script label, big title) for the order page."""
    s = latest_sketch(c)
    if c.stage == "received":
        return "waiting on Ram –", "Ram is reading your brief"
    if c.stage == "brief_confirmed":
        return "waiting on Ram –", "Your brief is confirmed"
    if c.stage == "sketch":
        if s is not None and s.status == "pending":
            return "your turn –", "Your sketch is ready"
        return "waiting on Ram –", "Ram is revising your sketch"
    if c.stage == "painting":
        return "in progress –", "Ram is painting"
    if balance_owed(c):
        return "your turn –", "Your painting is ready"
    order = c.balance_order
    if order is not None and order.order_status == "shipped":
        return "on its way –", "Your painting has shipped"
    if order is not None and order.order_status == "delivered":
        return "delivered –", "Your painting has arrived"
    return "almost there –", "Ram is packing your painting"


def sidebar_status(c):
    script, _ = headline(c)
    return script.replace(" –", "") + " —"


# ---------------------------------------------------------------- customer actions
def discard_draft(c):
    """Customer removes an unpaid custom painting from the bag."""
    if OrderItem.query.filter_by(commission_id=c.id).first():
        c.stage = "discarded"  # an earlier checkout still points at it (and could yet be paid)
        db.session.commit()
        return
    files = [image.path for image in c.images]
    db.session.delete(c)
    db.session.commit()
    for path in files:
        uploads.delete_file(path)


def approve_sketch(c):
    s = latest_sketch(c)
    if c.stage != "sketch" or s is None or s.status != "pending":
        raise CommissionError("There is no sketch waiting for your approval.")
    s.status = "approved"
    c.stage = "painting"
    db.session.commit()


def request_change(c, note):
    s = latest_sketch(c)
    if c.stage != "sketch" or s is None or s.status != "pending":
        raise CommissionError("There is no sketch waiting for your feedback.")
    if revisions_left(c) <= 0:
        raise CommissionError("You've used all included sketch revisions. Message Ram if you still want a change.")
    s.status = "changes_requested"
    db.session.add(CommissionMessage(commission_id=c.id, sender="customer",
                                     body=f"Change requested on sketch v{s.version}: {note.strip()}"))
    db.session.commit()


def post_message(c, sender, body):
    body = (body or "").strip()
    if not body:
        raise CommissionError("Write a message first.")
    if len(body) > 1000:
        raise CommissionError("Messages can be up to 1000 characters.")
    db.session.add(CommissionMessage(commission_id=c.id, sender=sender, body=body))
    db.session.commit()


# ---------------------------------------------------------------- Ram's actions
def confirm_brief(c, price):
    if c.stage != "received":
        raise CommissionError("Only newly received briefs can be confirmed.")
    price = pricing.money(price)
    if price < Decimal(c.token_amount or 0):
        raise CommissionError("The price can't be lower than the token already paid.")
    c.final_price = price
    c.stage = "brief_confirmed"
    db.session.commit()


def add_sketch(c, stored_path, note):
    if c.stage not in ("brief_confirmed", "sketch"):
        raise CommissionError("A sketch can only be added after the brief is confirmed and before painting starts.")
    s = latest_sketch(c)
    if s is not None and s.status == "pending":
        raise CommissionError("The customer hasn't responded to the last sketch yet.")
    version = (s.version + 1) if s else 1
    db.session.add(SketchVersion(commission_id=c.id, version=version, path=stored_path,
                                 note=(note or "").strip() or None, status="pending"))
    c.stage = "sketch"
    db.session.commit()


def mark_final(c):
    if c.stage != "painting":
        raise CommissionError("The painting can be marked ready only after the sketch is approved.")
    c.stage = "final"
    if balance(c) is not None and balance(c) <= 0:
        c.balance_paid = True  # the token already covered everything
    db.session.commit()


def needs_ram(c):
    """What Ram has to do next (admin dashboard hint), or None."""
    if c.stage == "received":
        return "Confirm brief and price"
    if c.stage == "brief_confirmed":
        return "Upload the first sketch"
    if c.stage == "sketch":
        s = latest_sketch(c)
        if s is not None and s.status == "changes_requested":
            return "Upload a revised sketch"
    if c.stage == "painting":
        return "Paint, then mark ready"
    if c.stage == "final" and c.balance_paid:
        o = c.balance_order
        if o is None or o.order_status in ("placed", "processing"):
            return "Ship the painting"
    return None
