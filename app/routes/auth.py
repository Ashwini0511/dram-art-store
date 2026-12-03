from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db
from ..forms import LoginForm, RegisterForm
from ..models import User
from ..services import cart, throttle, wishlist
from ..web import safe_next

bp = Blueprint("auth", __name__)

# Verified against when the email is unknown, so response time doesn't reveal which emails exist.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def _after_login(user):
    cart.merge_session_into_user(user)
    wishlist.merge_session_into_user(user)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(safe_next(request.args.get("next")))
    form = LoginForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if throttle.is_blocked(email, request.remote_addr):
            flash("Too many failed attempts. Please wait a few minutes and try again.", "error")
            return render_template("auth/login.html", form=form, next_url=request.args.get("next", "")), 429
        user = User.query.filter_by(email=email).first()
        ok = check_password_hash(user.password_hash if user else _DUMMY_HASH, form.password.data)
        if user and ok:
            throttle.reset(email, request.remote_addr)
            login_user(user)
            _after_login(user)
            return redirect(safe_next(request.args.get("next"), "admin.dashboard" if user.is_admin else "main.home"))
        throttle.record_failure(email, request.remote_addr)
        flash("That email and password don't match.", "error")
    return render_template("auth/login.html", form=form, next_url=request.args.get("next", ""))


@bp.route("/register", methods=["GET", "POST"])
@throttle.limit_posts("register", 10, 60)
def register():
    if current_user.is_authenticated:
        return redirect(url_for("main.home"))
    form = RegisterForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        user = User(name=form.name.data.strip(), email=email, phone=(form.phone.data or "").strip() or None)
        user.set_password(form.password.data)
        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:  # the email column is unique
            db.session.rollback()
            flash("An account with that email already exists. Try logging in.", "error")
        else:
            login_user(user)
            _after_login(user)
            flash(f"Welcome, {user.name.split()[0]}!", "success")
            return redirect(safe_next(request.args.get("next")))
    return render_template("auth/register.html", form=form, next_url=request.args.get("next", ""))


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    session.clear()  # nothing (coupon, bag) is left for the next person on a shared computer
    flash("You're logged out.", "info")
    return redirect(url_for("main.home"))
