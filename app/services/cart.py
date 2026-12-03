"""Cart: session-based for guests, database-backed for logged-in users.

A cart "line" is either a painting (qty + frame) or a draft custom commission (token only).
Availability is re-checked every time lines are built, so an unavailable painting can never reach checkout.
"""
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from flask import session
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import CartItem, CommissionRequest, Coupon, Painting
from . import commissions

FRAMES = ("none", "black", "teak")
MAX_QTY = 10


@dataclass
class Line:
    key: str
    kind: str  # painting | commission
    qty: int
    unit_price: Decimal
    painting: Optional[Painting] = None
    commission: Optional[CommissionRequest] = None
    frame: str = "none"
    issue: Optional[str] = None  # human-readable reason this line can't be bought

    @property
    def total(self):
        return self.unit_price * self.qty

    @property
    def title(self):
        if self.kind == "painting":
            return self.painting.title
        return self.commission.idea[:40].strip().rstrip(".,") or "Custom painting"

    @property
    def subtitle(self):
        if self.kind == "commission":
            return "Custom painting · token now"
        p = self.painting
        bits = [p.listing_type.replace("_", " ").capitalize(), p.dimensions or p.medium]
        if self.frame != "none":
            bits.append(f"{self.frame} frame")
        else:
            bits.append("no frame" if p.medium != "Digital" else "digital file")
        return " · ".join(b for b in bits if b)


def _clamp_qty(painting, qty):
    qty = max(1, min(int(qty), MAX_QTY))
    return min(qty, max(painting.stock_quantity, 1))


def check_available(painting, qty):
    """Return an error string if this painting can't be bought in this quantity."""
    if not painting.is_published:
        return "This painting is no longer available."
    if painting.listing_type == "made_to_order":
        return "This piece is made to order. Use Customise to commission it."
    if painting.stock_quantity <= 0:
        return "Sorry, this painting has been sold."
    if qty > painting.stock_quantity:
        return f"Only {painting.stock_quantity} available."
    return None


# ---------------------------------------------------------------- storage
def _session_items():
    return session.get("cart", [])


def _save_session(items):
    session["cart"] = items
    session.modified = True


def add(painting_id, qty=1, frame="none"):
    """Add a painting. Returns (ok, message)."""
    painting = db.session.get(Painting, painting_id)
    if painting is None:
        return False, "That painting doesn't exist."
    frame = frame if frame in FRAMES else "none"
    if painting.medium == "Digital":
        frame = "none"
    existing = 0
    if current_user.is_authenticated:
        row = CartItem.query.filter_by(user_id=current_user.id, painting_id=painting.id, frame=frame).first()
        existing = row.quantity if row else 0
    else:
        existing = sum(i["qty"] for i in _session_items() if i["pid"] == painting.id and i["frame"] == frame)
    qty = max(1, min(int(qty), MAX_QTY))
    problem = check_available(painting, existing + qty)
    if problem:
        return False, problem
    if current_user.is_authenticated:
        if row:
            row.quantity = existing + qty
        else:
            db.session.add(CartItem(user_id=current_user.id, painting_id=painting.id,
                                    quantity=qty, frame=frame))
        try:
            db.session.commit()
        except IntegrityError:  # two quick clicks: the line is there already
            db.session.rollback()
    else:
        items = _session_items()
        for i in items:
            if i["pid"] == painting.id and i["frame"] == frame:
                i["qty"] += qty
                break
        else:
            items.append({"pid": painting.id, "qty": qty, "frame": frame})
        _save_session(items)
    return True, f"{painting.title} added to your bag."


def set_qty(key, qty):
    qty = int(qty)
    if qty <= 0:
        return remove(key)
    if key.startswith("c"):
        return True  # commissions have no quantity
    pid, frame = _parse_key(key)
    painting = db.session.get(Painting, pid)
    if painting is None:
        return remove(key)
    qty = min(qty, MAX_QTY)
    if current_user.is_authenticated:
        row = CartItem.query.filter_by(user_id=current_user.id, painting_id=pid, frame=frame).first()
        if row:
            row.quantity = _clamp_qty(painting, qty)
            db.session.commit()
    else:
        items = _session_items()
        for i in items:
            if i["pid"] == pid and i["frame"] == frame:
                i["qty"] = _clamp_qty(painting, qty)
        _save_session(items)
    return True


