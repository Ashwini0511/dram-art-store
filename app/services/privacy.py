"""Privacy tools: erase or anonymise one person's data, newsletter unsubscribe, and clearing out old records.

Nothing here runs by itself. Each action is started by Ram in the admin area or from the command line, and
every one reports what it did. Order and payment records are kept (they may be legally required) unless you
explicitly ask for their personal details to be removed too.
"""
import csv
import io
import secrets
from datetime import timedelta

from flask import current_app, url_for
from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy import func
from werkzeug.security import generate_password_hash

from ..extensions import db
from ..models import (CartItem, CommissionMessage, CommissionRequest, ContactInquiry, NewsletterSubscriber, Order,
                      OrderItem, User, WishlistItem, now)
from . import orders, uploads

IN_PROGRESS_ORDER = ("placed", "processing", "shipped", "needs_review")
REMOVED = "[removed]"


class PrivacyError(ValueError):
    """Raised with a message for Ram when a request can't be carried out."""


def clean_email(value):
    return (value or "").strip().lower()


# ---------------------------------------------------------------- newsletter
def _serializer():
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt="newsletter-unsubscribe")


def unsubscribe_token(email):
    return _serializer().dumps(clean_email(email))


def email_from_token(token):
    try:
        return clean_email(_serializer().loads(token))
    except BadSignature:
        return None


def unsubscribe_url(email):
    return url_for("main.unsubscribe_link", token=unsubscribe_token(email), _external=True)


def unsubscribe(email):
    """Remove a subscriber. Returns True if there was one."""
    removed = NewsletterSubscriber.query.filter(func.lower(NewsletterSubscriber.email) == clean_email(email)).delete(
        synchronize_session=False)
    db.session.commit()
    return bool(removed)


def _csv_safe(value):
    """Stop a spreadsheet treating an address that starts with = + - @ as a formula."""
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def subscribers_csv():
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["email", "subscribed_on", "unsubscribe_link"])
    for s in NewsletterSubscriber.query.order_by(NewsletterSubscriber.created_at):
        writer.writerow([_csv_safe(s.email), f"{s.created_at:%Y-%m-%d}", unsubscribe_url(s.email)])
    return out.getvalue()


# ---------------------------------------------------------------- one person
def _enquiries(email, phone=None):
    q = ContactInquiry.query.filter(func.lower(ContactInquiry.email) == email)
    if phone:
        q = ContactInquiry.query.filter(db.or_(func.lower(ContactInquiry.email) == email, ContactInquiry.phone == phone))
    return q


def summary(email):
    """What the site holds about this email address."""
    email = clean_email(email)
    user = User.query.filter(func.lower(User.email) == email).first()
    info = {"email": email, "user": user, "paid_orders": 0, "unpaid_orders": 0, "commissions": 0, "drafts": 0,
            "in_progress": [], "enquiries": _enquiries(email, user.phone if user else None).count(),
            "subscribed": NewsletterSubscriber.query.filter(func.lower(NewsletterSubscriber.email) == email).count()}
    if user:
        info["paid_orders"] = Order.query.filter_by(user_id=user.id, payment_status="paid").count()
        info["unpaid_orders"] = Order.query.filter(Order.user_id == user.id, Order.payment_status != "paid").count()
        mine = CommissionRequest.query.filter_by(user_id=user.id)
        info["commissions"] = mine.filter(CommissionRequest.stage.notin_(CommissionRequest.HIDDEN_STAGES)).count()
        info["drafts"] = mine.filter(CommissionRequest.stage.in_(CommissionRequest.HIDDEN_STAGES)).count()
        info["in_progress"] = _in_progress(user)
    info["keeps_records"] = bool(info["paid_orders"] or info["commissions"])
    return info


def _in_progress(user):
    reasons = []
    for o in Order.query.filter_by(user_id=user.id, payment_status="paid"):
        if o.order_status in IN_PROGRESS_ORDER:
            reasons.append(f"order {o.order_number} is still {o.order_status.replace('_', ' ')}")
    for c in CommissionRequest.query.filter_by(user_id=user.id):
        if c.stage in ("received", "brief_confirmed", "sketch", "painting") or (c.stage == "final" and not c.balance_paid):
            reasons.append(f"custom painting #{c.id} is not finished and paid")
    return reasons


