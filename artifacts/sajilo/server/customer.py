"""Customer-owned profile, saved choices, history details and safe repeat booking."""
import secrets
import time
from datetime import date
from flask import Blueprint, Response, g, jsonify, request
from .database import get_db, categories, provider_record, BOOKING_SELECT, booking_data
from .security import APIError, body, text, integer, phone, phone_key, require_role, check_login_limit
from . import customer_storage as storage

customer = Blueprint("customer", __name__, url_prefix="/sajilo-api")


def lock_customer(db):
    row = db.execute("SELECT role,status FROM users WHERE id=? FOR UPDATE", (g.user["id"],)).fetchone()
    if not row or row["role"] != "customer" or row["status"] != "approved":
        raise APIError("Your account is no longer active. Please sign in again.", 401)


def profile_data():
    db = get_db()
    row = db.execute("""SELECT u.name,u.mobile,u.email,p.date_of_birth,p.photo_version
                        FROM users u LEFT JOIN customer_profiles p ON p.user_id=u.id WHERE u.id=?""",
                     (g.user["id"],)).fetchone()
    return {
        "name": row["name"], "mobile": row["mobile"], "email": row["email"],
        "date_of_birth": row["date_of_birth"].isoformat() if row["date_of_birth"] else None,
        "photo_url": "/sajilo-api/customer/profile/photo?v=" + row["photo_version"] if row["photo_version"] else None,
    }


@customer.get("/customer/profile")
@require_role("customer")
def profile():
    return jsonify(profile_data())


@customer.patch("/customer/profile")
@require_role("customer")
def update_profile():
    data = body()
    if set(data) - {"name", "date_of_birth"} or not data:
        raise APIError("Only name and date of birth can be edited here. Contact support to change sign-in details.")
    name = text(data, "name", 2, 100) if "name" in data else g.user["name"]
    db = get_db()
    with db:
        lock_customer(db)
        db.execute("UPDATE users SET name=? WHERE id=?", (name, g.user["id"]))
        if "date_of_birth" in data:
            raw = data["date_of_birth"]
            try:
                if raw is not None and not isinstance(raw, str):
                    raise ValueError()
                dob = date.fromisoformat(raw) if raw else None
                if dob and dob.isoformat() != raw:
                    raise ValueError()
                if dob and (dob > date.today() or dob.year < 1900):
                    raise ValueError()
            except (ValueError, TypeError):
                raise APIError("Enter a valid date of birth between 1900 and today.")
            db.execute("""INSERT INTO customer_profiles(user_id,date_of_birth) VALUES (?,?)
                          ON CONFLICT(user_id) DO UPDATE SET date_of_birth=EXCLUDED.date_of_birth""",
                       (g.user["id"], dob))
    return jsonify(profile_data())


@customer.post("/customer/profile/photo-upload")
@require_role("customer")
def request_photo_upload():
    data = body()
    size = integer(data, "size", 1, storage.MAX_PHOTO_BYTES)
    kind = data.get("content_type")
    if kind not in storage.CONTENT_TYPES:
        raise APIError("Choose a PNG, JPEG or WebP photo up to 1 MB.")
    check_login_limit(f"photo:{g.user['id']}", "upload")
    token = secrets.token_hex(20)
    path = storage.object_path("pending/" + token)
    url = storage.signed_url(path, "PUT")
    db = get_db()
    with db:
        lock_customer(db)
        db.execute("""INSERT INTO customer_photo_uploads(id,customer_id,object_path,content_type,size_bytes,expires_at)
                      VALUES (?,?,?,?,?,?)""", (token, g.user["id"], path, kind, size, int(time.time()) + 180))
    storage.cleanup(db)
    return jsonify(upload_id=token, upload_url=url), 201


