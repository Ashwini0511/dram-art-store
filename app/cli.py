"""CLI helpers: `flask seed` (DEV sample data) and `flask create-admin`."""
import os
from datetime import timedelta

import click
from flask import current_app

from .extensions import db
from .models import (FAQ, CartItem, Category, CommissionRequest, Coupon, JournalPost, Order, Painting,
                     PortfolioItem, Service, Testimonial, User, WishlistItem, now)


def _paintings(cats):
    P = Painting
    items = [
        P(title="Shiva, Blue Hour", slug="shiva-blue-hour", price=48000, medium="Acrylic",
          material="Acrylic on canvas", dimensions="20x30 in", size_bucket="medium",
          colour_mood="navy", subject="Spiritual", category=cats["Originals"], badge="New",
          is_featured=True, stock_quantity=1,
          description="Acrylic on canvas, signed original.",
          story="[Ram's note on this piece: the idea, layers of deep blue, the gold built up over weeks, "
                "and what it means to him.]"),
        P(title="Monsoon Ghats", slug="monsoon-ghats", price=22000, medium="Watercolour",
          material="Watercolour on paper", dimensions="12x16 in", size_bucket="small",
          colour_mood="teal", subject="Landscape", category=cats["Originals"],
          is_featured=True, stock_quantity=1),
        P(title="Custom portrait", slug="custom-portrait", price=18000, medium="Acrylic",
          dimensions="Your size", size_bucket="medium", colour_mood="terracotta", subject="Portrait",
          category=cats["Made to order"], listing_type="made_to_order", badge="Made to order",
          stock_quantity=0),
        P(title="Golden Orbit", slug="golden-orbit", price=56000, medium="Gold leaf",
          material="Gold leaf on canvas", dimensions="24x24 in", size_bucket="medium",
          colour_mood="navy", subject="Spiritual", category=cats["Originals"],
          is_featured=True, stock_quantity=1),
        P(title="Neon Dusk", slug="neon-dusk", price=6000, medium="Digital", dimensions="hi-res file",
          size_bucket="small", colour_mood="purple", subject="Fantasy", category=cats["Digital"],
          listing_type="digital", stock_quantity=999),
        P(title="Fort at First Light", slug="fort-at-first-light", price=30000, medium="Concept art",
          dimensions="digital", size_bucket="small", colour_mood="gold", subject="Landscape",
          category=cats["Digital"], listing_type="digital", is_featured=True, stock_quantity=999),
        P(title="Temple Study", slug="temple-study", price=9000, medium="Pencil",
          material="Graphite on archival paper", dimensions="11.7x16.5 in", size_bucket="small",
          colour_mood="stone", subject="Landscape", category=cats["Originals"], stock_quantity=0),
    ]
    base = now()
    for i, item in enumerate(items):
        item.created_at = base - timedelta(minutes=i)  # first listed = newest
    return items


SERVICES = [
    # n, name, accent, short desc, bullets, from_price, turnaround, short_time, sizes, delivery, quote, mood
    (1, "Physical painting", "painting", "Acrylic & watercolour on canvas",
     "Acrylic or watercolour on canvas or paper, signed and certified. Portraits, places, deities, memories.",
     "Sketch approval + 2 revisions\nWeekly progress photos\nInsured shipping + certificate",
     25000, "3-4 weeks", "3-4 wks", "12x16 → 36x48 in", None, False, "navy"),
    (2, "Digital painting", "painting", "Hi-res file, print-ready",
     "Painterly digital work delivered as a print-ready, high-resolution file. Perfect for covers, posters and gifts abroad.",
     "Up to 6000 px, PNG + layered PSD\nPersonal or commercial licence\nOptional fine-art print add-on",
     6000, "1-2 weeks", "1-2 wks", None, "Secure download", False, "purple"),
    (3, "Pencil sketch", "sketch", "Graphite on archival paper",
     "Graphite on archival paper. Quiet, detailed, timeless.", "", 4000, "1 week", "1 wk",
     None, None, False, "stone"),
    (4, "Caricature", "Caricature", "The gift that gets framed",
     "Playful, gift-ready portraits for birthdays, weddings and farewells.", "", 3000, "5 days",
     "5 days", None, None, False, "terracotta"),
    (5, "Concept art", "art", "Worlds & characters for games and film",
     "Environments, characters and key frames for games, films and ads. 15+ years in animation and VFX "
     "pipelines. Quoted per project, NDA-friendly.", "", None, "Quoted per project", "quote",
     None, None, True, "indigo"),
]


