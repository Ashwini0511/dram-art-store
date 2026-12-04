from datetime import date

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request,
                   send_from_directory, url_for)
from flask_login import current_user, login_required

from ..extensions import db
from ..forms import BriefForm
from ..models import CommissionImage, CommissionRequest, Service, SketchVersion
from ..services import pricing, uploads
from ..web import flash_errors

bp = Blueprint("custom", __name__, url_prefix="/custom")
MAX_DRAFTS = 5


def _services():
    return Service.query.filter_by(quote_only=False).order_by(Service.sort).all()


def _quote_json(service, size, people):
    est, token = pricing.commission_quote(service, size, people)
    return {"estimate": float(est) if est is not None else None, "token": float(token),
            "service": service.name}


@bp.route("/", methods=["GET", "POST"])
@login_required
def brief():
    services = _services()
    if not services:
        flash("Custom paintings aren't open yet. Please check back soon.", "info")
        return redirect(url_for("main.home"))
    form = BriefForm()
    selected = request.args.get("service") or "physical-painting"
    if request.method == "POST":
        selected = form.service.data or selected
        service = next((s for s in services if s.slug == form.service.data), None)
        if service is None:
            flash("Choose one of the services.", "error")
        elif service.slug == "physical-painting" and not form.size.data:
            flash("Choose a size.", "error")
        elif form.validate_on_submit():
            drafts = CommissionRequest.query.filter_by(user_id=current_user.id, stage="draft").count()
            if drafts >= MAX_DRAFTS:
                flash("You have several custom paintings waiting in your bag. Pay or remove one first.", "error")
                return redirect(url_for("cart.view"))
            saved = []
            try:
                files = [f for f in request.files.getlist("photos") if f and f.filename]
                if len(files) > current_app.config["MAX_REFERENCE_PHOTOS"]:
                    raise uploads.UploadError(f"Up to {current_app.config['MAX_REFERENCE_PHOTOS']} photos, please.")
                for f in files:
                    saved.append(uploads.save_image(f, "commissions"))
                size = form.size.data if service.slug == "physical-painting" else None
                est, token = pricing.commission_quote(service, size, form.people.data)
                c = CommissionRequest(
                    user_id=current_user.id, service_id=service.id, idea=form.idea.data.strip(),
                    size=size, people=form.people.data or None, needed_by=form.needed_by.data,
                    whatsapp=form.whatsapp.data.strip(), estimated_total=est, token_amount=token, stage="draft")
                c.images = [CommissionImage(path=p) for p in saved]
                db.session.add(c)
                db.session.commit()
            except uploads.UploadError as exc:
                for p in saved:
                    uploads.delete_file(p)
                flash(str(exc), "error")
            except Exception:
                db.session.rollback()
                for p in saved:
                    uploads.delete_file(p)
                current_app.logger.exception("Could not save brief")
                flash("Something went wrong saving your brief. Please try again.", "error")
            else:
                flash("Your custom painting is in your bag. Pay the token to book Ram.", "success")
                return redirect(url_for("cart.view"))
        else:
            flash_errors(form)

    service = next((s for s in services if s.slug == selected), services[0])
    size = request.form.get("size")
    size = size if size in current_app.config["CUSTOM_SIZE_MULTIPLIER"] else "20x30"
    people = request.form.get("people")
    people = people if people in current_app.config["CUSTOM_PEOPLE_MULTIPLIER"] else "2-3"
    return render_template("custom/brief.html", services=services, form=form, selected=service,
                           size=size, people=people, today=date.today().isoformat(), quote=_quote_json(service, size, people),
                           sizes=current_app.config["CUSTOM_SIZE_MULTIPLIER"])


@bp.route("/estimate")
def estimate():
    service = Service.query.filter_by(slug=request.args.get("service", ""), quote_only=False).first()
    if service is None:
        abort(404)
    return jsonify(_quote_json(service, request.args.get("size"), request.args.get("people")))


@bp.route("/file/<kind>/<int:file_id>")
@login_required
def file(kind, file_id):
    """Private customer/sketch images: only the owner or an admin may fetch them."""
    if kind == "reference":
        row = db.session.get(CommissionImage, file_id)
    elif kind == "sketch":
        row = db.session.get(SketchVersion, file_id)
    else:
        abort(404)
    commission = db.session.get(CommissionRequest, row.commission_id) if row else None
    if row is None or commission is None or not row.path:
        abort(404)
    if commission.user_id != current_user.id and not current_user.is_admin:
        abort(404)  # 404, not 403: don't reveal that the file exists
    return send_from_directory(current_app.config["PRIVATE_UPLOAD_FOLDER"], row.path, max_age=0)
