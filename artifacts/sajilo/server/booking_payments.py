"""Atomic reviewed booking quotes and cash/credit checkout reservations."""
import secrets
import time
from datetime import datetime, timezone
from flask import g
from .database import get_db
from .security import APIError
from .referrals import current, terms, paise, active_customer, process_event
from . import credits


def booking_for_payment(db, bid):
    row = db.execute("SELECT * FROM bookings WHERE id=? AND customer_id=? FOR UPDATE",
                     (bid, g.user["id"])).fetchone()
    if not row:
        raise APIError("Booking not found.", 404)
    if row["status"] not in ("Approved", "Accepted", "Completed") or row["payment_status"] == "Paid":
        raise APIError("Only an approved, unpaid booking can take payment.", 409)
    if row["price"] is None:
        raise APIError("Sajilo must set the final booking price before payment.", 409)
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
