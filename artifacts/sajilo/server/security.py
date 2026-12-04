"""Session authentication, CSRF enforcement and bounded input validation."""
import hashlib
import math
import re
import secrets
import time
from functools import wraps
from flask import g, request, session, jsonify
from werkzeug.security import check_password_hash
from .database import get_db, public_user


class APIError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise APIError("Send a valid JSON object.")
    return data


def text(data, key, minimum=1, maximum=255, default=None):
    value = data.get(key, default)
    if not isinstance(value, str):
        raise APIError(f"{key.replace('_', ' ').capitalize()} is required.")
    value = value.strip()
    if not minimum <= len(value) <= maximum:
        raise APIError(f"{key.replace('_', ' ').capitalize()} must be {minimum}–{maximum} characters.")
    return value


def integer(data, key, minimum=1, maximum=2**31 - 1):
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise APIError(f"Invalid {key.replace('_', ' ')}.")
    try:
        value = int(value)
    except (ValueError, TypeError, OverflowError):
        raise APIError(f"Invalid {key.replace('_', ' ')}.")
    if not minimum <= value <= maximum:
        raise APIError(f"Invalid {key.replace('_', ' ')}.")
    return value


def number(data, key, minimum, maximum):
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (float, int, str)):
        raise APIError(f"Select a valid {key.replace('_', ' ')}.")
    try:
        value = float(value)
    except (ValueError, TypeError, OverflowError):
        raise APIError(f"Invalid {key.replace('_', ' ')}.")
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise APIError(f"Invalid {key.replace('_', ' ')}.")
    return value


def phone(data, key):
    value = text(data, key, 7, 22)
    if not re.fullmatch(r"\+?[\d ()-]{7,22}", value) or not 7 <= len(re.sub(r"\D", "", value)) <= 15:
        raise APIError("Enter a valid contact number.")
    return value


def phone_key(value):
    """Normalised digits used to identify an account by mobile number (India default +91)."""
    digits = re.sub(r"\D", "", value or "").lstrip("0")
    return "91" + digits if len(digits) == 10 else digits


def optional_email(data):
    if not str(data.get("email") or "").strip():
        return None
    return email(data)


def email(data):
    value = text(data, "email", 3, 254).lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
        raise APIError("Enter a valid email address.")
    return value


def password(data, key="password", minimum=8):
    value = data.get(key)
    if not isinstance(value, str) or not minimum <= len(value) <= 128:
        raise APIError(f"Password must be {minimum}–128 characters.")
    return value


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def load_user():
    g.user = None
    # The public, read-only directory must remain available even if an old
    # session cannot be looked up. It exposes no account or marketplace data.
    if request.endpoint == "emergency_page" and request.method in {"GET", "HEAD"}:
        return
    # Only this exact endpoint uses Meta HMAC authentication instead of session/CSRF.
    if request.endpoint in (
        "whatsapp_webhook.verify", "whatsapp_webhook.receive", "payments.razorpay_webhook",
    ):
        return
    if session.get("uid") is not None:
        row = get_db().execute("SELECT * FROM users WHERE id=?", (session["uid"],)).fetchone()
        if row and row["status"] == "approved" and row["auth_version"] == session.get("version"):
            g.user = row
        else:
            session.clear()
    if request.path.startswith("/sajilo-api") and request.method in {"POST", "PATCH", "DELETE", "PUT"}:
        expected = session.get("csrf", "")
        provided = request.headers.get("X-CSRF-Token", "")
        if not expected or not secrets.compare_digest(expected, provided):
            raise APIError("Your session expired. Refresh the page and try again.", 403)


def login(row):
    session.clear()
    session.permanent = True
    session["uid"] = row["id"]
    session["version"] = row["auth_version"]
    csrf_token()
    return public_user(row)


def require_role(*roles, password_change=False):
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            if not g.user:
                raise APIError("Please sign in to continue.", 401)
            if g.user["role"] not in roles:
                raise APIError("You do not have permission to access this resource.", 403)
            if g.user["role"] == "admin" and g.user["must_change_password"] and not password_change:
                raise APIError("Change the default owner password before managing Sajilo.", 403)
            return function(*args, **kwargs)
        return wrapped
    return decorate


def check_login_limit(identity, namespace="login"):
    # Both identity and IP limits: changing email cannot bypass the IP limit.
    now = int(time.time())
    ip = request.remote_addr or "unknown"
    keys = [
        (hashlib.sha256(f"{namespace}:identity:{identity.lower()}".encode()).hexdigest(), 10),
        (hashlib.sha256(f"{namespace}:ip:{ip}".encode()).hexdigest(), 40),
    ]
    db = get_db()
    db.execute("DELETE FROM login_attempts WHERE attempted_at<?", (now - 900,))
    for key, limit in keys:
        count = db.execute("SELECT COUNT(*) FROM login_attempts WHERE key=? AND attempted_at>?",
                           (key, now - 900)).fetchone()[0]
        if count >= limit:
            db.commit()
            raise APIError("Too many attempts. Try again in 15 minutes.", 429)
    for key, _limit in keys:
        db.execute("INSERT INTO login_attempts VALUES (?,?)", (key, now))
    db.commit()


def verify_password(row, value):
    # Always perform a costly hash check, including unknown identities.
    from flask import current_app
    target = row["password_hash"] if row else current_app.config["DUMMY_PASSWORD_HASH"]
    return check_password_hash(target, value) and row is not None