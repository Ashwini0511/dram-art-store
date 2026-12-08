"""Admin panel. EVERY route is protected by the blueprint-level guard below, so a new page can't
accidentally be left open."""
import re
from datetime import timedelta

from flask import (Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request, url_for)
from flask_login import current_user
from sqlalchemy import func
from sqlalchemy.orm import joinedload, selectinload

from ..extensions import db, login_manager
from ..forms import (CategoryForm, ConfirmBriefForm, CouponForm, MessageForm, OrderUpdateForm,
                     PaintingForm, SketchNoteForm)
from ..models import (CartItem, Category, CommissionRequest, ContactInquiry, Coupon, Order, OrderItem,
                      NewsletterSubscriber, Painting, PaintingImage, WishlistItem, now)
from ..services import commissions as cs
from ..services import orders as order_svc
from ..services import privacy as privacy_svc
from ..services import uploads
from ..web import flash_errors

bp = Blueprint("admin", __name__, url_prefix="/admin")
PER_PAGE = 20


@bp.before_request
def guard():
    if not current_user.is_authenticated:
        return login_manager.unauthorized()
    if not current_user.is_admin:
        abort(403)


@bp.app_context_processor
def admin_counts():
    if not request.blueprint == "admin":
        return {}
    return {
        "new_inquiries": ContactInquiry.query.filter_by(handled=False).count(),
        "commission_todo": sum(1 for c in _active_commissions() if cs.needs_ram(c)),
    }


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "item"


def unique_slug(model, base, exclude_id=None):
    slug, n = base, 2
    while True:
        q = model.query.filter_by(slug=slug)
        if exclude_id:
            q = q.filter(model.id != exclude_id)
        if q.first() is None:
            return slug
        slug, n = f"{base}-{n}", n + 1


def _active_commissions():
    """Loaded once per page (the nav badge and the page body both need them), without a query per row."""
    if "active_commissions" not in g or g.active_commissions[0] is not request._get_current_object():
        C = CommissionRequest
        rows = C.query.filter(C.stage.notin_(C.HIDDEN_STAGES)).options(
            selectinload(C.sketches), joinedload(C.user), joinedload(C.service), joinedload(C.balance_order)
        ).order_by(C.created_at.desc()).all()
        g.active_commissions = (request._get_current_object(), rows)
    return g.active_commissions[1]


def _page():
    return min(max(request.args.get("page", 1, type=int), 1), 10000)


# ---------------------------------------------------------------- dashboard
@bp.route("/")
def dashboard():
    paid = Order.query.filter_by(payment_status="paid")
    offset = timedelta(minutes=current_app.config["DISPLAY_UTC_OFFSET_MINUTES"])
    today = (now() + offset).replace(hour=0, minute=0, second=0, microsecond=0) - offset  # local midnight, in UTC
    stats = {
        "orders": paid.count(),
        "orders_today": paid.filter(Order.created_at >= today).count(),
        "revenue": db.session.query(func.coalesce(func.sum(Order.total_amount), 0))
        .filter(Order.payment_status == "paid", Order.order_status != "cancelled").scalar(),
        "to_ship": paid.filter(Order.order_status.in_(["placed", "processing"])).count(),
        "needs_review": paid.filter_by(order_status="needs_review").count(),
        "paintings": Painting.query.count(),
        "available": Painting.query.filter(Painting.is_published.is_(True), Painting.listing_type != "made_to_order",
                                           Painting.stock_quantity > 0).count(),
        "sold": Painting.query.filter(Painting.listing_type == "original", Painting.stock_quantity == 0).count(),
        "inquiries": ContactInquiry.query.filter_by(handled=False).count(),
    }
    todo = [(c, cs.needs_ram(c)) for c in _active_commissions() if cs.needs_ram(c)]
    recent = paid.options(joinedload(Order.user)).order_by(Order.created_at.desc()).limit(8).all()
    low = Painting.query.filter(Painting.listing_type == "original", Painting.stock_quantity == 0,
                                Painting.is_published.is_(True)).limit(6).all()
    return render_template("admin/dashboard.html", stats=stats, todo=todo, recent=recent, low=low)


