"""Shop catalogue querying: filters, search, sort. Pure query-building, no request/response."""
from decimal import Decimal, InvalidOperation

from sqlalchemy import func

from ..extensions import db
from ..models import Painting

TYPES = {"originals": "original", "made_to_order": "made_to_order", "digital": "digital"}
SIZES = {"small": "Small · up to 16 in", "medium": "Medium · 16–30 in", "large": "Large · 30 in +"}
MEDIUMS = ["Acrylic", "Watercolour", "Pencil", "Digital"]
MOODS = ["navy", "gold", "terracotta", "teal", "purple"]
SUBJECTS = ["Spiritual", "Landscape", "Portrait", "Fantasy"]
SORTS = {"newest": "Newest", "price_asc": "Price: low to high", "price_desc": "Price: high to low"}
PER_PAGE = 9


def _dec(value):
    try:
        d = Decimal(str(value))
        return d if d.is_finite() and 0 <= d < 10**9 else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def parse_filters(args):
    """Turn request.args into a clean, validated filter dict (unknown values are dropped)."""
    def pick(name, allowed):
        return [v for v in args.getlist(name) if v in allowed]

    try:
        page = min(max(1, int(args.get("page", 1))), 10000)
    except ValueError:
        page = 1
    sort = args.get("sort", "newest")
    return {
        "q": (args.get("q") or "").strip()[:80],
        "type": args.get("type") if args.get("type") in TYPES else "",
        "size": pick("size", SIZES),
        "medium": pick("medium", MEDIUMS),
        "mood": pick("mood", MOODS),
        "subject": pick("subject", SUBJECTS),
        "price_min": _dec(args.get("price_min")),
        "price_max": _dec(args.get("price_max")),
        "sort": sort if sort in SORTS else "newest",
        "page": page,
    }


def build_query(f):
    q = Painting.query.filter(Painting.is_published.is_(True))
    if f["q"]:
        like = f"%{f['q']}%"
        q = q.filter(db.or_(Painting.title.ilike(like), Painting.description.ilike(like),
                            Painting.medium.ilike(like)))
    if f["type"]:
        q = q.filter(Painting.listing_type == TYPES[f["type"]])
    if f["size"]:
        q = q.filter(Painting.size_bucket.in_(f["size"]))
    if f["medium"]:
        q = q.filter(Painting.medium.in_(f["medium"]))
    if f["mood"]:
        q = q.filter(Painting.colour_mood.in_(f["mood"]))
    if f["subject"]:
        q = q.filter(Painting.subject.in_(f["subject"]))
    if f["price_min"] is not None:
        q = q.filter(Painting.price >= f["price_min"])
    if f["price_max"] is not None:
        q = q.filter(Painting.price <= f["price_max"])
    order = {"newest": [Painting.created_at.desc(), Painting.id],
             "price_asc": [Painting.price.asc(), Painting.id],
             "price_desc": [Painting.price.desc(), Painting.id]}[f["sort"]]
    return q.order_by(*order)


def price_bounds():
    lo, hi = db.session.query(func.min(Painting.price), func.max(Painting.price)) \
        .filter(Painting.is_published.is_(True)).one()
    return (int(lo or 0), int(hi or 0))


def slider_bounds(step=500):
    """Price range rounded outwards to the slider step. A browser snaps a range input to
    min + n * step, so an unaligned maximum would silently filter out the dearest painting."""
    lo, hi = price_bounds()
    return (lo // step * step, -(-hi // step) * step)


def search(args):
    f = parse_filters(args)
    pagination = db.paginate(build_query(f), page=f["page"], per_page=PER_PAGE, error_out=False)
    return f, pagination
