"""Small request helpers shared by the blueprints."""
from urllib.parse import urljoin, urlparse

from flask import flash, request, url_for


def local_path(target):
    """Path (+query) of `target` if it points at this site, otherwise None.

    Rejects the look-alikes that browsers treat as another host: '//evil.example', backslashes and
    control characters."""
    if not target or "\\" in target or any(ord(ch) < 32 for ch in target):
        return None
    host = urlparse(request.host_url)
    dest = urlparse(urljoin(request.host_url, target))
    if dest.scheme not in ("http", "https") or dest.netloc != host.netloc:
        return None
    path = dest.path or "/"
    if path.startswith("//"):
        return None
    return path + (f"?{dest.query}" if dest.query else "")


def safe_next(target, fallback="main.home"):
    """Where to redirect: `target` if it is on this site, else the fallback endpoint."""
    return local_path(target) or url_for(fallback)


def flash_errors(form, first_only=False):
    for errors in form.errors.values():
        flash(errors[0], "error")
        if first_only:
            return


def wants_json():
    """True for the fetch() calls made by the page scripts."""
    return (request.is_json or request.headers.get("X-Requested-With") == "fetch"
            or request.accept_mimetypes.best == "application/json")
