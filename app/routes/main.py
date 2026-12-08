from flask import (Blueprint, Response, abort, current_app, flash, redirect, render_template,
                   request, send_from_directory, url_for)
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..forms import ContactForm, NewsletterForm
from ..models import (FAQ, ContactInquiry, JournalPost, NewsletterSubscriber, Painting,
                      PortfolioItem, Service, Testimonial)
from ..services import privacy as privacy_tools
from ..services import throttle
from ..services.art import PALETTES, placeholder_svg
from ..web import flash_errors, local_path

bp = Blueprint("main", __name__)


@bp.route("/")
def home():
    services = Service.query.order_by(Service.sort).all()
    featured = (Painting.query.filter_by(is_featured=True, is_published=True)
                .order_by(Painting.created_at.desc()).limit(4).all())
    testimonials = Testimonial.query.order_by(Testimonial.sort).limit(3).all()
    total_paintings = Painting.query.filter_by(is_published=True).count()
    # The large artwork: the newest featured painting that has a photo (placeholder until there is one)
    hero_art = (Painting.query.filter(Painting.is_featured.is_(True), Painting.is_published.is_(True),
                                      Painting.image.isnot(None))
                .order_by(Painting.created_at.desc()).first())
    return render_template("main/home.html", services=services, featured=featured, hero_art=hero_art,
                           total_paintings=total_paintings,
                           testimonials=testimonials, hero_painting=featured[0] if featured else None)


@bp.route("/services")
def services():
    services = Service.query.order_by(Service.sort).all()
    faqs = FAQ.query.order_by(FAQ.sort).all()
    return render_template("main/services.html", services=services, faqs=faqs)


PORTFOLIO_CATEGORIES = ["Painting", "Digital", "Sketch", "Concept art"]


@bp.route("/portfolio")
def portfolio():
    category = request.args.get("category")
    category = category if category in PORTFOLIO_CATEGORIES else None
    q = PortfolioItem.query.order_by(PortfolioItem.sort)
    if category:
        q = q.filter_by(category=category)
    items = q.all()
    columns = [[i for i in items if (i.col or 1) == c] for c in (1, 2, 3)]
    return render_template("main/portfolio.html", columns=columns, category=category,
                           has_items=bool(items))


POLICIES = {
    "shipping": ("Shipping & returns", "shipping",
                 ["[Shipping coverage, courier partner and delivery times: to be supplied by Ram.]",
                  "[Insurance and packaging: every original ships insured and padded.]",
                  "[Returns: the product page promises 7-day returns; describe the conditions here.]"]),
    "customisation-terms": ("Customisation terms", "custom_terms",
                            ["[How the token works: it books Ram's time and is refunded if he cannot take the brief.]",
                             "[Revisions: the included sketch revisions, and what extra changes cost.]",
                             "[Ownership and usage rights for custom and digital paintings.]",
                             "[Timelines, delays and cancellation.]"]),
    "gift-cards": ("Gift cards", "gift_cards",
                   ["Gift cards are available on request. Message Ram and he will send you a code that works at checkout.",
                    "[Gift card values and validity: to be supplied by Ram.]"]),
}


def _policy_view(slug):
    title, _endpoint, paragraphs = POLICIES[slug]
    return render_template("main/policy.html", title=title, paragraphs=paragraphs)


@bp.route("/shipping", endpoint="shipping")
def shipping():
    return _policy_view("shipping")


@bp.route("/customisation-terms", endpoint="custom_terms")
def custom_terms():
    return _policy_view("customisation-terms")


@bp.route("/privacy", endpoint="privacy")
def privacy():
    return render_template("main/privacy.html")


@bp.route("/gift-cards", endpoint="gift_cards")
def gift_cards():
    return _policy_view("gift-cards")


CONTACT_TOPICS = {"concept": "Concept art quote"}


@bp.route("/about")
def about():
    return render_template("main/about.html", draft={}, errors={},
                           subject=CONTACT_TOPICS.get(request.args.get("topic"), ""))


@bp.route("/art/<mood>.svg")
def placeholder_art(mood):
    if mood not in PALETTES:
        abort(404)
    svg = placeholder_svg(mood, request.args.get("label", "Artwork"), request.args.get("ratio", "4x5"))
    return Response(svg, mimetype="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"})


@bp.route("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(current_app.config["UPLOAD_FOLDER"], filename)


def _back(fallback="main.home", anchor=""):
    """Redirect to the page the form was on, but never to another site."""
    return redirect((local_path(request.referrer) or url_for(fallback)) + anchor)


@bp.route("/newsletter", methods=["POST"])
@throttle.limit_posts("newsletter", 10, 10)
def newsletter():
    form = NewsletterForm()
    if not form.validate_on_submit():
        flash("Please enter a valid email address.", "error")
        return _back()
    email = form.email.data.strip().lower()
    try:
        db.session.add(NewsletterSubscriber(email=email))
        db.session.commit()
        flash("You're on the list. Thank you!", "success")
    except IntegrityError:
        db.session.rollback()
        flash("You're already subscribed.", "info")
    return _back()


@bp.route("/newsletter/unsubscribe", methods=["GET", "POST"], endpoint="unsubscribe")
@throttle.limit_posts("unsubscribe", 10, 10)
def unsubscribe_page():
    """Anyone can ask to be removed by typing their address (the page never says whether it was on the list)."""
    if request.method == "POST":
        form = NewsletterForm()
        if not form.validate_on_submit():
            flash("Please enter a valid email address.", "error")
            return render_template("main/unsubscribe.html", email=None, done=None, bad_link=False), 400
        email = privacy_tools.clean_email(form.email.data)
        privacy_tools.unsubscribe(email)
        return render_template("main/unsubscribe.html", email=None, done=email, bad_link=False)
    return render_template("main/unsubscribe.html", email=None, done=None, bad_link=False)


@bp.route("/newsletter/unsubscribe/<token>", methods=["GET", "POST"], endpoint="unsubscribe_link")
@throttle.limit_posts("unsubscribe", 10, 10)
def unsubscribe_from_link(token):
    """The personal link in a newsletter. Opening it only asks; the button confirms (mail scanners open links)."""
    email = privacy_tools.email_from_token(token)
    if email is None:
        return render_template("main/unsubscribe.html", email=None, done=None, bad_link=True), 400
    if request.method == "POST":
        privacy_tools.unsubscribe(email)
        return render_template("main/unsubscribe.html", email=None, done=email, bad_link=False)
    return render_template("main/unsubscribe.html", email=email, done=None, bad_link=False)


@bp.route("/contact", methods=["POST"])
@throttle.limit_posts("contact", 6, 10)
def contact():
    form = ContactForm()
    if not form.validate_on_submit():
        flash_errors(form)
        # Show the form again with what they typed, so nothing has to be written twice
        return render_template("main/about.html", draft=request.form, errors=form.errors,
                               subject=request.form.get("subject", "")[:200]), 400
    value = form.email.data.strip()
    is_email = "@" in value
    db.session.add(ContactInquiry(
        name=form.name.data.strip(), email=value.lower() if is_email else None,
        phone=None if is_email else value, subject=(form.subject.data or "").strip() or None,
        message=form.message.data.strip()))
    db.session.commit()
    current_app.logger.info("New contact inquiry saved")
    flash("Thanks, Ram will get back to you soon.", "success")
    return _back("main.about", "#contact")