def erase_person(email, include_orders=False, force=False):
    """Delete this person's data, or anonymise it where order records must be kept. Returns a list of what was done."""
    email = clean_email(email)
    user = User.query.filter(func.lower(User.email) == email).first()
    done, files = [], []
    if user is not None:
        if user.is_admin:
            raise PrivacyError("That is an administrator account. Change its role first; it was not touched.")
        blockers = _in_progress(user)
        if blockers and not force:
            raise PrivacyError("Not done, because " + "; ".join(blockers) + ". Finish those first, or tick "
                               "'even if something is in progress'.")
        phone = user.phone
        orders.release_pending(user, "account erased")
        removed = CartItem.query.filter_by(user_id=user.id).delete() + WishlistItem.query.filter_by(user_id=user.id).delete()
        done.append(f"removed {removed} saved bag / wishlist items")

        mine = CommissionRequest.query.filter_by(user_id=user.id).all()
        paid_order = Order.query.filter_by(user_id=user.id, payment_status="paid").first() is not None
        real = [c for c in mine if c.stage not in CommissionRequest.HIDDEN_STAGES]

        # unpaid and cancelled checkouts hold nothing worth keeping
        for o in Order.query.filter(Order.user_id == user.id, Order.payment_status != "paid").all():
            db.session.delete(o)
        db.session.flush()
        for c in mine:
            if c.stage in CommissionRequest.HIDDEN_STAGES and not OrderItem.query.filter_by(commission_id=c.id).first():
                files += [i.path for i in c.images] + [s.path for s in c.sketches if s.path]
                db.session.delete(c)
        for c in real:  # keep the job's dates and prices, lose everything that describes the person
            files += [i.path for i in c.images] + [s.path for s in c.sketches if s.path]
            for image in list(c.images):
                db.session.delete(image)
            for sketch in c.sketches:
                sketch.path, sketch.note = None, None
            c.idea, c.whatsapp = REMOVED, None
            CommissionMessage.query.filter_by(commission_id=c.id).update({"body": REMOVED})
        if real:
            done.append(f"cleared the details and photos of {len(real)} custom painting(s)")

        if paid_order or real:
            user.name, user.email, user.phone = "Deleted customer", f"deleted-{user.id}@anonymised.invalid", None
            user.password_hash = generate_password_hash(secrets.token_urlsafe(32))  # nobody can sign in again
            done.append("anonymised the account (it can no longer sign in)")
            if include_orders:
                n = Order.query.filter_by(user_id=user.id).update(
                    {"contact_email": None, "contact_phone": None, "shipping_address": None, "pin_code": None})
                done.append(f"removed contact and delivery details from {n} order record(s)")
            else:
                done.append("kept the contact and delivery details on order records (they may be legally required)")
        else:
            db.session.delete(user)
            done.append("deleted the account completely")
    else:
        phone = None
        done.append("no account with that email")

    n = _enquiries(email, phone).delete(synchronize_session=False)
    if n:
        done.append(f"deleted {n} contact enquiry message(s)")
    n = NewsletterSubscriber.query.filter(func.lower(NewsletterSubscriber.email) == email).delete(synchronize_session=False)
    if n:
        done.append("removed from the newsletter")
    db.session.commit()
    for path in filter(None, files):
        uploads.delete_file(path)
    current_app.logger.info("Privacy erasure completed for user id %s", user.id if user is not None else "none")
    return done


# ---------------------------------------------------------------- old records
def _cutoff(days):
    return now() - timedelta(days=days)


def old_enquiries(days=None):
    return ContactInquiry.query.filter(ContactInquiry.created_at < _cutoff(days or current_app.config["ENQUIRY_RETENTION_DAYS"]))


def delete_old_enquiries(days=None, apply=True):
    q = old_enquiries(days)
    count = q.count()
    if apply and count:
        q.delete(synchronize_session=False)
        db.session.commit()
    return count


def old_orders(days=None):
    return Order.query.filter(Order.created_at < _cutoff(days or current_app.config["ORDER_RETENTION_DAYS"]),
                              db.or_(Order.contact_email.isnot(None), Order.contact_phone.isnot(None),
                                     Order.shipping_address.isnot(None), Order.pin_code.isnot(None)))


def anonymise_old_orders(days=None, apply=True):
    """Remove contact and delivery details from orders past the retention period (amounts and items stay)."""
    q = old_orders(days)
    count = q.count()
    if apply and count:
        q.update({"contact_email": None, "contact_phone": None, "shipping_address": None, "pin_code": None},
                 synchronize_session=False)
        db.session.commit()
    return count
