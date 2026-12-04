import logging
import os
from datetime import timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

from flask import Flask, jsonify, render_template, request, url_for

from config import Config
from .extensions import csrf, db, login_manager, migrate
from .web import wants_json


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)
    if app.config.get("SECRET_KEY") == "dev-only-insecure-key" and not app.config.get("TESTING"):
        if os.environ.get("FLASK_ENV") == "production":
            raise RuntimeError("SECRET_KEY must be set (in .env, or as a server environment property) when FLASK_ENV=production.")
        app.logger.warning("SECRET_KEY is not set; using an insecure development key.")
    if app.config.get("TRUST_PROXY"):
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    Path(app.config["PRIVATE_UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)

    _configure_logging(app)

    from . import models  # noqa: F401  (register models for migrations)
    from .routes.main import bp as main_bp
    from .routes.shop import bp as shop_bp
    from .routes.journal import bp as journal_bp
    from .routes.auth import bp as auth_bp
    from .routes.cart import bp as cart_bp
    from .routes.custom import bp as custom_bp
    from .routes.account import bp as account_bp
    from .routes.admin import bp as admin_bp
    from .routes.checkout import bp as checkout_bp, webhooks as webhooks_bp
    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(cart_bp)
    app.register_blueprint(custom_bp)
    app.register_blueprint(account_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(checkout_bp)
    app.register_blueprint(webhooks_bp)
    app.register_blueprint(shop_bp)
    app.register_blueprint(journal_bp)

    @app.before_request
    def _expire_unpaid_reservations():
        if request.endpoint and request.endpoint.split(".")[0] in ("shop", "cart", "checkout"):
            from .services import orders
            try:
                orders.expire_stale()
            except Exception:
                db.session.rollback()
                app.logger.exception("expire_stale failed")

    @app.after_request
    def _security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        resp.headers.setdefault("Content-Security-Policy",
                                "frame-ancestors 'self'; base-uri 'self'; form-action 'self'; object-src 'none'")
        if request.is_secure:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.endpoint and request.endpoint.split(".")[0] in ("account", "checkout", "cart", "admin", "auth"):
            resp.headers["Cache-Control"] = "no-store"  # personal pages must not sit in shared caches
        return resp

    _register_template_helpers(app)
    _register_error_handlers(app)

    from .cli import register_cli
    register_cli(app)
    return app


def _configure_logging(app):
    if app.testing:
        return
    if app.config["LOG_TO_STDOUT"]:
        handler = logging.StreamHandler()
    else:
        logs = Path(__file__).resolve().parent.parent / "logs"  # not wherever the server was started from
        logs.mkdir(exist_ok=True)
        handler = RotatingFileHandler(logs / "app.log", maxBytes=1_000_000, backupCount=3)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.setLevel(logging.INFO)
    app.logger.addHandler(handler)
    app.logger.setLevel(logging.INFO)


NAV_ITEMS = [
    ("Home", "main.home"),
    ("Shop art", "shop.index"),
    ("Services", "main.services"),
    ("Portfolio", "main.portfolio"),
    ("Journal", "journal.index"),
    ("About Ram", "main.about"),
]


def _register_template_helpers(app):
    from .services.art import art_url, ram_photo_url
    from .services.cart import cart_count
    from .services import wishlist

    def link(endpoint, **values):
        """url_for under a shorter name for templates. A wrong endpoint raises, so tests catch it."""
        return url_for(endpoint, **values)

    def inr(value):
        try:
            return "₹{:,.0f}".format(float(value))
        except (TypeError, ValueError):
            return "₹[PRICE]"

    app.jinja_env.filters["inr"] = inr

    def local(value):
        """Stored times are UTC; show them in the studio's time zone."""
        return value + timedelta(minutes=app.config["DISPLAY_UTC_OFFSET_MINUTES"]) if value else value

    app.jinja_env.filters["local"] = local

    @app.context_processor
    def inject_globals():
        digits = "".join(ch for ch in app.config["CONTACT_WHATSAPP"] if ch.isdigit())
        return {
            "NAV_ITEMS": NAV_ITEMS,
            "whatsapp_url": f"https://wa.me/{digits}" if digits else None,
            "ask_url": f"https://wa.me/{digits}" if digits else url_for("main.about") + "#contact",
            "link": link,
            "art_url": art_url,
            "ram_photo_url": ram_photo_url,
            # the admin panel shows neither, so don't query for them there
            "cart_count": 0 if request.blueprint == "admin" else cart_count(),
            "wishlist_ids": set() if request.blueprint == "admin" else wishlist.ids(),
            "ticker_items": [
                f"Customise a painting · {app.config['CUSTOM_SLOTS_THIS_MONTH']} slots this month",
                f"Free insured shipping over ₹{app.config['FREE_SHIPPING_THRESHOLD']:,}",
                "Certificate with every original",
            ],
            "current_endpoint": request.endpoint or "",
        }


def _error_response(app, code, message):
    if wants_json():
        return jsonify(error=message), code
    try:
        return render_template("error.html", code=code, message=message), code
    except Exception:  # e.g. the database is down and the page header can't be built
        app.logger.exception("Could not render the error page")
        return f"<!doctype html><title>{code}</title><h1>{code}</h1><p>Please try again shortly.</p>", code


def _register_error_handlers(app):
    from flask_wtf.csrf import CSRFError

    pages = {
        403: "You don't have access to that page.",
        404: "We couldn't find that page.",
        405: "That action isn't available here.",
        429: "Too many attempts. Please wait a few minutes and try again.",
        413: "Those files are too large. Images up to 6 MB, video up to 30 MB, 40 MB per upload.",
    }
    for status, text in pages.items():
        app.register_error_handler(status, lambda _e, c=status, m=text: _error_response(app, c, m))

    @app.errorhandler(OverflowError)
    def number_too_big(_e):  # an id or number in the address too large for the database
        db.session.rollback()
        return _error_response(app, 404, pages[404])

    @app.errorhandler(CSRFError)
    def csrf_failed(_e):
        return _error_response(app, 400, "Your session expired. Please go back, refresh the page and try again.")

    @app.errorhandler(500)
    def server_error(_e):
        try:
            db.session.rollback()
        except Exception:
            app.logger.exception("Rollback failed")
        return _error_response(app, 500, "Something went wrong on our side.")
