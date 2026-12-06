from flask import Blueprint, jsonify, request
from werkzeug.security import generate_password_hash
import secrets
import re
import time
import os
from datetime import date, datetime, timedelta, timezone
from .database import commission_for, membership_fees, IntegrityError, get_db, categories, provider_record, booking_record
from .security import APIError, body, text, number, integer, email, optional_email, phone, phone_key, password, require_role
from .marketplace import approved_provider, notify_customer
from .scheduling import refresh_alerts, validate_assignment
from .arrival import stop_tracking
from .referrals import process_event, retire_customer, paise
from . import credits
from . import whatsapp
from .whatsapp_tracking import recent_messages

owner = Blueprint("owner", __name__, url_prefix="/sajilo-api/owner")
MAX_IMAGE_BYTES = 1024 * 1024


def image_type(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


ICONS = {"wrench", "hammer", "car", "zap", "snowflake", "paintbrush", "sparkles", "settings"}


@owner.get("/summary")
@require_role("admin")
def summary():
    db = get_db()
    counts = {row["status"]: row["count"] for row in
              db.execute("SELECT status,COUNT(*) AS count FROM bookings GROUP BY status")}
    providers = {row["status"]: row["count"] for row in
                 db.execute("SELECT status,COUNT(*) AS count FROM users WHERE role='provider' GROUP BY status")}
    return jsonify(
        total_bookings=sum(counts.values()),
        pending_bookings=counts.get("Pending Quote", 0) + counts.get("Pending", 0),
        completed_bookings=counts.get("Completed", 0), pending_providers=providers.get("pending", 0),
        approved_providers=providers.get("approved", 0),
        commission_earned=db.execute("""SELECT COALESCE(SUM(COALESCE(b.price,c.base_price)*b.commission_percent/100),0)
                                        FROM bookings b JOIN categories c ON c.id=b.category_id
                                        WHERE b.status='Completed' AND b.commission_percent IS NOT NULL""").fetchone()[0],
        total_customers=db.execute("SELECT COUNT(*) FROM users WHERE role='customer' AND status='approved'").fetchone()[0],
    )


@owner.get("/customers")
@require_role("admin")
def customers():
    rows = get_db().execute("""
        SELECT u.id,u.name,u.email,u.mobile,u.created_at,
               COUNT(b.id) AS booking_count,
               MAX(b.created_at) AS last_booking_at,
               (SELECT address||', '||city FROM bookings WHERE customer_id=u.id ORDER BY id DESC LIMIT 1)
                   AS last_address,
               (SELECT phone FROM bookings WHERE customer_id=u.id ORDER BY id DESC LIMIT 1) AS last_phone
        FROM users u LEFT JOIN bookings b ON b.customer_id=u.id
        WHERE u.role='customer' AND u.status='approved' GROUP BY u.id ORDER BY u.id DESC
    """).fetchall()
    return jsonify([dict(row) for row in rows])


@owner.post("/customers")
@require_role("admin")
def create_customer():
    data = body()
    name = text(data, "name", 2, 100)
    address = optional_email(data)
    mobile = phone(data, "mobile")
    key = phone_key(mobile)
    reset_code = f"{secrets.randbelow(1000000):06d}"
    db = get_db()
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute("""
                INSERT INTO users(name,email,mobile,phone_key,password_hash,role,status)
                VALUES (?,?,?,?,?,'customer','approved')
            """, (name, address, mobile, key, generate_password_hash(secrets.token_urlsafe(32))))
            user_id = cursor.lastrowid
            db.execute("""
                INSERT INTO password_resets(user_id,code_hash,expires_at) VALUES (?,?,?)
                ON CONFLICT (user_id) DO UPDATE
                SET code_hash=EXCLUDED.code_hash,expires_at=EXCLUDED.expires_at
            """, (user_id, generate_password_hash(reset_code), int(time.time()) + 3600))
    except IntegrityError:
        raise APIError("A customer with this mobile number or email already exists.", 409)
    return jsonify(
        id=user_id,
        name=name,
        reset_code=reset_code,
        expires_in_minutes=60,
        message="Customer account created. Share the one-time reset code privately.",
    ), 201


@owner.delete("/customers/<int:customer_id>")
@require_role("admin")
def delete_customer(customer_id):
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        customer = db.execute(
            "SELECT id FROM users WHERE id=? AND role='customer' AND status='approved' FOR UPDATE",
            (customer_id,),
        ).fetchone()
        if not customer:
            raise APIError("Customer not found.", 404)

        active = db.execute("""
            SELECT 1 FROM bookings
            WHERE customer_id=? AND status IN ('Pending Quote','Pending','Approved','Accepted')
            LIMIT 1
        """, (customer_id,)).fetchone()
        if active:
            raise APIError("Complete or cancel this customer's active bookings before deleting the account.", 409)

        open_orders = db.execute("""
            SELECT id,created_at FROM payment_orders
            WHERE user_id=? AND status IN ('creating','created')
            FOR UPDATE
        """, (customer_id,)).fetchall()
        now = int(time.time())
        if any(int(order["created_at"]) > now - 900 for order in open_orders):
            raise APIError("A Razorpay checkout is still open. Wait for it to finish or expire, then retry.", 409)
        db.execute("""
            UPDATE payment_orders SET status='failed'
            WHERE user_id=? AND status IN ('creating','created') AND created_at<=?
        """, (customer_id, now - 900))

        # Preserve service/payment facts while removing account and booking identifiers.
        db.execute("""
            UPDATE bookings
            SET phone='',whatsapp_phone=NULL,whatsapp_opt_in=FALSE,
                address='Removed for privacy',city='Removed',
                latitude=0,longitude=0,notes='',completion_code=NULL,
                rating=NULL,feedback=NULL,feedback_at=NULL
            WHERE customer_id=?
        """, (customer_id,))
        db.execute("""
            UPDATE whatsapp_messages SET recipient_suffix=''
            WHERE booking_reference IN (
                SELECT 'SJL-'||LPAD(id::text,5,'0') FROM bookings WHERE customer_id=?
            )
        """, (customer_id,))
        db.execute("DELETE FROM password_resets WHERE user_id=?", (customer_id,))
        from .customer_storage import queue_delete
        profile = db.execute("SELECT photo_path FROM customer_profiles WHERE user_id=?", (customer_id,)).fetchone()
        if profile:
            queue_delete(db, profile["photo_path"])
        for upload in db.execute("SELECT object_path,expires_at FROM customer_photo_uploads WHERE customer_id=?", (customer_id,)):
            queue_delete(db, upload["object_path"], upload["expires_at"])
        db.execute("DELETE FROM customer_photo_uploads WHERE customer_id=?", (customer_id,))
        db.execute("DELETE FROM customer_profiles WHERE user_id=?", (customer_id,))
        db.execute("DELETE FROM customer_favorite_services WHERE customer_id=?", (customer_id,))
        db.execute("DELETE FROM customer_favorite_providers WHERE customer_id=?", (customer_id,))
        db.execute("DELETE FROM availability_subscriptions WHERE customer_id=?", (customer_id,))
        db.execute("DELETE FROM availability_notifications WHERE customer_id=?", (customer_id,))
        retire_customer(db, customer_id)
        db.execute("""
            UPDATE users
            SET name='Deleted customer',email=NULL,mobile='',phone_key=NULL,
                password_hash=?,status='rejected',auth_version=auth_version+1
            WHERE id=? AND role='customer'
        """, (generate_password_hash(secrets.token_urlsafe(32)), customer_id))
    from .customer_storage import cleanup
    cleanup(db)
    return jsonify(message="Customer access and identifying details removed. Booking and payment history was retained anonymously.")


@owner.get("/payments")
@require_role("admin")
def online_payments():
    db = get_db()
    rows = db.execute("""
        SELECT p.id,p.kind,p.membership_plan,p.amount_paise,p.gross_paise,p.credit_paise,p.currency,p.razorpay_order_id,
               p.razorpay_payment_id,p.status,p.created_at,p.paid_at,
               COALESCE(u.name,'Deleted account') AS payer_name,
               CASE WHEN p.booking_id IS NOT NULL THEN 'SJL-'||LPAD(p.booking_id::text,5,'0') END
                   AS booking_reference
        FROM payment_orders p LEFT JOIN users u ON u.id=p.user_id
        ORDER BY p.created_at DESC LIMIT 100
    """).fetchall()
    transactions = [dict(row, checkout_type="order") for row in rows]
    links = db.execute("""
        SELECT l.id,'booking' AS kind,NULL::text AS membership_plan,
               l.amount_paise AS amount_paise,l.amount_paise AS gross_paise,
               0::bigint AS credit_paise,l.currency,
               l.razorpay_payment_link_id AS razorpay_order_id,
               l.razorpay_payment_id,l.status,l.created_at,l.paid_at,
               COALESCE(u.name,'Deleted account') AS payer_name,
               'SJL-'||LPAD(b.id::text,5,'0') AS booking_reference
        FROM booking_payment_links l JOIN bookings b ON b.id=l.booking_id
        LEFT JOIN users u ON u.id=b.customer_id
        ORDER BY l.created_at DESC LIMIT 100
    """).fetchall()
    transactions.extend(dict(row, checkout_type="payment_link") for row in links)
    transactions.sort(key=lambda row: int(row["created_at"] or 0), reverse=True)
    return jsonify(transactions[:100])


@owner.get("/providers")
@require_role("admin")
def providers():
    db = get_db()
    rows = db.execute("SELECT id FROM users WHERE role='provider' ORDER BY id DESC").fetchall()
    result = []
    for row in rows:
        provider = provider_record(row["id"], private=True)
        application = db.execute("""SELECT a.status AS application_status,a.review_reason,
                d.status AS document_status,d.document_type,d.size_bytes,d.uploaded_at,d.delete_after,d.review_reason AS document_review_reason
            FROM provider_applications a LEFT JOIN provider_identity_documents d ON d.application_id=a.id
            WHERE a.user_id=?""", (row["id"],)).fetchone()
        if application:
            provider["application_status"] = application["application_status"]
            provider["application_review_reason"] = application["review_reason"]
            provider["identity_document"] = {
                "status": application["document_status"], "type": application["document_type"],
                "size_bytes": application["size_bytes"], "uploaded_at": application["uploaded_at"],
                "delete_after": application["delete_after"], "review_reason": application["document_review_reason"],
            } if application["document_status"] else None
        else:
            provider["application_status"] = None
            provider["identity_document"] = None
        result.append(provider)
    return jsonify(result)


@owner.patch("/providers/<int:provider_id>")
@require_role("admin")
def update_provider(provider_id):
    status = body().get("status")
    if status not in ("approved", "rejected"):
        raise APIError("Choose approved or rejected.")
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not provider_record(provider_id):
            raise APIError("Provider not found.", 404)
        refresh_alerts(db, notify=False)
        application = db.execute("""SELECT a.id,a.status,d.status AS document_status FROM provider_applications a
            LEFT JOIN provider_identity_documents d ON d.application_id=a.id WHERE a.user_id=? FOR UPDATE OF a""",
                                 (provider_id,)).fetchone()
        if application and status == "approved" and (
            application["status"] != "submitted" or application["document_status"] != "verified"
        ):
            raise APIError("Review the applicant's private ID document before approving this provider.", 409)
        if application and status == "rejected" and application["status"] not in ("rejected", "approved"):
            raise APIError("Use the private ID review controls to reject this provider application with a reason.", 409)
        if status == "rejected" and db.execute(
            "SELECT 1 FROM bookings WHERE provider_id=? AND status IN ('Approved','Accepted')", (provider_id,)
        ).fetchone():
            raise APIError("Reassign or cancel this provider's active bookings before rejecting them.", 409)
        db.execute("UPDATE users SET status=?,auth_version=auth_version+1 WHERE id=? AND role='provider'",
                   (status, provider_id))
        if application and status == "approved":
            db.execute("UPDATE provider_applications SET status='approved' WHERE id=?", (application["id"],))
            db.execute("UPDATE provider_identity_documents SET delete_after=? WHERE application_id=? AND status='verified'",
                       (int(time.time()) + 90 * 24 * 60 * 60, application["id"]))
        elif application and status == "rejected" and application["status"] == "approved":
            db.execute("UPDATE provider_applications SET status='rejected' WHERE id=?", (application["id"],))
        refresh_alerts(db)
    return jsonify(provider_record(provider_id, private=True))


@owner.delete("/providers/<int:provider_id>")
@require_role("admin")
def delete_provider(provider_id):
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        provider = db.execute(
            "SELECT id FROM users WHERE id=? AND role='provider' FOR UPDATE", (provider_id,)
        ).fetchone()
        if not provider:
            raise APIError("Provider not found.", 404)
        active = db.execute(
            "SELECT 1 FROM bookings WHERE provider_id=? AND status IN ('Approved','Accepted') LIMIT 1",
            (provider_id,),
        ).fetchone()
        if active:
            raise APIError("Reassign or cancel this provider's active bookings before deleting them.", 409)
        refresh_alerts(db, notify=False)
        from .provider_storage import queue_delete
        for document in db.execute("SELECT object_path FROM provider_identity_documents WHERE user_id=?", (provider_id,)).fetchall():
            queue_delete(db, document["object_path"])
        for upload in db.execute("SELECT object_path,expires_at FROM provider_application_uploads WHERE user_id=?", (provider_id,)).fetchall():
            queue_delete(db, upload["object_path"], upload["expires_at"])

        # Keep attribution on old booking records while removing the provider account.
        db.execute("""
            UPDATE bookings
            SET provider_name_snapshot=COALESCE(
                    provider_name_snapshot,
                    (SELECT name FROM users WHERE id=bookings.provider_id)
                ),
                provider_id=NULL
            WHERE provider_id=?
        """, (provider_id,))
        db.execute("DELETE FROM provider_profiles WHERE user_id=?", (provider_id,))
        db.execute("DELETE FROM users WHERE id=? AND role='provider'", (provider_id,))
        refresh_alerts(db)
    return jsonify(message="Provider deleted. Booking history was retained.")


@owner.post("/providers")
@require_role("admin")
def create_provider():
    data = body()
    name = text(data, "name", 2, 100)
    address = email(data)
    mobile = phone(data, "mobile")
    hashed = generate_password_hash(password(data))
    category_id = integer(data, "category_id")
    city = text(data, "city", 2, 100)
    experience = integer(data, "experience", 0, 60)
    bio = text(data, "bio", 0, 1500, "")
    status = data.get("status", "approved")
    if status not in ("approved", "pending"):
        raise APIError("Choose approved or pending.")
    db = get_db()
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT id FROM categories WHERE id=?", (category_id,)).fetchone():
                raise APIError("Choose an available service category.")
            cursor = db.execute("""
                INSERT INTO users(name,email,mobile,phone_key,password_hash,role,status)
                VALUES (?,?,?,?,?, 'provider',?)
            """, (name, address, mobile, phone_key(mobile), hashed, status))
            uid = cursor.lastrowid
            db.execute("""
                INSERT INTO provider_profiles(user_id,category_id,city,experience,bio)
                VALUES (?,?,?,?,?)
            """, (uid, category_id, city, experience, bio))
    except IntegrityError:
        raise APIError("An account with this mobile number or email already exists.", 409)
    return jsonify(provider_record(uid, private=True)), 201


@owner.post("/bookings/<int:booking_id>/quote")
@require_role("admin")
def approve_booking_quote(booking_id):
    data = body()
    if set(data) != {"price", "provider_id"}:
        raise APIError("Enter the final price and assign an approved provider.")
    provider_id = integer(data, "provider_id")
    price = number(data, "price", 1, 1_000_000)
    from .payments import _amount_paise
    from .booking_payments import create_quote_payment_link
    link = create_quote_payment_link(booking_id, provider_id, _amount_paise(price))
    whatsapp_queued = notify_customer(
        booking_id, "", payment_link_url=link["short_url"]
    )
    booking = booking_record(booking_id, keep_code=True)
    return jsonify({**booking, "whatsapp_queued": whatsapp_queued}), 201


@owner.patch("/bookings/<int:booking_id>")
@require_role("admin")
def update_booking(booking_id):
    data = body()
    if not any(key in data for key in ("status", "provider_id", "price")):
        raise APIError("Select a booking action.")
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM bookings WHERE id=? FOR UPDATE", (booking_id,)).fetchone()
        if not row:
            raise APIError("Booking not found.", 404)
        if row["status"] == "Completed":
            raise APIError("Completed bookings cannot be changed.", 409)
        status = data.get("status", row["status"])
        if status not in ("Pending Quote", "Pending", "Approved", "Accepted", "Completed", "Cancelled"):
            raise APIError("Invalid booking status.")
        transitions = {
            "Pending Quote": {"Pending Quote", "Cancelled"},
            "Pending": {"Pending", "Approved", "Cancelled"},
            "Approved": {"Pending", "Approved", "Completed", "Cancelled"},
            "Accepted": {"Pending", "Approved", "Accepted", "Completed", "Cancelled"},
            "Cancelled": {"Cancelled", "Pending"},
        }
        if status not in transitions[row["status"]]:
            raise APIError("This booking status transition is not allowed.", 409)
        if row["status"] == "Pending Quote" and (
                status != "Cancelled" and any(key in data for key in ("provider_id", "price"))):
            raise APIError("Use Approve quote & send payment link to set the final price and provider.", 409)
        link_in_progress = db.execute("""
            SELECT 1 FROM booking_payment_links WHERE booking_id=? AND status='creating' LIMIT 1
        """, (booking_id,)).fetchone()
        if status == "Cancelled" and link_in_progress:
            raise APIError("A quote payment link is being prepared. Wait a moment and try again.", 409)
        if row["status"] == "Cancelled" and status != "Cancelled" and row["credit_restored_paise"]:
            raise APIError("Credits were returned for this booking. Create a new request instead of reopening it.", 409)
        provider_id = row["provider_id"]
        if "provider_id" in data:
            provider_id = None if data["provider_id"] is None else integer(data, "provider_id")
        if provider_id is not None:
            approved_provider(db, provider_id, row["category_id"])
        if status in ("Approved", "Accepted", "Completed") and provider_id is None:
            raise APIError("Assign an approved provider before approving this booking.")
        # Reassigning accepted work makes the new provider accept it themselves.
        if provider_id != row["provider_id"] and status == "Accepted":
            status = "Approved"
        if provider_id != row["provider_id"] or (row["status"] == "Cancelled" and status != "Cancelled"):
            validate_assignment(db, row, provider_id, status)
        refresh_alerts(db, row["category_id"], False)
        if status != "Accepted" or provider_id != row["provider_id"]:
            stop_tracking(db, booking_id, "Sharing ended because the job status or assigned provider changed.",
                          "completed" if status == "Completed" else "stopped")
        price = row["price"]
        if "price" in data:
            price = None if data["price"] is None else number(data, "price", 0, 1000000)
            active_link = db.execute("""
                SELECT 1 FROM booking_payment_links
                WHERE booking_id=? AND status='created' LIMIT 1
            """, (booking_id,)).fetchone()
            if active_link and price != row["price"]:
                raise APIError("This booking has an active payment link; cancel it before changing the price.", 409)
            if price != row["price"] and (row["payment_status"] == "Paid" or db.execute(
                    "SELECT 1 FROM credit_redemptions WHERE booking_id=? AND status IN ('reserved','spent')", (booking_id,)).fetchone()):
                raise APIError("A paid or credit-reserved booking price cannot be changed.", 409)
        if provider_id != row["provider_id"] and db.execute("""
                SELECT 1 FROM booking_payment_links
                WHERE booking_id=? AND status='created' LIMIT 1
        """, (booking_id,)).fetchone():
            raise APIError("This booking has an active payment link; cancel it before changing the provider.", 409)
        db.execute("""UPDATE bookings
                      SET provider_id=?,
                          provider_name_snapshot=COALESCE(
                              (SELECT name FROM users WHERE id=?),
                              provider_name_snapshot,
                              (SELECT name FROM users WHERE id=bookings.provider_id)
                          ),
                          status=?,price=? WHERE id=?""",
                   (provider_id, provider_id, status, price, booking_id))
        if status == "Completed":
            db.execute("UPDATE bookings SET commission_percent=? WHERE id=?", (commission_for(db, provider_id), booking_id))
        if status == "Cancelled":
            credits.restore_booking(db, booking_id)
        process_event(db, booking_id)
        refresh_alerts(db, row["category_id"])
    if status == "Cancelled":
        from .booking_payments import cancel_booking_payment_links
        cancel_booking_payment_links(booking_id)
    if status != row["status"]:
        notify_customer(booking_id, {"Approved": "approved. A provider is assigned to your job.", "Completed": "the work is marked complete. Please rate it in the app.",
                                     "Cancelled": "this booking was cancelled by Sajilo.", "Pending": "is back in review.",
                                     "Pending Quote": "is waiting for Sajilo to review and prepare the final quote."}.get(status, f"status is now {status}."))
    return jsonify(booking_record(booking_id, keep_code=True))


@owner.post("/bookings/<int:booking_id>/completion-code")
@require_role("admin")
def issue_completion_code(booking_id):
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT status FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if not row:
            raise APIError("Booking not found.", 404)
        if row["status"] not in ("Approved", "Accepted"):
            raise APIError("A completion code can be issued only for approved or accepted bookings.", 409)
        db.execute("UPDATE bookings SET completion_code=? WHERE id=?",
                   (f"{secrets.randbelow(1000000):06d}", booking_id))
    return jsonify(booking_record(booking_id, keep_code=True))


@owner.post("/users/<int:user_id>/reset-code")
@require_role("admin")
def issue_reset_code(user_id):
    code = f"{secrets.randbelow(1000000):06d}"
    db = get_db()
    with db:
        if not db.execute("SELECT 1 FROM users WHERE id=? AND role IN ('customer','provider')", (user_id,)).fetchone():
            raise APIError("User not found.", 404)
        db.execute("""INSERT INTO password_resets(user_id,code_hash,expires_at) VALUES (?,?,?)
                      ON CONFLICT (user_id) DO UPDATE SET code_hash=EXCLUDED.code_hash,expires_at=EXCLUDED.expires_at""",
                   (user_id, generate_password_hash(code), int(time.time()) + 3600))
    return jsonify(code=code, expires_in_minutes=60)


@owner.post("/bookings/<int:booking_id>/payment")
@require_role("admin")
def set_payment(booking_id):
    data = body()
    status = data.get("status")
    if status not in ("Paid", "Unpaid"):
        raise APIError("Choose Paid or Unpaid.")
    method = data.get("method") if status == "Paid" else None
    if status == "Paid" and method not in ("Cash", "UPI", "Other"):
        raise APIError("Choose Cash, UPI or Other.")
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT status,payment_status,payment_method,price FROM bookings WHERE id=? FOR UPDATE",
            (booking_id,),
        ).fetchone()
        if not row:
            raise APIError("Booking not found.", 404)
        if row["status"] == "Cancelled":
            raise APIError("Cancelled bookings cannot take payments.", 409)
        if row["status"] == "Pending Quote" and status == "Paid":
            raise APIError("Approve the final quote and create its Razorpay link before recording payment.", 409)
        if status == "Paid" and db.execute("""
            SELECT 1 FROM booking_payment_links
            WHERE booking_id=? AND status IN ('creating','created') LIMIT 1
        """, (booking_id,)).fetchone():
            raise APIError("A Razorpay quote link is still active. Wait for payment or cancel the booking before recording an offline payment.", 409)
        if status == "Unpaid" and row["payment_method"] in ("Razorpay", "Credits"):
            raise APIError("Do not mark a captured Razorpay payment unpaid. Review or refund it in Razorpay Dashboard.", 409)
        if row["payment_method"] in ("Razorpay", "Credits"):
            raise APIError("This booking was already settled online. Do not overwrite its payment method.", 409)
        if db.execute("SELECT 1 FROM credit_redemptions WHERE booking_id=? AND status='reserved'", (booking_id,)).fetchone():
            raise APIError("Credits are reserved by an open checkout. Resolve that checkout first.", 409)
        cash = paise(row["price"]) if status == "Paid" and row["price"] is not None else None
        if status == "Paid" and row["payment_status"] != "Paid" and db.execute("""
            SELECT 1 FROM payment_orders
            WHERE booking_id=? AND status IN ('creating','created') LIMIT 1
        """, (booking_id,)).fetchone():
            raise APIError("A Razorpay checkout is still open. Wait for its result before recording an offline payment.", 409)
        db.execute("""UPDATE bookings SET payment_status=?,payment_method=?,
                      paid_at=CASE WHEN ?='Paid' THEN to_char(now() AT TIME ZONE 'utc','YYYY-MM-DD"T"HH24:MI:SS"Z"') ELSE NULL END
                      WHERE id=?""", (status, method, status, booking_id))
        db.execute("UPDATE bookings SET cash_paid_paise=? WHERE id=?", (cash, booking_id))
        process_event(db, booking_id)
    return jsonify(booking_record(booking_id, keep_code=True))


