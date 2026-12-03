from flask import (Blueprint, abort, jsonify, redirect, render_template, request, url_for)
from werkzeug.datastructures import MultiDict

from ..models import Painting
from ..services import catalog, wishlist
from ..web import safe_next, wants_json

bp = Blueprint("shop", __name__, url_prefix="/shop")


def _shop_url(**changes):
    """Current query string with some params replaced (value None removes). Resets paging."""
    args = MultiDict(request.args)
    args.pop("page", None)
    for key, value in changes.items():
        args.pop(key, None)
        if value is not None:
            args.add(key, value)
    return url_for("shop.index", **args.to_dict(flat=False))


@bp.route("/")
def index():
    f, pagination = catalog.search(request.args)
    lo, hi = catalog.slider_bounds()
    return render_template(
        "shop/index.html", paintings=pagination.items, pagination=pagination, total=pagination.total,
        f=f, shop_url=_shop_url, bounds=(lo, hi), sizes=catalog.SIZES, mediums=catalog.MEDIUMS,
        moods=catalog.MOODS, subjects=catalog.SUBJECTS, sorts=catalog.SORTS,
        has_filters=any([f["q"], f["type"], f["size"], f["medium"], f["mood"], f["subject"],
                         f["price_min"] is not None, f["price_max"] is not None]))


@bp.route("/wishlist")
def wishlist_page():
    return render_template("shop/wishlist.html", paintings=wishlist.paintings())


@bp.route("/wishlist/<int:painting_id>/toggle", methods=["POST"])
def wishlist_toggle(painting_id):
    try:
        saved = wishlist.toggle(painting_id)
    except LookupError:
        abort(404)
    if wants_json():
        return jsonify(saved=saved, count=len(wishlist.ids()))
    return redirect(safe_next(request.referrer, "shop.wishlist_page"))


@bp.route("/<slug>")
def detail(slug):
    painting = Painting.query.filter_by(slug=slug, is_published=True).first()
    if painting is None:
        abort(404)
    related = (Painting.query.filter(Painting.id != painting.id, Painting.is_published.is_(True))
               .order_by(Painting.created_at.desc(), Painting.id).limit(4).all())
    photos = [url_for("main.uploaded_file", filename=m.path) for m in painting.images if m.path and not m.is_video]
    video = next((url_for("main.uploaded_file", filename=m.path) for m in painting.images if m.path and m.is_video), "")
    return render_template("shop/detail.html", painting=painting, related=related, photos=photos, video=video)
