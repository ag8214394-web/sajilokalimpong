import secrets
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from flask import Blueprint, Response, jsonify, request, g, current_app
from .database import commission_for, get_db, categories, provider_record, BOOKING_SELECT, booking_data, booking_record
from . import whatsapp
from .scheduling import reserve, refresh_alerts
from .arrival import stop_tracking
from .referrals import process_event
from . import credits
from .security import APIError, body, text, phone, phone_key, integer, number, require_role, check_login_limit

marketplace = Blueprint("marketplace", __name__, url_prefix="/sajilo-api")


def inr_text(value):
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return "₹amount pending"
    sign = "-" if amount < 0 else ""
    whole, fraction = f"{abs(amount):.2f}".split(".")
    if len(whole) > 3:
        grouped = whole[-3:]
        whole = whole[:-3]
        while whole:
            grouped = whole[-2:] + "," + grouped
            whole = whole[:-2]
        whole = grouped
    return f"₹{sign}{whole}.{fraction}"


def notify_customer(booking_id, text_message, payment_link_url=None):
    row = get_db().execute("""SELECT b.id,b.status,b.whatsapp_phone,b.whatsapp_opt_in,b.scheduled_at,
                                     b.price,c.name AS category_name,
                                     u.name AS customer_name,p.name AS provider_name
                              FROM bookings b JOIN users u ON u.id=b.customer_id
                              JOIN categories c ON c.id=b.category_id
                              LEFT JOIN users p ON p.id=b.provider_id
                              WHERE b.id=?""", (booking_id,)).fetchone()
    if not row or not row["whatsapp_opt_in"] or not row["whatsapp_phone"]:
        return False
    message = f"Booking SJL-{row['id']:05d}: {text_message}"
    if payment_link_url:
        message = (
            f"Namaste {row['customer_name']} ji! Sajilo ne booking SJL-{row['id']:05d} ka final quote approve kiya hai. "
            f"Service: {row['category_name']}. Final amount: {inr_text(row['price'])}. "
            f"Provider: {row['provider_name'] or 'Sajilo team'}. "
            f"Pay securely using this Razorpay link: {payment_link_url}. "
            "Payment is requested only after Sajilo review. Help: +91 3552-355627."
        )
    elif row["status"] in ("Pending", "Pending Quote"):
        from zoneinfo import ZoneInfo
        scheduled = datetime.fromisoformat(row["scheduled_at"].replace("Z", "+00:00"))
        local_time = scheduled.astimezone(ZoneInfo("Asia/Kolkata")).strftime("%d %b %Y, %I:%M %p")
        message = (
            f"Namaste {row['customer_name']} ji! Sajilo ko booking request mil gayi hai. "
            f"Reference: SJL-{row['id']:05d}. Service: {row['category_name']}. "
            f"Requested date/time: {local_time}. Abhi payment nahi karna hai. Sajilo team request review karke final quote bhejegi. "
            "Help: +91 3552-355627."
        )
    elif row["status"] == "Approved":
        from zoneinfo import ZoneInfo
        scheduled = datetime.fromisoformat(row["scheduled_at"].replace("Z", "+00:00"))
        local_time = scheduled.astimezone(ZoneInfo("Asia/Kolkata")).strftime("%d %b %Y, %I:%M %p")
        message = (
            f"Namaste {row['customer_name']} ji! Aapki Sajilo booking confirm ho gayi hai. "
            f"Booking: SJL-{row['id']:05d}. Service: {row['category_name']}. "
            f"Provider: {row['provider_name'] or 'Sajilo team'}. "
            f"Date/time: {local_time}. Estimated price: ₹{row['price']}. "
            "Final price provider confirm karega. Help: +91 3552-355627."
        )
    whatsapp.send_update(phone_key(row["whatsapp_phone"]), message)
    return True


@marketplace.get("/healthz")
def health():
    get_db().execute("SELECT 1")
    return jsonify(status="ok")


@marketplace.get("/categories")
@require_role("customer", "provider", "admin")
def list_categories():
    return jsonify(categories())


@marketplace.get("/provider/application-categories")
def provider_application_categories():
    """Expose only the choices needed to submit a provider application."""
    rows = get_db().execute("SELECT id,name FROM categories ORDER BY id").fetchall()
    return jsonify([{"id": row["id"], "name": row["name"]} for row in rows])


