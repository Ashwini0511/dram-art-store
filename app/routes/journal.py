from flask import Blueprint, abort, render_template, request

from ..models import JournalPost

bp = Blueprint("journal", __name__, url_prefix="/journal")
CATEGORIES = ["Process", "Stories", "Guides"]


@bp.route("/")
def index():
    category = request.args.get("category")
    category = category if category in CATEGORIES else None
    featured = JournalPost.query.filter_by(featured=True).order_by(JournalPost.published_at.desc()).first()
    q = JournalPost.query.order_by(JournalPost.published_at.desc(), JournalPost.id)
    if featured:
        q = q.filter(JournalPost.id != featured.id)
    if category:
        q = q.filter_by(category=category)
    return render_template("journal/index.html", featured=featured, posts=q.all(),
                           category=category, categories=CATEGORIES)


@bp.route("/<slug>")
def article(slug):
    post = JournalPost.query.filter_by(slug=slug).first()
    if post is None:
        abort(404)
    paragraphs = [p.strip() for p in (post.body or "").split("\n\n") if p.strip()] or \
        ["[The full article is being written by Ram.]"]
    more = (JournalPost.query.filter(JournalPost.id != post.id)
            .order_by(JournalPost.published_at.desc(), JournalPost.id).limit(3).all())
    return render_template("journal/article.html", post=post, paragraphs=paragraphs, more=more)
