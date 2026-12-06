"""Atomic reviewed booking quotes and cash/credit checkout reservations."""
import secrets
import time
import logging
from urllib.parse import quote as urlquote, urlparse
from datetime import datetime, timezone
from flask import g
from .database import get_db
from .security import APIError
from .referrals import current, terms, paise, active_customer, process_event
from . import credits

LOGGER = logging.getLogger(__name__)


def create_quote_payment_link(booking_id, provider_id, amount_paise):
    """Approve a pending quote only after its hosted Razorpay link is safely created."""
    from .payments import _gateway_request

    db = get_db()
    link_ref = secrets.token_hex(12)
    now = int(time.time())
    with db:
        db.execute("BEGIN IMMEDIATE")
        booking = db.execute("SELECT * FROM bookings WHERE id=? FOR UPDATE", (booking_id,)).fetchone()
        if not booking:
            raise APIError("Booking not found.", 404)
        if booking["status"] != "Pending Quote" or booking["payment_status"] == "Paid":
            raise APIError("Only an unpaid request awaiting a quote can be approved this way.", 409)
        provider = db.execute("""
            SELECT u.id FROM users u JOIN provider_profiles p ON p.user_id=u.id
            WHERE u.id=? AND u.role='provider' AND u.status='approved' AND p.category_id=?
        """, (provider_id, booking["category_id"])).fetchone()
        if not provider:
            raise APIError("Assign an approved provider for this service before approving the quote.", 409)
        from .scheduling import validate_assignment
        validate_assignment(db, booking, provider_id, "Approved")
        open_order = db.execute("""
            SELECT id FROM payment_orders WHERE booking_id=? AND status IN ('creating','created')
            FOR UPDATE
        """, (booking_id,)).fetchone()
        if open_order:
            raise APIError("An earlier Razorpay checkout is still open. Resolve it before issuing a quote link.", 409)
        prior_link = db.execute("""
            SELECT id,status FROM booking_payment_links
            WHERE booking_id=? AND status IN ('creating','created','paid','paid_conflict')
            ORDER BY created_at DESC LIMIT 1
        """, (booking_id,)).fetchone()
        if prior_link:
            raise APIError("A quote payment link already exists for this booking.", 409)
        db.execute("""
            INSERT INTO booking_payment_links(id,booking_id,amount_paise,status,created_at)
            VALUES (?,?,?,'creating',?)
        """, (link_ref, booking_id, amount_paise, now))
        category = db.execute("SELECT name FROM categories WHERE id=?", (booking["category_id"],)).fetchone()

    payment_link_id = None
    try:
        remote = _gateway_request("POST", "payment_links", {
            "amount": amount_paise,
            "currency": "INR",
            "accept_partial": False,
            "reference_id": link_ref,
            "description": f"Sajilo booking SJL-{booking_id:05d} - {category['name']}",
            "notify": {"sms": False, "email": False},
            "reminder_enable": False,
            "notes": {
                "sajilo_payment_link_ref": link_ref,
                "sajilo_booking_id": str(booking_id),
            },
        })
        payment_link_id = remote.get("id")
        short_url = remote.get("short_url")
        parsed_url = urlparse(short_url) if isinstance(short_url, str) else None
        if (not isinstance(payment_link_id, str) or not payment_link_id.startswith("plink_")
                or isinstance(remote.get("amount"), bool) or remote.get("amount") != amount_paise
                or remote.get("currency") != "INR"
                or remote.get("status") not in ("created", "issued")
                or (remote.get("reference_id") and remote.get("reference_id") != link_ref)
                or not parsed_url or parsed_url.scheme != "https" or parsed_url.hostname != "rzp.io"):
            raise APIError("Razorpay returned a payment link that did not match the approved quote.", 502)
    except Exception:
        if isinstance(payment_link_id, str) and payment_link_id.startswith("plink_"):
            try:
                _gateway_request("POST", f"payment_links/{urlquote(payment_link_id, safe='')}/cancel")
            except Exception:
                LOGGER.warning("Could not cancel a Razorpay payment link with an invalid response.")
        with db:
            db.execute(
                "UPDATE booking_payment_links SET status='failed' WHERE id=? AND status='creating'",
                (link_ref,),
            )
        raise

    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            link = db.execute(
                "SELECT * FROM booking_payment_links WHERE id=? FOR UPDATE", (link_ref,)
            ).fetchone()
            booking = db.execute(
                "SELECT * FROM bookings WHERE id=? FOR UPDATE", (booking_id,)
            ).fetchone()
            if (not link or link["status"] != "creating" or not booking
                    or booking["status"] != "Pending Quote" or booking["payment_status"] == "Paid"):
                raise APIError("The booking changed while the payment link was being prepared.", 409)
            db.execute("""
                UPDATE booking_payment_links
                SET razorpay_payment_link_id=?,short_url=?,status='created'
                WHERE id=? AND status='creating'
            """, (payment_link_id, short_url, link_ref))
            db.execute("""
                UPDATE bookings SET provider_id=?,
                    provider_name_snapshot=(SELECT name FROM users WHERE id=?),
                    price=?,status='Approved' WHERE id=?
            """, (provider_id, provider_id, amount_paise / 100, booking_id))
    except Exception:
        try:
            _gateway_request("POST", f"payment_links/{urlquote(payment_link_id, safe='')}/cancel")
        except Exception:
            LOGGER.warning("Could not cancel an unrecorded Razorpay payment link.")
        with db:
            db.execute(
                "UPDATE booking_payment_links SET status='failed' WHERE id=? AND status='creating'",
                (link_ref,),
            )
        raise

    return {"id": link_ref, "razorpay_payment_link_id": payment_link_id, "short_url": short_url}