def percent_input(raw, allow_blank):
    if raw in (None, ""):
        if allow_blank:
            return None
        raise APIError("Enter a commission percent from 0 to 100.")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise APIError("Enter a commission percent from 0 to 100.")
    if not 0 <= value <= 100:
        raise APIError("Enter a commission percent from 0 to 100.")
    return value


@owner.get("/commission")
@require_role("admin")
def get_commission():
    row = get_db().execute("SELECT value FROM settings WHERE key='commission_percent'").fetchone()
    return jsonify(percent=float(row["value"]) if row else 0.0)


@owner.put("/commission")
@require_role("admin")
def set_commission():
    value = percent_input(body().get("percent"), False)
    with get_db() as db:
        db.execute("INSERT INTO settings(key,value) VALUES ('commission_percent',?) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", (str(value),))
    return jsonify(percent=value)


@owner.put("/providers/<int:provider_id>/commission")
@require_role("admin")
def set_provider_commission(provider_id):
    value = percent_input(body().get("percent"), True)
    with get_db() as db:
        cursor = db.execute("UPDATE provider_profiles SET commission_percent=? WHERE user_id=?", (value, provider_id))
        if cursor.rowcount == 0:
            raise APIError("Provider not found.", 404)
    return jsonify(provider_record(provider_id, private=True))


