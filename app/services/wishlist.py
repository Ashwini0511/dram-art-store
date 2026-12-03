"""Wishlist: stored in the session for guests, in the database for logged-in users."""
from flask import session
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import Painting, WishlistItem


def ids():
    if current_user.is_authenticated:
        return {w.painting_id for w in WishlistItem.query.filter_by(user_id=current_user.id)}
    return set(session.get("wishlist", []))


def toggle(painting_id):
    """Add or remove. Returns True if the painting is now saved."""
    if db.session.get(Painting, painting_id) is None:
        raise LookupError("painting not found")
    if current_user.is_authenticated:
        row = WishlistItem.query.filter_by(user_id=current_user.id, painting_id=painting_id).first()
        if row:
            db.session.delete(row)
            db.session.commit()
            return False
        db.session.add(WishlistItem(user_id=current_user.id, painting_id=painting_id))
        try:
            db.session.commit()
        except IntegrityError:  # two quick clicks: it is saved already
            db.session.rollback()
        return True
    saved = list(session.get("wishlist", []))
    if painting_id in saved:
        saved.remove(painting_id)
        now_saved = False
    else:
        saved.append(painting_id)
        now_saved = True
    session["wishlist"] = saved
    return now_saved


def merge_session_into_user(user):
    """Called on login (Phase D): move guest wishlist entries into the account."""
    existing = {w.painting_id for w in WishlistItem.query.filter_by(user_id=user.id)}
    for pid in session.pop("wishlist", []):
        if pid not in existing and db.session.get(Painting, pid):
            db.session.add(WishlistItem(user_id=user.id, painting_id=pid))
    db.session.commit()


def paintings():
    wanted = ids()
    if not wanted:
        return []
    return Painting.query.filter(Painting.id.in_(wanted), Painting.is_published.is_(True)) \
        .order_by(Painting.created_at.desc()).all()