# ---------------------------------------------------------------- paintings
@bp.route("/paintings")
def paintings():
    q = Painting.query
    term = (request.args.get("q") or "").strip()[:80]
    if term:
        q = q.filter(Painting.title.ilike(f"%{term}%"))
    kind = request.args.get("type")
    if kind in ("original", "made_to_order", "digital"):
        q = q.filter_by(listing_type=kind)
    pagination = db.paginate(q.options(joinedload(Painting.category))
                             .order_by(Painting.created_at.desc(), Painting.id), page=_page(),
                             per_page=PER_PAGE, error_out=False)
    return render_template("admin/paintings.html", pagination=pagination, term=term, kind=kind)


def _form_for(painting=None):
    form = PaintingForm(obj=painting)
    form.category_id.choices = [(0, "— none —")] + [(c.id, c.name) for c in Category.query.order_by(Category.name)]
    if painting is not None and request.method == "GET":
        form.category_id.data = painting.category_id or 0
    return form


def _apply(form, painting):
    cat = form.category_id.data or None
    painting.title = form.title.data.strip()
    painting.description = form.description.data or None
    painting.story = form.story.data or None
    painting.price = form.price.data
    painting.category_id = cat
    painting.medium = form.medium.data.strip()
    painting.material = form.material.data or None
    painting.dimensions = form.dimensions.data or None
    painting.size_bucket = form.size_bucket.data or None
    painting.colour_mood = form.colour_mood.data or None
    painting.subject = form.subject.data or None
    painting.listing_type = form.listing_type.data
    painting.badge = form.badge.data or None
    painting.stock_quantity = form.stock_quantity.data
    painting.is_featured = form.is_featured.data
    painting.is_published = form.is_published.data


def _save(painting, form):
    """Validate + store any uploaded files, then persist. Returns True on success."""
    saved, obsolete = [], []  # new files (removed again on failure) / replaced files (removed on success)

    def store(upload, video=False):
        path = uploads.save_video(upload) if video else uploads.save_image(upload, "paintings", private=False)
        saved.append(path)
        return path

    try:
        main = request.files.get("image")
        gallery = [f for f in request.files.getlist("gallery") if f and f.filename]
        video = request.files.get("video")
        video = video if video and video.filename else None
        remove = {int(v) for v in request.form.getlist("remove_media") if v.isdigit()}
        kept = [m for m in painting.images if m.id not in remove and not (video and m.is_video)]
        limit = current_app.config["MAX_GALLERY_IMAGES"]
        if sum(not m.is_video for m in kept) + len(gallery) > limit:
            raise uploads.UploadError(f"A painting can have up to {limit} gallery images.")

        new_image = store(main) if main and main.filename else None
        new_media = [(store(f), False) for f in gallery]
        if video:
            new_media.append((store(video, video=True), True))

        slug = unique_slug(Painting, form.slug.data or slugify(form.title.data), painting.id)
        _apply(form, painting)
        painting.slug = slug
        if new_image:
            if painting.image:
                obsolete.append(painting.image)
            painting.image = new_image
        for media in [m for m in painting.images if m not in kept]:
            obsolete.append(media.path)
            painting.images.remove(media)
        order = max([m.sort for m in kept], default=0)
        for offset, (path, is_video) in enumerate(new_media, 1):
            painting.images.append(PaintingImage(path=path, is_video=is_video, sort=order + offset))
        db.session.add(painting)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        for path in saved:
            uploads.delete_file(path, private=False)
        if isinstance(exc, uploads.UploadError):
            flash(str(exc), "error")
        else:
            current_app.logger.exception("Saving painting failed")
            flash("Couldn't save the painting. Please try again.", "error")
        return False
    for path in obsolete:
        if path:
            uploads.delete_file(path, private=False)
    return True


@bp.route("/paintings/new", methods=["GET", "POST"])
def painting_new():
    form = _form_for()
    if form.validate_on_submit():
        if _save(Painting(), form):
            flash("Painting added.", "success")
            return redirect(url_for("admin.paintings"))
    return render_template("admin/painting_form.html", form=form, painting=None)


@bp.route("/paintings/<int:painting_id>", methods=["GET", "POST"])
def painting_edit(painting_id):
    painting = db.session.get(Painting, painting_id) or abort(404)
    form = _form_for(painting)
    if form.validate_on_submit():
        if _save(painting, form):
            flash("Painting saved.", "success")
            return redirect(url_for("admin.paintings"))
    return render_template("admin/painting_form.html", form=form, painting=painting)