def remove(key):
    if key.startswith("c"):
        if current_user.is_authenticated:
            c = db.session.get(CommissionRequest, int(key[1:]))
            if c and c.user_id == current_user.id and c.stage == "draft":
                commissions.discard_draft(c)
        return True
    pid, frame = _parse_key(key)
    if current_user.is_authenticated:
        CartItem.query.filter_by(user_id=current_user.id, painting_id=pid, frame=frame).delete()
        db.session.commit()
    else:
        _save_session([i for i in _session_items() if not (i["pid"] == pid and i["frame"] == frame)])
    return True


def _parse_key(key):
    # "p12:black"
    head, _, frame = key.partition(":")
    return int(head[1:]), (frame if frame in FRAMES else "none")


def merge_session_into_user(user):
    """On login: move guest cart lines into the account cart."""
    for i in session.pop("cart", []):
        painting = db.session.get(Painting, i["pid"])
        if painting is None:
            continue
        row = CartItem.query.filter_by(user_id=user.id, painting_id=painting.id, frame=i["frame"]).first()
        if row:
            row.quantity = min(row.quantity + i["qty"], MAX_QTY)
        else:
            db.session.add(CartItem(user_id=user.id, painting_id=painting.id,
                                    quantity=min(i["qty"], MAX_QTY), frame=i["frame"]))
    db.session.commit()


# ---------------------------------------------------------------- reading
def lines():
    out = []
    if current_user.is_authenticated:
        rows = CartItem.query.filter_by(user_id=current_user.id).order_by(CartItem.id).all()
        raw = [(r.painting, r.quantity, r.frame) for r in rows]
    else:
        items = _session_items()
        found = {p.id: p for p in Painting.query.filter(Painting.id.in_([i["pid"] for i in items]))} if items else {}
        raw = [(found[i["pid"]], i["qty"], i["frame"]) for i in items if i["pid"] in found]
    for painting, qty, frame in raw:
        out.append(Line(key=f"p{painting.id}:{frame}", kind="painting", qty=qty, frame=frame,
                        unit_price=Decimal(painting.price), painting=painting,
                        issue=check_available(painting, qty)))
    if current_user.is_authenticated:
        drafts = CommissionRequest.query.filter_by(user_id=current_user.id, stage="draft", token_paid=False) \
            .order_by(CommissionRequest.id).all()
        for c in drafts:
            out.append(Line(key=f"c{c.id}", kind="commission", qty=1,
                            unit_price=Decimal(c.token_amount or 0), commission=c))
    return out


def cart_count():
    """Number shown on the header's Bag button. Runs on every page, so it asks the database for totals."""
    if not current_user.is_authenticated:
        return sum(i["qty"] for i in _session_items())
    paintings = db.session.query(db.func.coalesce(db.func.sum(CartItem.quantity), 0)) \
        .filter(CartItem.user_id == current_user.id).scalar()
    drafts = CommissionRequest.query.filter_by(user_id=current_user.id, stage="draft", token_paid=False).count()
    return int(paintings) + drafts


# ---------------------------------------------------------------- coupons
def _find_coupon(code):
    return Coupon.query.filter(db.func.lower(Coupon.code) == code.lower(), Coupon.active.is_(True)).first()


def active_coupon():
    code = session.get("coupon")
    if not code:
        return None
    coupon = _find_coupon(code)
    if coupon is None:
        session.pop("coupon", None)
    return coupon


def apply_coupon(code):
    code = (code or "").strip()
    if not code:
        return False, "Enter a coupon code."
    coupon = _find_coupon(code)
    if coupon is None:
        return False, "That code isn't valid."
    session["coupon"] = coupon.code
    return True, f"Coupon {coupon.code} applied."


def remove_coupon():
    session.pop("coupon", None)
