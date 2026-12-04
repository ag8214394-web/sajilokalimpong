import os
from . import whatsapp
import secrets
import time
from flask import Blueprint, jsonify, session, g
from werkzeug.security import generate_password_hash, check_password_hash
from .database import IntegrityError, get_db, public_user
from .security import (APIError, body, text, email, optional_email, phone, phone_key, password, integer,
                       login, csrf_token, check_login_limit, verify_password, require_role)

auth = Blueprint("auth", __name__, url_prefix="/sajilo-api")


@auth.get("/session")
def get_session():
    return jsonify(user=public_user(g.user), csrf=csrf_token())


@auth.post("/auth/register")
def register():
    data = body()
    role = data.get("role")
    if role not in ("customer", "provider"):
        raise APIError("Choose a customer or service provider account.")
    if role == "provider":
        raise APIError("Provider applications must include identity consent and a private ID upload. Use the provider application form.")
    name = text(data, "name", 2, 100)
    mobile = phone(data, "mobile")
    key = phone_key(mobile)
    address = email(data) if role == "provider" else optional_email(data)
    secret = password(data)
    check_login_limit(key, "register")
    profile = None
    db = get_db()
    if role == "provider":
        category_id = integer(data, "category_id")
        if not db.execute("SELECT id FROM categories WHERE id=?", (category_id,)).fetchone():
            raise APIError("Choose an available service category.")
        profile = (category_id, text(data, "city", 2, 100),
                   integer(data, "experience", 0, 60), text(data, "bio", 0, 1500, ""))
    hashed = generate_password_hash(secret)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute("""
                INSERT INTO users(name,email,mobile,phone_key,password_hash,role,status)
                VALUES (?,?,?,?,?,?,?)
            """, (name, address, mobile, key, hashed, role, "pending" if profile else "approved"))
            uid = cursor.lastrowid
            if profile:
                db.execute("INSERT INTO provider_profiles(user_id,category_id,city,experience,bio) VALUES (?,?,?,?,?)",
                           (uid, *profile))
            elif data.get("referral_code"):
                from .referrals import attach_signup
                attach_signup(db, uid, data)
    except IntegrityError:
        raise APIError("An account with this mobile number or email already exists.", 409)
    row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if role == "customer":
        result = login(row)
        message = "Your customer account is ready."
    else:
        result = public_user(row)
        message = "Application submitted. You can sign in after the owner approves your registration."
    return jsonify(user=result, message=message), 201


@auth.post("/auth/login")
def sign_in():
    data = body()
    identifier = text(data, "identifier" if "identifier" in data else "email", 3, 254)
    secret = password(data, minimum=1)
    role = data.get("role")
    if role not in ("customer", "provider"):
        raise APIError("Choose the correct sign-in portal.")
    check_login_limit(identifier)
    if "@" in identifier:
        row = get_db().execute("SELECT * FROM users WHERE lower(email)=lower(?) AND role=?",
                               (identifier, role)).fetchone()
    else:
        row = get_db().execute("SELECT * FROM users WHERE phone_key=? AND role=?",
                               (phone_key(identifier), role)).fetchone()
    if not verify_password(row, secret):
        raise APIError("Mobile number, email or password is incorrect.", 401)
    if row["status"] == "pending":
        raise APIError("Your provider application is awaiting owner approval.", 403)
    if row["status"] == "rejected":
        raise APIError("Your provider application was rejected. Contact the marketplace owner.", 403)
    return jsonify(user=login(row))


@auth.post("/auth/logout")
def logout():
    if g.user and g.user["role"] == "provider":
        with get_db() as db:
            # Match the booking-then-tracking lock order used by GPS updates.
            db.execute("SELECT id FROM bookings WHERE provider_id=? ORDER BY id FOR UPDATE",
                       (g.user["id"],)).fetchall()
            db.execute("""UPDATE booking_tracking SET sharing=FALSE,state='stopped',latitude=NULL,
                          longitude=NULL,accuracy=NULL,share_until=NULL,reason='Provider signed out.'
                          WHERE provider_id=?""", (g.user["id"],))
    session.clear()
    csrf_token()
    return jsonify(message="Signed out.")


@auth.post("/owner/login")
def owner_login():
    data = body()
    username = text(data, "username", 1, 100).lower()
    secret = password(data, minimum=1)
    check_login_limit(username, "owner")
    row = get_db().execute("SELECT * FROM users WHERE lower(email)=lower(?) AND role='admin'", (username,)).fetchone()
    if not verify_password(row, secret):
        raise APIError("Username or password is incorrect.", 401)
    return jsonify(user=login(row))