@marketplace.get("/categories/<int:category_id>/image")
@require_role("customer", "provider", "admin")
def category_image(category_id):
    row = get_db().execute("SELECT content_type,data FROM category_images WHERE category_id=?",
                           (category_id,)).fetchone()
    if not row:
        raise APIError("Image not found.", 404)
    response = Response(bytes(row["data"]), mimetype=row["content_type"])
    response.headers["Cache-Control"] = "private, no-store"
    return response


MAX_PHOTO_BYTES = 1024 * 1024
MAX_WORK_PHOTOS = 6


def photo_type(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@marketplace.get("/photos/<int:photo_id>")
@require_role("customer", "provider", "admin")
def provider_photo(photo_id):
    row = get_db().execute("""SELECT ph.content_type,ph.data FROM provider_photos ph JOIN users u ON u.id=ph.user_id
                              WHERE ph.id=? AND u.status='approved'""", (photo_id,)).fetchone()
    if not row:
        raise APIError("Photo not found.", 404)
    response = Response(bytes(row["data"]), mimetype=row["content_type"])
    response.headers["Cache-Control"] = "private, no-store"
    return response


@marketplace.put("/provider/photos/<kind>")
@require_role("provider")
def upload_photo(kind):
    if kind not in ("profile", "work"):
        raise APIError("Choose profile or work photo.", 404)
    request.max_content_length = MAX_PHOTO_BYTES
    data = request.get_data()
    content_type = photo_type(data)
    if not content_type:
        raise APIError("Upload a PNG, JPEG or WebP image under 1 MB.")
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        if kind == "work" and db.execute("SELECT COUNT(*) FROM provider_photos WHERE user_id=? AND kind='work'",
                                         (g.user["id"],)).fetchone()[0] >= MAX_WORK_PHOTOS:
            raise APIError(f"You can keep up to {MAX_WORK_PHOTOS} work photos. Delete one first.", 409)
        if kind == "profile":
            db.execute("DELETE FROM provider_photos WHERE user_id=? AND kind='profile'", (g.user["id"],))
        db.execute("INSERT INTO provider_photos(user_id,kind,content_type,data) VALUES (?,?,?,?)",
                   (g.user["id"], kind, content_type, data))
    return jsonify(provider_record(g.user["id"]))


@marketplace.delete("/provider/photos/<int:photo_id>")
@require_role("provider")
def delete_own_photo(photo_id):
    with get_db() as db:
        cursor = db.execute("DELETE FROM provider_photos WHERE id=? AND user_id=?", (photo_id, g.user["id"]))
        if cursor.rowcount == 0:
            raise APIError("Photo not found.", 404)
    return jsonify(provider_record(g.user["id"]))


@marketplace.get("/provider/membership")
@require_role("provider")
def my_membership_fees():
    from .database import membership_fees
    return jsonify(membership_fees())


@marketplace.get("/provider/me")
@require_role("provider")
def my_provider():
    return jsonify(provider_record(g.user["id"], private=True))


@marketplace.get("/locations")
@require_role("customer", "provider", "admin")
def locations():
    return jsonify(["Kalimpong, West Bengal, India"])


@marketplace.get("/providers")
@require_role("customer", "provider", "admin")
def providers():
    query = """SELECT u.id FROM users u JOIN provider_profiles p ON p.user_id=u.id
               JOIN categories c ON c.id=p.category_id WHERE u.status='approved'"""
    args = []
    city = request.args.get("city", "").strip()[:100]
    search = request.args.get("q", "").strip()[:100]
    category = request.args.get("category_id", "")
    if city:
        query += " AND strpos(lower(p.city),lower(?))>0"
        if city.casefold() == "kalimpong, west bengal, india":
            city = "Kalimpong"
        args.append(city)
    if search:
        query += " AND (strpos(lower(u.name),lower(?))>0 OR strpos(lower(c.name),lower(?))>0)"
        args += [search, search]
    if category:
        query += " AND p.category_id=?"
        args.append(integer({"category_id": category}, "category_id"))
    rows = get_db().execute(query + " ORDER BY u.name LIMIT 200", args).fetchall()
    return jsonify([provider_record(row["id"]) for row in rows])


def approved_provider(db, provider_id, category_id):
    row = db.execute("""
        SELECT u.id,p.category_id FROM users u JOIN provider_profiles p ON p.user_id=u.id
        WHERE u.id=? AND u.role='provider' AND u.status='approved'
    """, (provider_id,)).fetchone()
    if not row or row["category_id"] != category_id:
        raise APIError("Choose an approved provider who offers this service.")
    return row


@marketplace.get("/bookings")
@require_role("customer", "provider", "admin")
def list_bookings():
    role = g.user["role"]
    if role == "customer":
        where, args = " WHERE b.customer_id=?", (g.user["id"],)
    elif role == "provider":
        where, args = " WHERE b.provider_id=? AND b.status IN ('Approved','Accepted','Completed','Cancelled')", (g.user["id"],)
    else:
        where, args = "", ()
    rows = get_db().execute(BOOKING_SELECT + where + " ORDER BY b.id DESC", args).fetchall()
    keep = role in ("customer", "admin")
    return jsonify([booking_data(row, keep) for row in rows])


@marketplace.post("/bookings")
@require_role("customer")
def create_booking():
    data = body()
    category_id = integer(data, "category_id")
    address = text(data, "address", 5, 500)
    city = text(data, "city", 2, 100)
    contact = phone(data, "phone")
    whatsapp_opt_in = data.get("whatsapp_opt_in", False)
    if not isinstance(whatsapp_opt_in, bool):
        raise APIError("Choose whether to receive WhatsApp booking updates.")
    whatsapp_contact = phone(data, "whatsapp_phone") if whatsapp_opt_in else None
    notes = text(data, "notes", 0, 2000, "")
    lat = number(data, "latitude", -90, 90)
    lng = number(data, "longitude", -180, 180)
    scheduled = text(data, "scheduled_at", 10, 50)
    try:
        date = datetime.fromisoformat(scheduled.replace("Z", "+00:00"))
        if date.tzinfo is None:
            raise ValueError()
        date = date.astimezone(timezone.utc)
    except (ValueError, TypeError):
        raise APIError("Enter a valid scheduled date and time with timezone.")
    now = datetime.now(timezone.utc)
    if date <= now or date > now + timedelta(days=365):
        raise APIError("Choose a future date within the next year.")
    provider_id = None
    if data.get("provider_id") is not None:
        provider_id = integer(data, "provider_id")
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        account = db.execute("SELECT status,auth_version FROM users WHERE id=? FOR UPDATE", (g.user["id"],)).fetchone()
        if not account or account["status"] != "approved" or account["auth_version"] != g.user["auth_version"]:
            raise APIError("Your account changed. Please sign in again before booking.", 401)
        if not db.execute("SELECT id FROM categories WHERE id=?", (category_id,)).fetchone():
            raise APIError("This category is no longer available.")
        if provider_id:
            approved_provider(db, provider_id, category_id)
        refresh_alerts(db, category_id, False)
        provider_id, slot_id, end_at = reserve(db, category_id, provider_id, date,
                    integer(data, "slot_id") if data.get("slot_id") is not None else None)
        cursor = db.execute("""
            INSERT INTO bookings
            (customer_id,category_id,provider_id,phone,whatsapp_phone,whatsapp_opt_in,address,city,scheduled_at,latitude,longitude,notes,slot_id,schedule_end_at,status,price)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'Pending Quote',NULL)
        """, (g.user["id"], category_id, provider_id, contact,
              phone_key(whatsapp_contact) if whatsapp_contact else None, whatsapp_opt_in, address, city,
               date.isoformat().replace("+00:00", "Z"), lat, lng, notes, slot_id, end_at))
        bid = cursor.lastrowid
        refresh_alerts(db, category_id)
    if whatsapp_opt_in:
        try:
            notify_customer(bid, "booking request received and is waiting for Sajilo review.")
        except Exception:
            current_app.logger.exception("Could not queue WhatsApp booking receipt")
    return jsonify(booking_record(bid)), 201


@marketplace.patch("/bookings/<int:booking_id>")
@require_role("provider")
def provider_update(booking_id):
    status = body().get("status")
    if status not in ("Accepted", "Completed", "Cancelled"):
        raise APIError("Choose Accepted, Completed or Cancelled.")
    if status == "Completed":
        # The limiter commits its counters. Run it before taking reservation/job locks.
        check_login_limit(f"otp:{booking_id}", "otp")
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM bookings WHERE id=? AND provider_id=? FOR UPDATE",
                         (booking_id, g.user["id"])).fetchone()
        if not row:
            raise APIError("Booking not found.", 404)
        allowed_previous = {
            "Accepted": ("Approved",),
            "Completed": ("Accepted",),
            "Cancelled": ("Approved", "Accepted"),
        }[status]
        if status == "Completed":
            code = str(body().get("code") or "").strip()
            if row["completion_code"] is None:
                raise APIError("Ask the Sajilo admin to issue the completion code to the customer first.", 409)
            if not secrets.compare_digest(code, row["completion_code"]):
                raise APIError("The completion code is incorrect. Ask the customer for the code.", 403)
        if row["status"] not in allowed_previous:
            expected = " or ".join(value.lower() for value in allowed_previous)
            raise APIError(f"Only {expected} bookings can be marked {status.lower()}.", 409)
        refresh_alerts(db, row["category_id"], False)
        if status in ("Cancelled", "Completed"):
            stop_tracking(db, booking_id, "Location sharing ended because the booking ended.",
                          "completed" if status == "Completed" else "stopped")
        db.execute("UPDATE bookings SET status=?,completion_code=CASE WHEN ?='Completed' THEN NULL ELSE completion_code END WHERE id=?",
                   (status, status, booking_id))
        if status == "Completed":
            db.execute("UPDATE bookings SET commission_percent=? WHERE id=?", (commission_for(db, row["provider_id"]), booking_id))
        if status == "Cancelled":
            credits.restore_booking(db, booking_id)
        process_event(db, booking_id)
        refresh_alerts(db, row["category_id"])
    messages = {"Accepted": "your provider has accepted the job.", "Completed": "the work is marked complete. Please rate it in the app.",
                "Cancelled": "the provider cancelled this booking. Sajilo will help you."}
    notify_customer(booking_id, messages[status])
    return jsonify(booking_record(booking_id))