@customer.post("/customer/profile/photo")
@require_role("customer")
def finish_photo():
    token = text(body(), "upload_id", 40, 40)
    db = get_db()
    # Lock the customer and upload for the entire finalize transaction: deletion,
    # concurrent finalizes and replacement cannot revive or orphan a profile.
    with db:
        lock_customer(db)
        pending = db.execute("""SELECT * FROM customer_photo_uploads
                                WHERE id=? AND customer_id=? FOR UPDATE""", (token, g.user["id"])).fetchone()
        if not pending or pending["expires_at"] <= int(time.time()):
            raise APIError("Photo upload expired. Please select it again.", 409)
        raw = storage.download(pending["object_path"])
        if len(raw) != pending["size_bytes"]:
            raise APIError("Photo size does not match. Please select the image again.")
        cleaned = storage.sanitized_image(raw)
        version = secrets.token_hex(16)
        final_path = storage.object_path("profiles/" + version + ".jpg")
        # An orphan cleanup entry is committed separately before object creation.
        # Queue is removed atomically once the new profile pointer is committed.
        from .database import connect
        with connect() as cleanup_db:
            storage.queue_delete(cleanup_db, final_path, int(time.time()) + 3600)
        storage.upload_validated(final_path, cleaned)
        old = db.execute("SELECT photo_path FROM customer_profiles WHERE user_id=?", (g.user["id"],)).fetchone()
        db.execute("""INSERT INTO customer_profiles(user_id,photo_path,photo_version) VALUES (?,?,?)
                      ON CONFLICT(user_id) DO UPDATE SET photo_path=EXCLUDED.photo_path,photo_version=EXCLUDED.photo_version""",
                   (g.user["id"], final_path, version))
        if old:
            storage.queue_delete(db, old["photo_path"])
        storage.queue_delete(db, pending["object_path"], pending["expires_at"])
        db.execute("DELETE FROM customer_photo_uploads WHERE id=?", (token,))
        db.execute("DELETE FROM storage_deletions WHERE object_path=?", (final_path,))
    storage.cleanup(db)
    return jsonify(profile_data())


@customer.get("/customer/profile/photo")
@require_role("customer")
def get_photo():
    row = get_db().execute("SELECT photo_path FROM customer_profiles WHERE user_id=?", (g.user["id"],)).fetchone()
    if not row or not row["photo_path"]:
        raise APIError("Profile photo not found.", 404)
    response = Response(storage.download(row["photo_path"]), mimetype="image/jpeg")
    response.headers["Cache-Control"] = "private, no-store"
    return response


@customer.delete("/customer/profile/photo")
@require_role("customer")
def remove_photo():
    db = get_db()
    with db:
        lock_customer(db)
        row = db.execute("SELECT photo_path FROM customer_profiles WHERE user_id=?", (g.user["id"],)).fetchone()
        if row:
            storage.queue_delete(db, row["photo_path"])
            db.execute("UPDATE customer_profiles SET photo_path=NULL,photo_version=NULL WHERE user_id=?", (g.user["id"],))
    storage.cleanup(db)
    return jsonify(profile_data())


def favorite_data():
    db, uid = get_db(), g.user["id"]
    service_ids = {r["category_id"] for r in db.execute("SELECT category_id FROM customer_favorite_services WHERE customer_id=?", (uid,))}
    services = [c for c in categories() if c["id"] in service_ids]
    providers = []
    for row in db.execute("SELECT * FROM customer_favorite_providers WHERE customer_id=? ORDER BY id DESC", (uid,)):
        provider = provider_record(row["provider_id"]) if row["provider_id"] else None
        available = bool(provider and provider["status"] == "approved")
        providers.append({"favorite_id": row["id"], "available": available,
                          "provider": provider if available else None,
                          "name": provider["name"] if available else row["name_snapshot"]})
    frequent = db.execute("""SELECT category_id,COUNT(*) AS booking_count FROM bookings
                            WHERE customer_id=? AND status!='Cancelled'
                            GROUP BY category_id ORDER BY COUNT(*) DESC,MAX(id) DESC LIMIT 6""", (uid,)).fetchall()
    by_id = {c["id"]: c for c in categories()}
    return {"services": services, "providers": providers,
            "frequent_services": [{**by_id[r["category_id"]], "booking_count": r["booking_count"]} for r in frequent if r["category_id"] in by_id]}


@customer.get("/customer/favorites")
@require_role("customer")
def favorites():
    return jsonify(favorite_data())


