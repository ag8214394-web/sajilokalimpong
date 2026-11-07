from datetime import datetime, timezone, timedelta
from flask import Blueprint, Response, jsonify, request, g
from .database import get_db, categories, provider_record, BOOKING_SELECT, booking_data, booking_record
from .security import APIError, body, text, phone, integer, number, require_role

marketplace = Blueprint("marketplace", __name__, url_prefix="/sajilo-api")


@marketplace.get("/healthz")
def health():
    get_db().execute("SELECT 1")
    return jsonify(status="ok")


@marketplace.get("/categories")
def list_categories():
    return jsonify(categories())


@marketplace.get("/categories/<int:category_id>/image")
def category_image(category_id):
    row = get_db().execute("SELECT content_type,data FROM category_images WHERE category_id=?",
                           (category_id,)).fetchone()
    if not row:
        raise APIError("Image not found.", 404)
    response = Response(bytes(row["data"]), mimetype=row["content_type"])
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


@marketplace.get("/locations")
def locations():
    return jsonify(["Kalimpong, West Bengal, India"])


@marketplace.get("/providers")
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
    return jsonify([booking_data(row) for row in rows])


@marketplace.post("/bookings")
@require_role("customer")
def create_booking():
    data = body()
    category_id = integer(data, "category_id")
    address = text(data, "address", 5, 500)
    city = text(data, "city", 2, 100)
    contact = phone(data, "phone")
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
        if not db.execute("SELECT id FROM categories WHERE id=?", (category_id,)).fetchone():
            raise APIError("This category is no longer available.")
        if provider_id:
            approved_provider(db, provider_id, category_id)
        cursor = db.execute("""
            INSERT INTO bookings
            (customer_id,category_id,provider_id,phone,address,city,scheduled_at,latitude,longitude,notes,price)
            VALUES (?,?,?,?,?,?,?,?,?,?,(SELECT base_price FROM categories WHERE id=?))
        """, (g.user["id"], category_id, provider_id, contact, address, city,
              date.isoformat().replace("+00:00", "Z"), lat, lng, notes, category_id))
        bid = cursor.lastrowid
    return jsonify(booking_record(bid)), 201


@marketplace.patch("/bookings/<int:booking_id>")
@require_role("provider")
def provider_update(booking_id):
    status = body().get("status")
    if status not in ("Accepted", "Completed", "Cancelled"):
        raise APIError("Choose Accepted, Completed or Cancelled.")
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM bookings WHERE id=? AND provider_id=?",
                         (booking_id, g.user["id"])).fetchone()
        if not row:
            raise APIError("Booking not found.", 404)
        allowed_previous = {
            "Accepted": ("Approved",),
            "Completed": ("Accepted",),
            "Cancelled": ("Approved", "Accepted"),
        }[status]
        if row["status"] not in allowed_previous:
            expected = " or ".join(value.lower() for value in allowed_previous)
            raise APIError(f"Only {expected} bookings can be marked {status.lower()}.", 409)
        db.execute("UPDATE bookings SET status=? WHERE id=?", (status, booking_id))
    return jsonify(booking_record(booking_id))