def cancel_booking_payment_links(booking_id):
    """Best-effort revoke of unpaid links; signed paid webhooks still trigger conflict review."""
    from .payments import _gateway_request

    db = get_db()
    with db:
        rows = db.execute("""
            UPDATE booking_payment_links SET status='cancelled'
            WHERE booking_id=? AND status='created'
            RETURNING razorpay_payment_link_id
        """, (booking_id,)).fetchall()
    for row in rows:
        link_id = row["razorpay_payment_link_id"]
        if not link_id:
            continue
        try:
            _gateway_request("POST", f"payment_links/{urlquote(link_id, safe='')}/cancel")
        except Exception:
            LOGGER.warning("Could not revoke a cancelled Sajilo payment link.")


def booking_for_payment(db, bid):
    row = db.execute("SELECT * FROM bookings WHERE id=? AND customer_id=? FOR UPDATE",
                     (bid, g.user["id"])).fetchone()
    if not row:
        raise APIError("Booking not found.", 404)
    if row["status"] not in ("Approved", "Accepted", "Completed") or row["payment_status"] == "Paid":
        raise APIError("Only an approved, unpaid booking can take payment.", 409)
    if row["price"] is None:
        raise APIError("Sajilo must set the final booking price before payment.", 409)
    if db.execute("""
        SELECT 1 FROM booking_payment_links
        WHERE booking_id=? AND status IN ('creating','created')
        LIMIT 1
    """, (bid,)).fetchone():
        raise APIError("Use the secure Razorpay quote link shared by Sajilo for this booking.", 409)
    gross = paise(row["price"])
    if gross < 100:
        raise APIError("This booking has a ₹0 price or is below ₹1, so no online payment is due. Contact Sajilo if the amount is incorrect.", 409)
    return row, gross


def open_order(db, bid):
    return db.execute("""SELECT * FROM payment_orders WHERE booking_id=?
        AND status IN ('creating','created') ORDER BY created_at DESC LIMIT 1 FOR UPDATE""", (bid,)).fetchone()


def quote(db, bid, use):
    credits.expire_reservations(db, g.user["id"])
    booking, gross = booking_for_payment(db, bid)
    _enabled, rules = current(db)  # Pause stops new invitations, not earned-credit redemption.
    existing = open_order(db, bid)
    live = existing and existing["created_at"] >= int(time.time()) - 900
    available, eligible = credits.eligible_amount(db, g.user["id"], gross, rules,
        existing["credit_redemption_id"] if existing else None)
    if live and existing["use_credits"] == use and (existing["gross_paise"] or existing["amount_paise"]) == gross:
        amount = existing["credit_paise"]
    else:
        amount = eligible if use else 0
    return dict(gross_paise=gross, available_credit_paise=available, credit_paise=amount,
                cash_paise=gross - amount, terms=terms(rules), config=rules)