@customer.put("/customer/favorites/services/<int:category_id>")
@require_role("customer")
def save_service(category_id):
    db = get_db()
    with db:
        lock_customer(db)
        if not db.execute("SELECT id FROM categories WHERE id=?", (category_id,)).fetchone():
            raise APIError("Service not found.", 404)
        db.execute("INSERT INTO customer_favorite_services(customer_id,category_id) VALUES (?,?) ON CONFLICT DO NOTHING",
                   (g.user["id"], category_id))
    return jsonify(favorite_data())


@customer.delete("/customer/favorites/services/<int:category_id>")
@require_role("customer")
def unsave_service(category_id):
    db = get_db()
    with db:
        db.execute("DELETE FROM customer_favorite_services WHERE customer_id=? AND category_id=?", (g.user["id"], category_id))
    return jsonify(favorite_data())


@customer.put("/customer/favorites/providers/<int:provider_id>")
@require_role("customer")
def save_provider(provider_id):
    db = get_db()
    with db:
        lock_customer(db)
        row = db.execute("SELECT id,name FROM users WHERE id=? AND role='provider' AND status='approved' FOR SHARE", (provider_id,)).fetchone()
        if not row:
            raise APIError("Provider is no longer available.", 409)
        db.execute("""INSERT INTO customer_favorite_providers(customer_id,provider_id,name_snapshot) VALUES (?,?,?)
                      ON CONFLICT(customer_id,provider_id) DO NOTHING""", (g.user["id"], provider_id, row["name"]))
    return jsonify(favorite_data())


@customer.delete("/customer/favorites/providers/<int:favorite_id>")
@require_role("customer")
def unsave_provider(favorite_id):
    with get_db() as db:
        db.execute("DELETE FROM customer_favorite_providers WHERE customer_id=? AND id=?", (g.user["id"], favorite_id))
    return jsonify(favorite_data())


def own_booking(booking_id):
    row = get_db().execute(BOOKING_SELECT + " WHERE b.id=? AND b.customer_id=?", (booking_id, g.user["id"])).fetchone()
    if not row:
        raise APIError("Booking not found.", 404)
    result = booking_data(row, True)
    provider = provider_record(row["provider_id"]) if row["provider_id"] else None
    result["provider_available"] = bool(provider and provider["status"] == "approved" and provider["category_id"] == row["category_id"])
    contact = get_db().execute("SELECT business_phone FROM provider_profiles WHERE user_id=?",
                               (row["provider_id"],)).fetchone() if result["provider_available"] else None
    result["provider_business_phone"] = contact["business_phone"] if contact else None
    return result


@customer.get("/customer/bookings/<int:booking_id>")
@require_role("customer")
def booking_detail(booking_id):
    return jsonify(own_booking(booking_id))


@customer.get("/customer/bookings/<int:booking_id>/reorder")
@require_role("customer")
def reorder_details(booking_id):
    old = own_booking(booking_id)
    current = next((c for c in categories() if c["id"] == old["category_id"]), None)
    if not current:
        raise APIError("This service is no longer offered.", 409)
    return jsonify(category_id=current["id"], current_price=current["base_price"],
                   provider_id=old["provider_id"] if old["provider_available"] else None,
                   provider_available=old["provider_available"],
                   had_provider=bool(old["provider_id"] or old["provider_name"]),
                   address=old["address"], city=old["city"], phone=old["phone"],
                   latitude=old["latitude"], longitude=old["longitude"], notes=old["notes"],
                   message="Choose a new future date and confirm the current price. This is a new booking.")


@customer.patch("/provider/business-contact")
@require_role("provider")
def business_contact():
    data = body()
    if set(data) != {"business_phone"}:
        raise APIError("Send business_phone only; use an empty value to stop sharing.")
    if not isinstance(data["business_phone"], str):
        raise APIError("Enter a business contact number, or leave it empty to stop sharing.")
    contact = phone_key(phone(data, "business_phone")) if data["business_phone"] else None
    with get_db() as db:
        db.execute("UPDATE provider_profiles SET business_phone=? WHERE user_id=?", (contact, g.user["id"]))
    return jsonify(business_phone=contact)