@marketplace.post("/bookings/<int:booking_id>/cancel")
@require_role("customer")
def customer_cancel(booking_id):
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT status,category_id FROM bookings WHERE id=? AND customer_id=? FOR UPDATE",
                         (booking_id, g.user["id"])).fetchone()
        if not row:
            raise APIError("Booking not found.", 404)
        if row["status"] not in ("Pending Quote", "Pending", "Approved", "Accepted"):
            raise APIError("Only active bookings can be cancelled.", 409)
        link_in_progress = db.execute("""
            SELECT 1 FROM booking_payment_links WHERE booking_id=? AND status='creating' LIMIT 1
        """, (booking_id,)).fetchone()
        if link_in_progress:
            raise APIError("Sajilo is preparing your quote payment link. Try cancelling again in a moment.", 409)
        refresh_alerts(db, row["category_id"], False)
        stop_tracking(db, booking_id, "The customer cancelled this booking.")
        db.execute("UPDATE bookings SET status='Cancelled',completion_code=NULL WHERE id=?", (booking_id,))
        credits.restore_booking(db, booking_id)
        process_event(db, booking_id)
        refresh_alerts(db, row["category_id"])
    from .booking_payments import cancel_booking_payment_links
    cancel_booking_payment_links(booking_id)
    return jsonify(booking_record(booking_id, keep_code=True))


@marketplace.post("/bookings/<int:booking_id>/feedback")
@require_role("customer")
def leave_feedback(booking_id):
    data = body()
    rating = integer(data, "rating", 1, 5)
    comment = text(data, "feedback", 0, 1000, "")
    db = get_db()
    with db:
        row = db.execute("SELECT status,rating FROM bookings WHERE id=? AND customer_id=?",
                         (booking_id, g.user["id"])).fetchone()
        if not row:
            raise APIError("Booking not found.", 404)
        if row["status"] != "Completed":
            raise APIError("You can leave feedback once the work is completed.", 409)
        if row["rating"] is not None:
            raise APIError("You have already left feedback for this booking.", 409)
        db.execute("UPDATE bookings SET rating=?,feedback=?,feedback_at=to_char(now() AT TIME ZONE 'utc','YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') WHERE id=?",
                   (rating, comment, booking_id))
    return jsonify(booking_record(booking_id, keep_code=True))