def _seed_all():
    cats = {n: Category(name=n, slug=n.lower().replace(" ", "-"))
            for n in ["Originals", "Made to order", "Digital"]}
    db.session.add_all(cats.values())
    db.session.add_all(_paintings(cats))

    for n, name, accent, tag, desc, bullets, price, ta, st, sizes, delivery, quote, mood in SERVICES:
        db.session.add(Service(
            number=n, name=name, accent_word=accent if accent != "Caricature" else None,
            slug=name.lower().replace(" ", "-"), tagline=tag, description=desc, bullets=bullets,
            from_price=price, turnaround=ta, short_time=st, sizes=sizes, delivery=delivery,
            quote_only=quote, mood=mood, sort=n))

    db.session.add_all([
        Testimonial(quote="[Real buyer quote]", author="[Name], [City]", detail="Family portrait", sort=1),
        Testimonial(quote="[Real buyer quote]", author="[Name], [City]", detail="Caricature gift", sort=2),
        Testimonial(quote="[Real client quote]", author="[Studio]", detail="Concept art", sort=3),
        FAQ(question="How does the token payment work?", sort=1,
            answer="You pay a small token to book Ram's time. He confirms the final price and dates within "
                   "48 hours. The balance is due only after you approve the finished piece."),
        FAQ(question="Can I change things after the sketch?", sort=2,
            answer="[Answer to be supplied by Ram: revisions included after the sketch.]"),
        FAQ(question="Do you ship outside Pune?", sort=3,
            answer="[Answer to be supplied by Ram: shipping coverage.]"),
        FAQ(question="What if I am not happy?", sort=4,
            answer="[Answer to be supplied by Ram: refund and revision policy.]"),
        FAQ(question="Can I use a digital painting commercially?", sort=5,
            answer="[Answer to be supplied by Ram: licensing.]"),
        Coupon(code="WELCOME10", kind="percent", value=10),
    ])

    J = JournalPost
    db.session.add_all([
        J(title="How a custom painting comes", accent_word="to life", slug="how-a-custom-painting-comes-to-life",
          category="Process", featured=True, read_minutes=8, mood="paper",
          excerpt="[From your first message to the day it's hung: Ram walks through the brief, the sketch, "
                  "the layers of paint and the packing table.]"),
        J(title="Why I paint in indigo and gold", slug="why-i-paint-in-indigo-and-gold", category="Stories",
          read_minutes=5, mood="navy",
          excerpt="[Where the palette comes from: temple lamps, monsoon skies and years of film colour grading.]"),
        J(title="Choosing the right size for your wall", slug="choosing-the-right-size", category="Guides",
          read_minutes=4, mood="dusk",
          excerpt="[A simple guide to sizes, sofas and sightlines, with a printable cheat sheet.]"),
        J(title="From VFX studios to canvas", slug="from-vfx-studios-to-canvas", category="Stories",
          read_minutes=7, mood="gold",
          excerpt="[Fifteen years of concept art, and what they taught about painting.]"),
        J(title="Caring for an acrylic painting", slug="caring-for-an-acrylic-painting", category="Guides",
          read_minutes=3, mood="navy",
          excerpt="[Light, dust, humidity and framing: keep it looking new for decades.]"),
        J(title="Choosing a frame for your painting", slug="choosing-a-frame", category="Guides",
          read_minutes=4, mood="terracotta",
          excerpt="[Wood, black or no frame: what suits which painting and which wall.]"),
        J(title="A week at the easel", slug="a-week-at-the-easel", category="Process",
          read_minutes=4, mood="teal",
          excerpt="[Time-lapse photos from one custom painting, day by day.]"),
    ])
    db.session.flush()
    from datetime import datetime as _dt, timedelta as _td
    for n, post in enumerate(JournalPost.query.order_by(JournalPost.id).all()):
        post.published_at = _dt.utcnow() - _td(days=n)  # first listed = newest

    PI = PortfolioItem
    db.session.add_all([
        PI(title="Shiva, Blue Hour", category="Painting", caption="Acrylic on canvas · 20×30 in · 2026",
           mood="navy", ratio="41x46", col=1, sort=1),
        PI(title="Monsoon Ghats", category="Painting", caption="Watercolour · custom painting",
           mood="teal", ratio="41x40", col=1, sort=2),
        PI(title="Terracotta Sun", category="Digital", caption="Digital · print edition",
           mood="terracotta", ratio="41x36", col=1, sort=3),
        PI(title="Fort at First Light", category="Concept art", caption="Concept art · game environment",
           mood="gold", ratio="41x28", col=2, sort=4),
        PI(title="Neon Dusk", category="Digital", caption="Digital painting · album cover",
           mood="purple", ratio="41x30", col=2, sort=5),
        PI(title="Temple at Dusk", category="Painting", caption="Acrylic · private collection",
           mood="dusk", ratio="41x30", col=2, sort=6),
        PI(title="Temple Study", category="Sketch", caption="Graphite on paper · 11.7×16.5 in",
           mood="stone", ratio="41x38", col=3, sort=7),
        PI(title="Golden Orbit", category="Painting", caption="Gold leaf & acrylic · 24×24 in",
           mood="navy", ratio="41x34", col=3, sort=8),
    ])
    db.session.commit()