@owner.get("/membership-fees")
@require_role("admin")
def get_membership_fees():
    return jsonify(membership_fees())


@owner.put("/membership-fees")
@require_role("admin")
def set_membership_fees():
    data = body()
    db = get_db()
    with db:
        for plan in ("monthly", "annual"):
            raw = data.get(plan)
            if raw in (None, ""):
                db.execute("DELETE FROM settings WHERE key=?", (f"membership_{plan}_fee",))
                continue
            try:
                fee = float(raw)
            except (TypeError, ValueError):
                raise APIError(f"Enter a valid {plan} fee.")
            if not 0 < fee <= 1000000:
                raise APIError(f"Enter a valid {plan} fee.")
            db.execute("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value",
                       (f"membership_{plan}_fee", str(fee)))
    return jsonify(membership_fees())


@owner.get("/whatsapp-template")
@require_role("admin")
def get_whatsapp_template():
    return jsonify(whatsapp.update_config(get_db()))


@owner.get("/whatsapp-delivery")
@require_role("admin")
def get_whatsapp_delivery():
    db = get_db()
    row = db.execute("SELECT value FROM settings WHERE key='whatsapp_last_webhook_at'").fetchone()
    return jsonify(
        webhook_credentials_configured=bool(
            os.environ.get("WHATSAPP_APP_SECRET")
            and 32 <= len(os.environ.get("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "")) <= 256
            and os.environ.get("WHATSAPP_PHONE_NUMBER_ID")
            and os.environ.get("WHATSAPP_BUSINESS_ACCOUNT_ID")
        ),
        last_webhook_received_at=int(row["value"]) if row else None,
        messages=recent_messages(db),
    )


@owner.put("/whatsapp-template")
@require_role("admin")
def set_whatsapp_template():
    template_name = text(body(), "template_name", 1, 100)
    if not re.fullmatch(r"[a-z0-9_]+", template_name):
        raise APIError("Template name may contain lowercase letters, numbers and underscores only.")
    db = get_db()
    with db:
        db.execute(
            "INSERT INTO settings(key,value) VALUES ('whatsapp_update_template',?) "
            "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value",
            (template_name,),
        )
    return jsonify(whatsapp.update_config(db))


@owner.post("/providers/<int:provider_id>/membership")
@require_role("admin")
def add_membership(provider_id):
    data = body()
    plan, method = data.get("plan"), data.get("method")
    if plan not in ("monthly", "annual"):
        raise APIError("Choose monthly or annual.")
    if method not in ("Cash", "UPI", "Other"):
        raise APIError("Choose Cash, UPI or Other.")
    fee = membership_fees()[plan]
    if data.get("amount") not in (None, ""):
        try:
            fee = float(data["amount"])
        except (TypeError, ValueError):
            raise APIError("Enter a valid amount.")
        if not 0 <= fee <= 1000000:
            raise APIError("Enter a valid amount.")
    if fee is None:
        raise APIError(f"Set the {plan} fee first.", 409)
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        record = provider_record(provider_id)
        if not record:
            raise APIError("Provider not found.", 404)
        today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
        current = record.get("membership_expires")
        start = max(today, date.fromisoformat(current) + timedelta(days=1)) if current else today
        end = start + timedelta(days=30 if plan == "monthly" else 365)
        db.execute("INSERT INTO provider_memberships(user_id,plan,amount,method,starts_on,expires_on) VALUES (?,?,?,?,?,?)",
                   (provider_id, plan, fee, method, start.isoformat(), end.isoformat()))
    return jsonify(provider_record(provider_id, private=True))


@owner.delete("/photos/<int:photo_id>")
@require_role("admin")
def delete_photo(photo_id):
    with get_db() as db:
        cursor = db.execute("DELETE FROM provider_photos WHERE id=?", (photo_id,))
        if cursor.rowcount == 0:
            raise APIError("Photo not found.", 404)
    return jsonify(message="Photo removed.")


def category_input(data):
    name = text(data, "name", 2, 80)
    description = text(data, "description", 1, 500)
    icon = text(data, "icon", 1, 30)
    if icon not in ICONS:
        raise APIError("Choose a valid service icon.")
    price = number(data, "base_price", 0, 1000000)
    return name, description, icon, price


@owner.post("/categories")
@require_role("admin")
def create_category():
    values = category_input(body())
    try:
        with get_db() as db:
            cursor = db.execute("INSERT INTO categories(name,description,icon,base_price) VALUES (?,?,?,?)", values)
            cid = cursor.lastrowid
    except IntegrityError:
        raise APIError("A category with this name already exists.", 409)
    return jsonify(next(c for c in categories() if c["id"] == cid)), 201


@owner.patch("/categories/<int:category_id>")
@require_role("admin")
def update_category(category_id):
    values = category_input(body())
    try:
        with get_db() as db:
            cursor = db.execute("UPDATE categories SET name=?,description=?,icon=?,base_price=? WHERE id=?",
                                (*values, category_id))
            if cursor.rowcount == 0:
                raise APIError("Category not found.", 404)
    except IntegrityError:
        raise APIError("A category with this name already exists.", 409)
    return jsonify(next(c for c in categories() if c["id"] == category_id))


@owner.put("/categories/<int:category_id>/image")
@require_role("admin")
def upload_category_image(category_id):
    request.max_content_length = MAX_IMAGE_BYTES
    data = request.get_data()
    kind = image_type(data)
    if not kind:
        raise APIError("Upload a PNG, JPEG or WebP image under 1 MB.")
    db = get_db()
    with db:
        if not db.execute("SELECT 1 FROM categories WHERE id=?", (category_id,)).fetchone():
            raise APIError("Category not found.", 404)
        db.execute("""
            INSERT INTO category_images(category_id,content_type,data) VALUES (?,?,?)
            ON CONFLICT (category_id) DO UPDATE
            SET content_type=EXCLUDED.content_type,data=EXCLUDED.data,
                version=category_images.version+1
        """, (category_id, kind, data))
    return jsonify(next(c for c in categories() if c["id"] == category_id))


@owner.delete("/categories/<int:category_id>/image")
@require_role("admin")
def delete_category_image(category_id):
    with get_db() as db:
        db.execute("DELETE FROM category_images WHERE category_id=?", (category_id,))
    return jsonify(next(c for c in categories() if c["id"] == category_id))


@owner.delete("/categories/<int:category_id>")
@require_role("admin")
def delete_category(category_id):
    db = get_db()
    try:
        with db:
            cursor = db.execute("DELETE FROM categories WHERE id=?", (category_id,))
            if cursor.rowcount == 0:
                raise APIError("Category not found.", 404)
    except IntegrityError:
        raise APIError("This category is used by providers or bookings and cannot be deleted.", 409)
    return jsonify(message="Category deleted.")