@bp.route("/paintings/<int:painting_id>/delete", methods=["POST"])
def painting_delete(painting_id):
    painting = db.session.get(Painting, painting_id) or abort(404)
    if OrderItem.query.filter_by(painting_id=painting.id).first():
        flash("This painting appears in orders, so it can't be deleted. Unpublish it instead.", "error")
        return redirect(url_for("admin.painting_edit", painting_id=painting.id))
    files = [painting.image] + [m.path for m in painting.images]
    CartItem.query.filter_by(painting_id=painting.id).delete()
    WishlistItem.query.filter_by(painting_id=painting.id).delete()
    db.session.delete(painting)
    db.session.commit()
    for path in filter(None, files):
        uploads.delete_file(path, private=False)
    flash("Painting deleted.", "success")
    return redirect(url_for("admin.paintings"))


# ---------------------------------------------------------------- categories
@bp.route("/categories", methods=["GET", "POST"])
def categories():
    form = CategoryForm()
    if form.validate_on_submit():
        name = form.name.data.strip()
        if Category.query.filter(func.lower(Category.name) == name.lower()).first():
            flash("A category with that name already exists.", "error")
        else:
            cat = Category(name=name, description=form.description.data or None)
            cat.slug = unique_slug(Category, slugify(name))
            _category_image(cat)
            db.session.add(cat)
            db.session.commit()
            flash("Category added.", "success")
            return redirect(url_for("admin.categories"))
    counts = dict(db.session.query(Painting.category_id, func.count(Painting.id)).group_by(Painting.category_id).all())
    rows = [(c, counts.get(c.id, 0)) for c in Category.query.order_by(Category.name)]
    return render_template("admin/categories.html", form=form, rows=rows)


def _category_image(cat):
    """Store a newly chosen image. Returns the path it replaces (delete it after committing)."""
    f = request.files.get("image")
    if f and f.filename:
        try:
            old, cat.image = cat.image, uploads.save_image(f, "categories", private=False)
            return old
        except uploads.UploadError as exc:
            flash(str(exc), "error")
    return None


@bp.route("/categories/<int:category_id>/edit", methods=["POST"])
def category_edit(category_id):
    cat = db.session.get(Category, category_id) or abort(404)
    form = CategoryForm()
    if form.validate_on_submit():
        name = form.name.data.strip()
        clash = Category.query.filter(func.lower(Category.name) == name.lower(), Category.id != cat.id).first()
        if clash:
            flash("A category with that name already exists.", "error")
        else:
            cat.name, cat.description = name, form.description.data or None
            old = _category_image(cat)
            db.session.commit()
            if old:
                uploads.delete_file(old, private=False)
            flash("Category saved.", "success")
    else:
        flash_errors(form, first_only=True)
    return redirect(url_for("admin.categories"))


@bp.route("/categories/<int:category_id>/delete", methods=["POST"])
def category_delete(category_id):
    cat = db.session.get(Category, category_id) or abort(404)
    if Painting.query.filter_by(category_id=cat.id).first():
        flash("Move or delete this category's paintings first.", "error")
    else:
        image = cat.image
        db.session.delete(cat)
        db.session.commit()
        if image:
            uploads.delete_file(image, private=False)
        flash("Category deleted.", "success")
    return redirect(url_for("admin.categories"))


# ---------------------------------------------------------------- inventory
@bp.route("/inventory")
def inventory():
    items = Painting.query.order_by(Painting.listing_type, Painting.title).all()
    return render_template("admin/inventory.html", items=items)


@bp.route("/inventory/<int:painting_id>", methods=["POST"])
def inventory_update(painting_id):
    painting = order_svc.locked_painting(painting_id) or abort(404)
    try:
        stock = int(request.form.get("stock", ""))
        if not 0 <= stock <= 100000:
            raise ValueError
    except ValueError:
        db.session.rollback()
        flash("Stock must be a whole number from 0 to 100000.", "error")
        return redirect(url_for("admin.inventory"))
    painting.stock_quantity = stock
    painting.is_published = request.form.get("published") == "y"
    db.session.commit()
    flash(f"{painting.title}: stock {stock}, {'published' if painting.is_published else 'hidden'}.", "success")
    return redirect(url_for("admin.inventory"))