def register_cli(app):
    @app.cli.command("seed")
    @click.option("--force", is_flag=True, help="Wipe catalogue/content tables first.")
    def seed(force):
        """Load SAMPLE data for development (prices and bracketed text are placeholders)."""
        if force and os.environ.get("FLASK_ENV") == "production" and not current_app.testing:
            raise click.ClickException("Refusing to wipe the catalogue on a production server.")
        if Painting.query.first():
            if not force:
                click.echo("Data already present; use --force to reseed.")
                return
            if Order.query.first() or CommissionRequest.query.first():
                raise click.ClickException("This database has orders or custom paintings, which point at the "
                                           "catalogue. Reseeding would destroy them; nothing was changed.")
            for model in (CartItem, WishlistItem, Painting, Category, Service, Testimonial, FAQ, Coupon,
                          JournalPost, PortfolioItem):
                model.query.delete()
            db.session.commit()
        _seed_all()
        click.echo("Seeded SAMPLE data.")

    @app.cli.command("erase-person")
    @click.option("--email", prompt=True)
    @click.option("--include-orders", is_flag=True, help="Also remove contact/delivery details from their orders.")
    @click.option("--force", is_flag=True, help="Go ahead even if an order or custom painting is in progress.")
    @click.option("--yes", is_flag=True, help="Actually do it. Without this, only show what is held.")
    def erase_person(email, include_orders, force, yes):
        """Delete (or, where order records must stay, anonymise) everything held about one person."""
        from .services import privacy
        info = privacy.summary(email)
        click.echo(f"Account: {info['user'].name if info['user'] else 'none'} | paid orders: {info['paid_orders']} | "
                   f"custom paintings: {info['commissions']} | enquiries: {info['enquiries']} | "
                   f"newsletter: {'yes' if info['subscribed'] else 'no'}")
        if info["in_progress"]:
            click.echo("In progress: " + "; ".join(info["in_progress"]))
        if not yes:
            click.echo("Nothing changed. Add --yes to erase" + (" (this person has records, so the account would be "
                       "anonymised)." if info["keeps_records"] else "."))
            return
        try:
            for line in privacy.erase_person(email, include_orders=include_orders, force=force):
                click.echo(" - " + line)
        except privacy.PrivacyError as exc:
            raise click.ClickException(str(exc))

    @app.cli.command("cleanup-old-data")
    @click.option("--apply", is_flag=True, help="Actually delete. Without this, only count.")
    def cleanup_old_data(apply):
        """Delete enquiries past their retention period and anonymise old orders. Run by hand; nothing is scheduled."""
        from .services import privacy
        cfg = current_app.config
        n = privacy.delete_old_enquiries(apply=apply)
        o = privacy.anonymise_old_orders(apply=apply)
        verb = "Deleted" if apply else "Would delete"
        click.echo(f"{verb} {n} contact enquiries older than {cfg['ENQUIRY_RETENTION_DAYS']} days.")
        click.echo(f"{'Anonymised' if apply else 'Would anonymise'} {o} orders older than "
                   f"{cfg['ORDER_RETENTION_DAYS']} days.")
        if not apply:
            click.echo("Nothing changed. Add --apply to do it.")

    @app.cli.command("reset-password")
    @click.option("--email", prompt=True)
    @click.password_option()
    def reset_password(email, password):
        """Set a new password for any user (for example, when someone forgets theirs)."""
        user = User.query.filter_by(email=email.strip().lower()).first()
        if user is None:
            raise click.ClickException(f"No user with email {email}.")
        if len(password) < 8:
            raise click.ClickException("Use at least 8 characters.")
        user.set_password(password)
        db.session.commit()
        click.echo(f"Password updated for {user.email}.")

    @app.cli.command("create-admin")
    @click.option("--email", prompt=True)
    @click.option("--name", default="Admin")
    @click.password_option()
    def create_admin(email, name, password):
        """Create (or promote) an admin user."""
        if len(password) < 8:
            raise click.ClickException("Use at least 8 characters.")
        email = email.strip().lower()
        user = User.query.filter_by(email=email).first() or User(email=email, name=name)
        user.role = "admin"
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        click.echo(f"Admin ready: {email}")