@auth.post("/owner/password")
@require_role("admin", password_change=True)
def change_password():
    data = body()
    old = password(data, "current_password", minimum=1)
    new = password(data, "new_password", minimum=12)
    if not verify_password(g.user, old):
        raise APIError("Current password is incorrect.", 401)
    if new == old or new == "ChangeMe123" or new.lower() in {"changeme123456", "password123456"}:
        raise APIError("Choose a new, unique owner password.")
    with get_db() as db:
        db.execute("UPDATE users SET password_hash=?,must_change_password=0,auth_version=auth_version+1 WHERE id=?",
                   (generate_password_hash(new), g.user["id"]))
    row = get_db().execute("SELECT * FROM users WHERE id=?", (g.user["id"],)).fetchone()
    return jsonify(user=login(row), message="Owner password updated.")

@auth.post("/auth/reset/request")
def request_reset_code():
    """Send a 6-digit reset code to the account's WhatsApp number (same response whether or not it exists)."""
    data = body()
    identifier = text(data, "identifier", 3, 254)
    role = data.get("role")
    if role not in ("customer", "provider"):
        raise APIError("Choose the correct portal.")
    if not whatsapp.configured():
        raise APIError("Automatic codes are not available right now. Ask Sajilo admin on WhatsApp.", 503)
    check_login_limit(identifier, "resetreq")
    db = get_db()
    if "@" in identifier:
        row = db.execute("SELECT id,phone_key FROM users WHERE lower(email)=lower(?) AND role=?", (identifier, role)).fetchone()
    else:
        row = db.execute("SELECT id,phone_key FROM users WHERE phone_key=? AND role=?", (phone_key(identifier), role)).fetchone()
    if row and row["phone_key"]:
        code = f"{secrets.randbelow(1000000):06d}"
        with db:
            db.execute("""INSERT INTO password_resets(user_id,code_hash,expires_at) VALUES (?,?,?)
                          ON CONFLICT (user_id) DO UPDATE SET code_hash=EXCLUDED.code_hash,expires_at=EXCLUDED.expires_at""",
                       (row["id"], generate_password_hash(code), int(time.time()) + 600))
        whatsapp.send_otp(row["phone_key"], code)
    return jsonify(message="If this account exists, a 6-digit code was sent on WhatsApp. It is valid for 10 minutes.")


@auth.post("/auth/reset")
def reset_with_code():
    """Customer/provider sets a new password using the 6-digit code the Sajilo admin gave them."""
    data = body()
    identifier = text(data, "identifier", 3, 254)
    role = data.get("role")
    if role not in ("customer", "provider"):
        raise APIError("Choose the correct portal.")
    code = str(data.get("code") or "").strip()
    new = password(data, "new_password")
    check_login_limit(identifier, "reset")
    db = get_db()
    with db:
        if "@" in identifier:
            row = db.execute("SELECT id FROM users WHERE lower(email)=lower(?) AND role=?", (identifier, role)).fetchone()
        else:
            row = db.execute("SELECT id FROM users WHERE phone_key=? AND role=?", (phone_key(identifier), role)).fetchone()
        reset = row and db.execute("SELECT * FROM password_resets WHERE user_id=?", (row["id"],)).fetchone()
        if not reset or reset["expires_at"] < int(time.time()) or not check_password_hash(reset["code_hash"], code):
            raise APIError("The reset code is wrong or expired. Ask Sajilo admin for a new one.", 403)
        db.execute("UPDATE users SET password_hash=?,auth_version=auth_version+1 WHERE id=?",
                   (generate_password_hash(new), row["id"]))
        db.execute("DELETE FROM password_resets WHERE user_id=?", (row["id"],))
    return jsonify(message="Password changed. You can log in now.")


@auth.post("/owner/recover")
def owner_recover():
    """Admin forgot password: needs the private ADMIN_RECOVERY_KEY secret held by the site owner."""
    data = body()
    configured = os.environ.get("ADMIN_RECOVERY_KEY", "")
    if len(configured) < 12:
        raise APIError("Admin recovery is not set up on this server.", 503)
    check_login_limit("admin", "recover")
    new = password(data, "new_password", minimum=12)
    if not secrets.compare_digest(str(data.get("key") or ""), configured):
        raise APIError("Recovery key is incorrect.", 403)
    if new == "ChangeMe123" or new.lower() in {"changeme123456", "password123456"}:
        raise APIError("Choose a new, unique owner password.")
    with get_db() as db:
        db.execute("UPDATE users SET password_hash=?,must_change_password=0,auth_version=auth_version+1 WHERE role='admin'",
                   (generate_password_hash(new),))
    return jsonify(message="Owner password updated. Sign in with the new password.")
