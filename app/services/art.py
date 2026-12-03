"""Placeholder artwork. Real uploads are served from /uploads; until then, a clearly
labelled generated SVG stands in (NOT final artwork)."""
import os

from flask import current_app, url_for
from markupsafe import escape

# mood -> (bottom, top, accent)
PALETTES = {
    "navy": ("#141A3A", "#2E3F8F", "#E0B35A"),
    "gold": ("#2A3070", "#EBD59A", "#8A92C8"),
    "dusk": ("#141A3A", "#9A7430", "#F2D27A"),
    "terracotta": ("#B8552A", "#E88A4A", "#F2D27A"),
    "teal": ("#1F4545", "#8DB5B0", "#C9973A"),
    "purple": ("#E0735A", "#5A3A8A", "#F2D27A"),
    "stone": ("#CFCAC0", "#EFECE4", "#8A8A8A"),
    "indigo": ("#2A3070", "#B9B2A4", "#8A92C8"),
    "paper": ("#D9CFBB", "#EAE3D3", "#C9973A"),
}

_PAPER_RECTS = [(.08, .12, .08, .22, "#E0B35A", -12), (.30, .30, .12, .18, "#4A5590", 20),
                (.55, .15, .10, .30, "#4A5590", 35), (.20, .62, .22, .10, "#E0B35A", -25),
                (.62, .60, .20, .08, "#D9784A", 5), (.82, .45, .08, .26, "#D9784A", -15)]


def art_url(obj=None, mood="navy", label=None, ratio="4x5"):
    """URL for obj.image if set, otherwise a generated placeholder SVG."""
    image = getattr(obj, "image", None)
    if image:
        return url_for("main.uploaded_file", filename=image)
    mood = getattr(obj, "colour_mood", None) or getattr(obj, "mood", None) or mood
    ratio = getattr(obj, "ratio", None) or ratio
    label = label or getattr(obj, "title", None) or getattr(obj, "name", None) or "Artwork"
    return url_for("main.placeholder_art", mood=mood, label=label, ratio=ratio)


def ram_photo_url():
    """Ram's photo if static/img/ram.jpg exists, otherwise a labelled placeholder."""
    path = os.path.join(current_app.static_folder, "img", "ram.jpg")
    if os.path.exists(path):
        return url_for("static", filename="img/ram.jpg")
    return url_for("main.placeholder_art", mood="stone", label="Photo of Ram", ratio="4x5")


def placeholder_svg(mood, label, ratio="4x5"):
    try:
        rw, rh = (int(x) for x in ratio.split("x"))
        if not (0 < rw <= 100 and 0 < rh <= 100):
            raise ValueError
    except ValueError:
        rw, rh = 4, 5
    w, h = 800, int(800 * rh / rw)
    a, b, c = PALETTES.get(mood, PALETTES["navy"])
    label = str(escape("".join(ch for ch in label if ch.isprintable())[:40]))  # cut first: never split "&amp;"
    deco = ""
    if mood == "paper":
        deco = "".join(
            f'<rect x="{x*w:.0f}" y="{y*h:.0f}" width="{rw_*w:.0f}" height="{rh_*h:.0f}" fill="{col}" '
            f'transform="rotate({rot} {x*w:.0f} {y*h:.0f})" opacity=".85"/>'
            for x, y, rw_, rh_, col, rot in _PAPER_RECTS)
    else:
        r = min(w, h) * 0.17
        deco = (f'<circle cx="{w*.5}" cy="{h*.42}" r="{r}" fill="none" stroke="{c}" '
                f'stroke-width="{r*0.22}" opacity=".85"/>')
    ink = "#3a3a3a" if mood in ("stone", "paper", "gold") else "#fff"
    fs = max(w * 0.045, 18)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" preserveAspectRatio="xMidYMid slice">
<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{b}"/><stop offset="1" stop-color="{a}"/></linearGradient></defs>
<rect width="{w}" height="{h}" fill="url(#g)"/>{deco}
<text x="50%" y="{h-fs*2.6:.0f}" text-anchor="middle" font-family="Georgia,serif" font-size="{fs:.0f}" fill="{ink}" opacity=".9">{label}</text>
<text x="50%" y="{h-fs*1.5:.0f}" text-anchor="middle" font-family="sans-serif" font-size="{fs*.45:.0f}" letter-spacing="3" fill="{ink}" opacity=".55">PLACEHOLDER ART</text>
</svg>"""
