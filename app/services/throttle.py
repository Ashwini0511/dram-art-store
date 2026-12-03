"""Brute-force and spam protection.

Login: after N wrong passwords for an (email, IP) pair, or many more from one IP across different
emails, further attempts are blocked for a while. Public forms: a simple cap per IP.

In memory, so it is per server process; with several worker processes the effective limit is N per
worker (still a strong brake). Move to Redis if you scale out."""
import threading
import time
from functools import wraps

from flask import abort, current_app, request

_lock = threading.Lock()
_hits = {}  # key -> (window in seconds, [timestamps])
_MAX_KEYS = 5000


def _recent(key, window, now):
    items = [t for t in _hits.get(key, (window, []))[1] if now - t < window]
    if items:
        _hits[key] = (window, items)
    else:
        _hits.pop(key, None)
    return items


def _add(key, window, now):
    if len(_hits) >= _MAX_KEYS:  # forget expired keys so random emails can't grow memory for ever
        for old in list(_hits):
            _recent(old, _hits[old][0], now)
    _hits[key] = (window, _recent(key, window, now) + [now])


def _login_window():
    return current_app.config["LOGIN_LOCKOUT_MINUTES"] * 60


def _pair(email, ip):
    return ("login", email.strip().lower(), ip or "")


def is_blocked(email, ip):
    cfg = current_app.config
    with _lock:
        now, window = time.time(), _login_window()
        return (len(_recent(_pair(email, ip), window, now)) >= cfg["LOGIN_MAX_FAILURES"]
                or len(_recent(("login-ip", ip or ""), window, now)) >= cfg["LOGIN_MAX_FAILURES_PER_IP"])


def record_failure(email, ip):
    with _lock:
        now, window = time.time(), _login_window()
        _add(_pair(email, ip), window, now)
        _add(("login-ip", ip or ""), window, now)


def reset(email, ip):
    with _lock:
        _hits.pop(_pair(email, ip), None)


def limit_posts(bucket, limit, minutes):
    """Decorator: at most `limit` POSTs to this view per IP in `minutes`."""
    def wrap(view):
        @wraps(view)
        def guarded(*args, **kwargs):
            if request.method == "POST" and current_app.config["RATE_LIMITS_ENABLED"]:
                key, window = (bucket, request.remote_addr or ""), minutes * 60
                with _lock:
                    now = time.time()
                    if len(_recent(key, window, now)) >= limit:
                        abort(429)
                    _add(key, window, now)
            return view(*args, **kwargs)
        return guarded
    return wrap


def clear_all():  # used by tests
    with _lock:
        _hits.clear()