# ---------------------------------------------------------------- orders
@bp.route("/orders")
def orders():
    status = request.args.get("status", "paid")
    q = Order.query
    if status in ("paid", "pending", "failed"):
        q = q.filter_by(payment_status=status)
    pagination = db.paginate(q.options(joinedload(Order.user)).order_by(Order.created_at.desc()), page=_page(),
                             per_page=PER_PAGE, error_out=False)
    return render_template("admin/orders.html", pagination=pagination, status=status)


@bp.route("/orders/<int:order_id>", methods=["GET", "POST"])
def order_detail(order_id):
    order = db.session.get(Order, order_id) or abort(404)
    form = OrderUpdateForm(obj=order)
    if order.payment_status != "paid":
        if request.method == "POST":
            flash("Only paid orders can be updated.", "error")
            return redirect(url_for("admin.order_detail", order_id=order.id))
    elif form.validate_on_submit():
        try:
            if order_svc.change_fulfilment(order, form.order_status.data):
                flash("Order cancelled. Refund the customer from the Razorpay dashboard.", "info")
        except order_svc.OrderError as exc:
            db.session.rollback()
            flash(str(exc), "error")
            return redirect(url_for("admin.order_detail", order_id=order.id))
        order.tracking_ref = form.tracking_ref.data or None
        order.expected_delivery = form.expected_delivery.data
        db.session.commit()
        flash("Order updated.", "success")
        return redirect(url_for("admin.order_detail", order_id=order.id))
    elif request.method == "POST":
        flash_errors(form)
    return render_template("admin/order_detail.html", order=order, form=form)


# ---------------------------------------------------------------- custom paintings
@bp.route("/commissions")
def commissions():
    rows = [(c, cs.needs_ram(c)) for c in _active_commissions()]
    if request.args.get("todo"):
        rows = [r for r in rows if r[1]]
    return render_template("admin/commissions.html", rows=rows, todo=bool(request.args.get("todo")))


def _commission_or_404(commission_id):
    c = db.session.get(CommissionRequest, commission_id)
    if c is None or c.stage in CommissionRequest.HIDDEN_STAGES:
        abort(404)
    return c


@bp.route("/commissions/<int:commission_id>")
def commission_detail(commission_id):
    c = _commission_or_404(commission_id)
    return render_template("admin/commission_detail.html", c=c, hint=cs.needs_ram(c), balance=cs.balance(c),
                           confirm_form=ConfirmBriefForm(price=c.estimated_total or c.token_amount),
                           note_form=SketchNoteForm(), message_form=MessageForm())


@bp.route("/commissions/<int:commission_id>/confirm", methods=["POST"])
def commission_confirm(commission_id):
    c = _commission_or_404(commission_id)
    form = ConfirmBriefForm()
    if form.validate_on_submit():
        try:
            cs.confirm_brief(c, form.price.data)
            flash("Brief confirmed. The customer can now see the price.", "success")
        except cs.CommissionError as exc:
            flash(str(exc), "error")
    else:
        flash("Enter the confirmed price.", "error")
    return redirect(url_for("admin.commission_detail", commission_id=c.id))


@bp.route("/commissions/<int:commission_id>/sketch", methods=["POST"])
def commission_sketch(commission_id):
    c = _commission_or_404(commission_id)
    f = request.files.get("sketch")
    stored = None
    try:
        if not f or not f.filename:
            raise cs.CommissionError("Choose a sketch image to upload.")
        stored = uploads.save_image(f, "sketches")
        cs.add_sketch(c, stored, request.form.get("note", "")[:500])
        flash("Sketch sent to the customer.", "success")
    except (cs.CommissionError, uploads.UploadError) as exc:
        if stored:
            uploads.delete_file(stored)
        flash(str(exc), "error")
    return redirect(url_for("admin.commission_detail", commission_id=c.id))


@bp.route("/commissions/<int:commission_id>/final", methods=["POST"])
def commission_final(commission_id):
    c = _commission_or_404(commission_id)
    try:
        cs.mark_final(c)
        flash("Marked ready. The customer can now pay the balance.", "success")
    except cs.CommissionError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin.commission_detail", commission_id=c.id))