def create_order(bid, use):
    from .payments import _credentials, _gateway_request, _checkout_response
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        active_customer(db, g.user["id"])
        credits.expire_reservations(db, g.user["id"])
        _booking, gross = booking_for_payment(db, bid)
        existing = open_order(db, bid)
        if (existing and existing["created_at"] >= int(time.time()) - 900
                and existing["use_credits"] == use
                and (existing["gross_paise"] or existing["amount_paise"]) == gross):
            if existing["status"] == "creating":
                raise APIError("Payment setup is already in progress. Wait a moment and retry.", 409)
            key_id, _ = _credentials()
            return _checkout_response(existing, key_id, existing["amount_paise"], "Sajilo booking payment")
        # Expired/replaced checkout is never silently reused with another credit amount.
        credits.release_open(db, bid)
        _enabled, rules = current(db)
        _available, amount = credits.eligible_amount(db, g.user["id"], gross, rules)
        amount = amount if use else 0
        cash = gross - amount
        ref = secrets.token_hex(12) if cash else None
        rid = credits.reserve(db, g.user["id"], bid, gross, amount, ref)
        if not cash:
            credits.transition(db, rid, "spend")
            db.execute("""UPDATE bookings SET payment_status='Paid',payment_method='Credits',
                credit_paid_paise=?,cash_paid_paise=0,paid_at=? WHERE id=?""",
                (amount, datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), bid))
            process_event(db, bid)
            return dict(status="paid", zero_cash=True, amount=0, credit_paise=amount, gross_paise=gross)
        key_id, _ = _credentials()
        db.execute("""INSERT INTO payment_orders
            (id,kind,user_id,booking_id,amount_paise,currency,status,created_at,
             gross_paise,credit_paise,use_credits,credit_redemption_id)
            VALUES (?,'booking',?,?,?,'INR','creating',?,?,?,?,?)""",
            (ref, g.user["id"], bid, cash, int(time.time()), gross, amount, use, rid))
    try:
        remote = _gateway_request("POST", "orders", {
            "amount": cash, "currency": "INR", "receipt": "sjl_" + ref,
            "notes": {"sajilo_payment_ref": ref, "kind": "booking"},
        })
        order_id = remote.get("id")
        if (not isinstance(order_id, str) or not order_id.startswith("order_")
                or isinstance(remote.get("amount"), bool) or remote.get("amount") != cash
                or remote.get("currency") != "INR"):
            raise APIError("Razorpay order details did not match. Please try again.", 502)
    except Exception:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE payment_orders SET status='failed' WHERE id=? AND status='creating'", (ref,))
            if rid:
                credits.transition(db, rid, "release")
        raise
    with db:
        db.execute("BEGIN IMMEDIATE")
        order = db.execute("SELECT * FROM payment_orders WHERE id=? FOR UPDATE", (ref,)).fetchone()
        if order["status"] != "creating":
            raise APIError("The booking changed while checkout was being prepared. Review it again.", 409)
        db.execute("UPDATE payment_orders SET razorpay_order_id=?,status='created' WHERE id=?", (order_id, ref))
        row = db.execute("SELECT * FROM payment_orders WHERE id=?", (ref,)).fetchone()
    return _checkout_response(row, key_id, cash, "Sajilo booking payment")


def credit_capture_problem(db, order):
    rid = order["credit_redemption_id"]
    if not order["credit_paise"]:
        return None
    row = db.execute("SELECT * FROM credit_redemptions WHERE id=? FOR UPDATE", (rid,)).fetchone()
    if (not row or row["status"] != "reserved" or row["payment_ref"] != order["id"]
            or row["amount_paise"] != order["credit_paise"]
            or row["total_paise"] != order["gross_paise"]):
        return "The credit reservation was released or changed before capture."
    return None


def processed_refund(db, entity):
    """Signed, gateway-confirmed refunds only; never initiates a cash refund."""
    refund_id, payment_id, amount = entity.get("id"), entity.get("payment_id"), entity.get("amount")
    if (not isinstance(refund_id, str) or not refund_id.startswith("rfnd_")
            or not isinstance(payment_id, str) or isinstance(amount, bool)
            or not isinstance(amount, int) or amount <= 0 or entity.get("status") != "processed"):
        raise APIError("Processed refund details were invalid.")
    db.execute("BEGIN IMMEDIATE")
    event = db.execute("SELECT * FROM gateway_refund_events WHERE id=?", (refund_id,)).fetchone()
    if event and (event["payment_id"] != payment_id or event["amount_paise"] != amount):
        raise APIError("Conflicting refund event.", 409)
    db.execute("INSERT INTO gateway_refund_events VALUES (?,?,?,?) ON CONFLICT(id) DO NOTHING",
               (refund_id, payment_id, amount, int(time.time())))
    order = db.execute("SELECT * FROM payment_orders WHERE razorpay_payment_id=? FOR UPDATE", (payment_id,)).fetchone()
    if not order or order["status"] not in ("paid", "paid_conflict"):
        return
    prior = db.execute("SELECT * FROM payment_refunds WHERE id=?", (refund_id,)).fetchone()
    if prior:
        if prior["payment_ref"] != order["id"] or prior["amount_paise"] != amount:
            raise APIError("Conflicting refund event.", 409)
        return
    total = db.execute("SELECT COALESCE(SUM(amount_paise),0) FROM payment_refunds WHERE payment_ref=?", (order["id"],)).fetchone()[0] + amount
    if total > order["amount_paise"]:
        raise APIError("Refund exceeds the captured cash amount.", 409)
    db.execute("INSERT INTO payment_refunds VALUES (?,?,?,?)", (refund_id, order["id"], amount, int(time.time())))
    if order["kind"] != "booking" or order["status"] != "paid":
        return  # Membership refunds require owner review; no referral credit involved.
    db.execute("SELECT id FROM bookings WHERE id=? FOR UPDATE", (order["booking_id"],)).fetchone()
    db.execute("UPDATE bookings SET payment_refunded_paise=? WHERE id=?", (total, order["booking_id"]))
    if total == order["amount_paise"]:
        credits.restore_booking(db, order["booking_id"])
    process_event(db, order["booking_id"])


def apply_early_refunds(db, payment_id):
    for row in db.execute("SELECT * FROM gateway_refund_events WHERE payment_id=? ORDER BY created_at,id", (payment_id,)).fetchall():
        processed_refund(db, dict(id=row["id"], payment_id=payment_id, amount=row["amount_paise"], status="processed"))
