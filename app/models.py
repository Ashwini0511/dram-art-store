import hashlib
from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db, login_manager


def now():
    """Current UTC time without tzinfo (what the database columns store)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------- users
class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(190), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    phone = db.Column(db.String(30))
    role = db.Column(db.String(20), nullable=False, default="customer")  # customer | admin
    created_at = db.Column(db.DateTime, default=now, nullable=False)

    orders = db.relationship("Order", back_populates="user")
    wishlist = db.relationship("WishlistItem", back_populates="user", cascade="all, delete-orphan")

    def set_password(self, raw):
        self.password_hash = generate_password_hash(raw)

    def check_password(self, raw):
        return check_password_hash(self.password_hash, raw)

    @property
    def is_admin(self):
        return self.role == "admin"

    def _session_stamp(self):
        return hashlib.sha256((self.password_hash or "").encode()).hexdigest()[:16]

    def get_id(self):
        """Stored in the session cookie. Changes with the password, so old sessions stop working."""
        return f"{self.id}.{self._session_stamp()}"


@login_manager.user_loader
def load_user(session_id):
    ident, _, stamp = str(session_id).partition(".")
    if not ident.isdigit() or len(ident) > 12:
        return None
    user = db.session.get(User, int(ident))
    return user if user is not None and stamp == user._session_stamp() else None


# ---------------------------------------------------------------- catalogue
class Category(db.Model):
    __tablename__ = "categories"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    slug = db.Column(db.String(90), unique=True, nullable=False)
    description = db.Column(db.Text)
    image = db.Column(db.String(255))

    paintings = db.relationship("Painting", back_populates="category")


class Painting(db.Model):
    __tablename__ = "paintings"
    __table_args__ = (
        db.CheckConstraint("stock_quantity >= 0", name="ck_painting_stock_nonneg"),
        db.CheckConstraint("price >= 0", name="ck_painting_price_nonneg"),
    )
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    slug = db.Column(db.String(180), unique=True, nullable=False)
    description = db.Column(db.Text)
    story = db.Column(db.Text)  # "The story behind it"
    price = db.Column(db.Numeric(10, 2), nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id"))
    medium = db.Column(db.String(60))  # Acrylic / Watercolour / Pencil / Digital
    material = db.Column(db.String(120))
    dimensions = db.Column(db.String(60))  # "20x30 in"
    size_bucket = db.Column(db.String(10))  # small | medium | large
    colour_mood = db.Column(db.String(20))  # navy | gold | terracotta | teal | purple
    subject = db.Column(db.String(30))  # Spiritual | Landscape | Portrait | Fantasy
    listing_type = db.Column(db.String(20), nullable=False, default="original")  # original | made_to_order | digital
    badge = db.Column(db.String(20))  # New | Made to order | None
    image = db.Column(db.String(255))  # None -> placeholder art
    stock_quantity = db.Column(db.Integer, nullable=False, default=1)
    is_featured = db.Column(db.Boolean, default=False, nullable=False)
    is_published = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False, index=True)

    category = db.relationship("Category", back_populates="paintings")
    images = db.relationship("PaintingImage", back_populates="painting",
                             cascade="all, delete-orphan", order_by="PaintingImage.sort")

    @property
    def availability(self):
        """'available' | 'sold' | 'made_to_order'"""
        if self.listing_type == "made_to_order":
            return "made_to_order"
        return "available" if self.stock_quantity > 0 else "sold"

    @property
    def is_purchasable(self):
        return self.is_published and self.availability in ("available", "made_to_order") \
            and self.listing_type != "made_to_order"


class PaintingImage(db.Model):
    __tablename__ = "painting_images"
    id = db.Column(db.Integer, primary_key=True)
    painting_id = db.Column(db.Integer, db.ForeignKey("paintings.id", ondelete="CASCADE"), nullable=False, index=True)
    path = db.Column(db.String(255))
    is_video = db.Column(db.Boolean, default=False, nullable=False)
    sort = db.Column(db.Integer, default=0, nullable=False)

    painting = db.relationship("Painting", back_populates="images")


class WishlistItem(db.Model):
    __tablename__ = "wishlist_items"
    __table_args__ = (db.UniqueConstraint("user_id", "painting_id", name="uq_wishlist"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    painting_id = db.Column(db.Integer, db.ForeignKey("paintings.id", ondelete="CASCADE"), nullable=False)

    user = db.relationship("User", back_populates="wishlist")
    painting = db.relationship("Painting")


# ---------------------------------------------------------------- services & commissions
class Service(db.Model):
    __tablename__ = "services"
    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.Integer, nullable=False)  # 01..05
    name = db.Column(db.String(80), nullable=False)
    accent_word = db.Column(db.String(40))  # italic navy word in heading
    slug = db.Column(db.String(80), unique=True, nullable=False)
    tagline = db.Column(db.String(255))
    description = db.Column(db.Text)
    bullets = db.Column(db.Text)  # newline separated
    from_price = db.Column(db.Numeric(10, 2))
    turnaround = db.Column(db.String(40))
    sizes = db.Column(db.String(60))
    delivery = db.Column(db.String(60))
    quote_only = db.Column(db.Boolean, default=False, nullable=False)  # Concept art
    short_time = db.Column(db.String(20))  # "3-4 wks" for the home tiles
    mood = db.Column(db.String(20))  # placeholder-art palette until real images exist
    image = db.Column(db.String(255))
    sort = db.Column(db.Integer, default=0)

    @property
    def title_plain(self):
        """Name minus the italic accent word, e.g. 'Physical' for 'Physical painting'."""
        if self.accent_word and self.name.endswith(self.accent_word):
            return self.name[: -len(self.accent_word)].strip()
        return self.name

    @property
    def bullet_list(self):
        return [b for b in (self.bullets or "").split("\n") if b.strip()]


class CommissionRequest(db.Model):
    __tablename__ = "commission_requests"
    STAGES = ["received", "brief_confirmed", "sketch", "painting", "final"]
    HIDDEN_STAGES = ("draft", "discarded")  # not a real commission (yet / any more)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    service_id = db.Column(db.Integer, db.ForeignKey("services.id"), nullable=False)
    idea = db.Column(db.Text, nullable=False)
    size = db.Column(db.String(30))
    people = db.Column(db.String(10))
    needed_by = db.Column(db.Date)
    whatsapp = db.Column(db.String(30))
    estimated_total = db.Column(db.Numeric(10, 2))
    token_amount = db.Column(db.Numeric(10, 2))
    stage = db.Column(db.String(20), nullable=False, default="draft")  # draft until token paid
    token_paid = db.Column(db.Boolean, default=False, nullable=False)
    final_price = db.Column(db.Numeric(10, 2))  # confirmed by Ram once he has read the brief
    balance_paid = db.Column(db.Boolean, default=False, nullable=False)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"))  # the token order
    balance_order_id = db.Column(db.Integer, db.ForeignKey("orders.id"))
    created_at = db.Column(db.DateTime, default=now, nullable=False)

    user = db.relationship("User")
    service = db.relationship("Service")
    token_order = db.relationship("Order", foreign_keys=[order_id])
    balance_order = db.relationship("Order", foreign_keys=[balance_order_id])
    images = db.relationship("CommissionImage", cascade="all, delete-orphan")
    sketches = db.relationship("SketchVersion", cascade="all, delete-orphan",
                               order_by="SketchVersion.version")
    messages = db.relationship("CommissionMessage", cascade="all, delete-orphan",
                               order_by="CommissionMessage.created_at")


class CommissionImage(db.Model):
    __tablename__ = "commission_images"
    id = db.Column(db.Integer, primary_key=True)
    commission_id = db.Column(db.Integer, db.ForeignKey("commission_requests.id", ondelete="CASCADE"), nullable=False,
                              index=True)
    path = db.Column(db.String(255), nullable=False)


class SketchVersion(db.Model):
    __tablename__ = "sketch_versions"
    __table_args__ = (db.Index("uq_sketch_version", "commission_id", "version", unique=True),)
    id = db.Column(db.Integer, primary_key=True)
    commission_id = db.Column(db.Integer, db.ForeignKey("commission_requests.id", ondelete="CASCADE"), nullable=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    path = db.Column(db.String(255))
    note = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="pending")  # pending | approved | changes_requested
    created_at = db.Column(db.DateTime, default=now, nullable=False)


class CommissionMessage(db.Model):
    __tablename__ = "commission_messages"
    id = db.Column(db.Integer, primary_key=True)
    commission_id = db.Column(db.Integer, db.ForeignKey("commission_requests.id", ondelete="CASCADE"), nullable=False,
                              index=True)
    sender = db.Column(db.String(10), nullable=False)  # customer | artist
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)


# ---------------------------------------------------------------- cart & orders
class CartItem(db.Model):
    """Logged-in carts. Guest carts live in the session and merge on login."""
    __tablename__ = "cart_items"
    __table_args__ = (
        db.CheckConstraint("quantity > 0", name="ck_cart_qty_positive"),
        db.UniqueConstraint("user_id", "painting_id", "frame", name="uq_cart_line"),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    painting_id = db.Column(db.Integer, db.ForeignKey("paintings.id", ondelete="CASCADE"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    frame = db.Column(db.String(20), nullable=False, default="none")  # none | black | teak

    painting = db.relationship("Painting")


class Coupon(db.Model):
    __tablename__ = "coupons"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), unique=True, nullable=False)
    kind = db.Column(db.String(10), nullable=False, default="percent")  # percent | flat
    value = db.Column(db.Numeric(10, 2), nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)


class Order(db.Model):
    __tablename__ = "orders"
    id = db.Column(db.Integer, primary_key=True)
    order_number = db.Column(db.String(20), unique=True)  # DRM-1042
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    subtotal = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    shipping = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    gst = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    discount = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    total_amount = db.Column(db.Numeric(10, 2), nullable=False)
    coupon_id = db.Column(db.Integer, db.ForeignKey("coupons.id"))
    contact_email = db.Column(db.String(190))
    contact_phone = db.Column(db.String(30))
    shipping_address = db.Column(db.Text)
    pin_code = db.Column(db.String(10))
    delivery_method = db.Column(db.String(20), default="courier")  # courier | pickup
    gift_wrap = db.Column(db.Boolean, default=False, nullable=False)
    payment_method = db.Column(db.String(20))
    payment_status = db.Column(db.String(20), nullable=False, default="pending", index=True)  # pending | paid | failed
    order_status = db.Column(db.String(20), nullable=False, default="placed")  # placed | processing | shipped | delivered | cancelled
    payment_ref = db.Column(db.String(120))  # gateway payment id
    tracking_ref = db.Column(db.String(120))  # courier tracking number, set by Ram when shipped
    expected_delivery = db.Column(db.Date)
    gateway_order_id = db.Column(db.String(120), index=True)
    created_at = db.Column(db.DateTime, default=now, nullable=False)

    user = db.relationship("User", back_populates="orders")
    items = db.relationship("OrderItem", back_populates="order", cascade="all, delete-orphan")


class OrderItem(db.Model):
    __tablename__ = "order_items"
    __table_args__ = (db.CheckConstraint("quantity > 0", name="ck_orderitem_qty_positive"),)
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    painting_id = db.Column(db.Integer, db.ForeignKey("paintings.id"), index=True)
    commission_id = db.Column(db.Integer, db.ForeignKey("commission_requests.id"), index=True)
    kind = db.Column(db.String(10), nullable=False, default="painting")  # painting | token | balance
    title = db.Column(db.String(200), nullable=False)  # snapshot
    frame = db.Column(db.String(20), default="none")
    quantity = db.Column(db.Integer, nullable=False, default=1)
    unit_price = db.Column(db.Numeric(10, 2), nullable=False)

    order = db.relationship("Order", back_populates="items")
    painting = db.relationship("Painting")


# ---------------------------------------------------------------- content
class JournalPost(db.Model):
    __tablename__ = "journal_posts"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    accent_word = db.Column(db.String(60))
    slug = db.Column(db.String(220), unique=True, nullable=False)
    category = db.Column(db.String(20), nullable=False)  # Process | Stories | Guides
    excerpt = db.Column(db.Text)
    body = db.Column(db.Text)
    image = db.Column(db.String(255))
    mood = db.Column(db.String(20))
    read_minutes = db.Column(db.Integer, default=4)
    featured = db.Column(db.Boolean, default=False, nullable=False)
    published_at = db.Column(db.DateTime, default=now, nullable=False)


class PortfolioItem(db.Model):
    __tablename__ = "portfolio_items"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    category = db.Column(db.String(20), nullable=False)  # Painting | Digital | Sketch | Concept art
    caption = db.Column(db.String(200))
    image = db.Column(db.String(255))
    mood = db.Column(db.String(20))
    ratio = db.Column(db.String(10), default="4x5")  # placeholder aspect ratio
    col = db.Column(db.Integer, default=1)  # masonry column 1..3
    sort = db.Column(db.Integer, default=0)


class Testimonial(db.Model):
    __tablename__ = "testimonials"
    id = db.Column(db.Integer, primary_key=True)
    quote = db.Column(db.Text, nullable=False)
    author = db.Column(db.String(120), nullable=False)
    detail = db.Column(db.String(120))
    rating = db.Column(db.Integer, default=5)
    sort = db.Column(db.Integer, default=0)


class FAQ(db.Model):
    __tablename__ = "faqs"
    id = db.Column(db.Integer, primary_key=True)
    question = db.Column(db.String(255), nullable=False)
    answer = db.Column(db.Text, nullable=False)
    sort = db.Column(db.Integer, default=0)


class NewsletterSubscriber(db.Model):
    __tablename__ = "newsletter_subscribers"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(190), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)


class ContactInquiry(db.Model):
    __tablename__ = "contact_inquiries"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(190))  # either email or phone is supplied
    phone = db.Column(db.String(30))
    subject = db.Column(db.String(200))
    message = db.Column(db.Text, nullable=False)
    handled = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)