@bp.route("/commissions/<int:commission_id>/message", methods=["POST"])
def commission_message(commission_id):
    c = _commission_or_404(commission_id)
    form = MessageForm()
    if form.validate_on_submit():
        cs.post_message(c, "artist", form.body.data)
        flash("Message sent.", "success")
    else:
        flash("Write a message (up to 1000 characters).", "error")
    return redirect(url_for("admin.commission_detail", commission_id=c.id) + "#messages")


# ---------------------------------------------------------------- inquiries
@bp.route("/inquiries")
def inquiries():
    rows = ContactInquiry.query.order_by(ContactInquiry.handled, ContactInquiry.created_at.desc()).all()
    return render_template("admin/inquiries.html", rows=rows)


@bp.route("/inquiries/<int:inquiry_id>/toggle", methods=["POST"])
def inquiry_toggle(inquiry_id):
    row = db.session.get(ContactInquiry, inquiry_id) or abort(404)
    row.handled = not row.handled
    db.session.commit()
    return redirect(url_for("admin.inquiries"))


# ---------------------------------------------------------------- privacy & data
@bp.route("/privacy")
def privacy():
    email = (request.args.get("email") or "").strip()
    cfg = current_app.config
    return render_template(
        "admin/privacy.html", lookup=privacy_svc.summary(email) if email else None,
        subscribers=NewsletterSubscriber.query.order_by(NewsletterSubscriber.created_at.desc()).all(),
        old_enquiries=privacy_svc.old_enquiries().count(), old_orders=privacy_svc.old_orders().count(),
        enquiry_days=cfg["ENQUIRY_RETENTION_DAYS"], order_days=cfg["ORDER_RETENTION_DAYS"])


@bp.route("/privacy/erase", methods=["POST"])
def privacy_erase():
    email = privacy_svc.clean_email(request.form.get("email"))
    try:
        done = privacy_svc.erase_person(email, include_orders=request.form.get("include_orders") == "y",
                                        force=request.form.get("force") == "y")
        flash("Done for " + email + ": " + "; ".join(done) + ".", "success")
    except privacy_svc.PrivacyError as exc:
        db.session.rollback()
        flash(str(exc), "error")
    return redirect(url_for("admin.privacy", email=email))


@bp.route("/privacy/clean", methods=["POST"])
def privacy_clean():
    what = request.form.get("what")
    if what == "enquiries":
        flash(f"Deleted {privacy_svc.delete_old_enquiries()} old enquiries.", "success")
    elif what == "orders":
        flash(f"Removed contact and delivery details from {privacy_svc.anonymise_old_orders()} old orders.", "success")
    else:
        abort(400)
    return redirect(url_for("admin.privacy"))


@bp.route("/privacy/subscribers.csv")
def privacy_subscribers_csv():
    return Response(privacy_svc.subscribers_csv(), mimetype="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="newsletter-subscribers.csv"'})


@bp.route("/privacy/subscribers/<int:subscriber_id>/remove", methods=["POST"])
def privacy_unsubscribe(subscriber_id):
    row = db.session.get(NewsletterSubscriber, subscriber_id) or abort(404)
    privacy_svc.unsubscribe(row.email)
    flash("Removed from the newsletter.", "success")
    return redirect(url_for("admin.privacy"))


# ---------------------------------------------------------------- coupons
@bp.route("/coupons", methods=["GET", "POST"])
def coupons():
    form = CouponForm()
    if form.validate_on_submit():
        code = form.code.data.strip().upper()
        if form.kind.data == "percent" and form.value.data > 100:
            flash("A percentage can't be more than 100.", "error")
        elif Coupon.query.filter(func.lower(Coupon.code) == code.lower()).first():
            flash("That code already exists.", "error")
        else:
            db.session.add(Coupon(code=code, kind=form.kind.data, value=form.value.data, active=True))
            db.session.commit()
            flash(f"Coupon {code} created.", "success")
            return redirect(url_for("admin.coupons"))
    return render_template("admin/coupons.html", form=form, rows=Coupon.query.order_by(Coupon.code).all())


@bp.route("/coupons/<int:coupon_id>/toggle", methods=["POST"])
def coupon_toggle(coupon_id):
    row = db.session.get(Coupon, coupon_id) or abort(404)
    row.active = not row.active
    db.session.commit()
    return redirect(url_for("admin.coupons"))
