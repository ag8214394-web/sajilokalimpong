"""Razorpay checkout, server-side verification and payment webhooks."""
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.request
import base64
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import Blueprint, g, jsonify, request

from .database import get_db, membership_fees
from .security import APIError, body, require_role

payments = Blueprint("payments", __name__, url_prefix="/sajilo-api/payments")
LOGGER = logging.getLogger(__name__)
MAX_AMOUNT_PAISE = 100_000_000


def _credentials():
    key_id = os.environ.get("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.environ.get("RAZORPAY_KEY_SECRET", "").strip()
    if not key_id or not key_secret:
        raise APIError("Razorpay is not configured yet. Ask the Sajilo owner to finish payment setup.", 503)
    return key_id, key_secret


def _gateway_request(method, path, payload=None):
    key_id, key_secret = _credentials()
    url = "https://api.razorpay.com/v1/" + path.lstrip("/")
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8") if payload is not None else None
    auth = (key_id + ":" + key_secret).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": "Basic " + base64.b64encode(auth).decode("ascii"),
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            result = json.loads(response.read(1_000_000).decode("utf-8"))
    except urllib.error.HTTPError as error:
        LOGGER.warning("Razorpay API returned HTTP %s for %s", error.code, method)
        raise APIError("Razorpay could not process this request. Please try again.", 502)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError):
        LOGGER.warning("Razorpay API request failed for %s", method)
        raise APIError("Razorpay is temporarily unavailable. Please try again.", 502)
    if not isinstance(result, dict):
        raise APIError("Razorpay returned an invalid response. Please try again.", 502)
    return result


def _amount_paise(value):
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        raise APIError("This payment amount is invalid.", 409)
    paise = int(amount * 100)
    if paise < 100 or paise > MAX_AMOUNT_PAISE:
        raise APIError("Payment amount must be between ₹1 and ₹10,00,000.", 409)
    return paise


def _created_time(row):
    return int(row["created_at"])


def _existing_order(db, kind, amount_paise, booking_id=None, provider_id=None, plan=None):
    if kind == "booking":
        row = db.execute("""
            SELECT * FROM payment_orders
            WHERE kind='booking' AND booking_id=? AND status IN ('creating','created')
            ORDER BY created_at DESC LIMIT 1 FOR UPDATE
        """, (booking_id,)).fetchone()
    else:
        row = db.execute("""
            SELECT * FROM payment_orders
            WHERE kind='membership' AND provider_id=? AND membership_plan=?
              AND status IN ('creating','created')
            ORDER BY created_at DESC LIMIT 1 FOR UPDATE
        """, (provider_id, plan)).fetchone()
    if not row:
        return None
    if _created_time(row) < int(time.time()) - 900 or row["amount_paise"] != amount_paise:
        db.execute("UPDATE payment_orders SET status='failed' WHERE id=?", (row["id"],))
        return None
    if row["status"] == "creating" or not row["razorpay_order_id"]:
        raise APIError("Payment setup is already in progress. Wait a moment and try again.", 409)
    return row


def _checkout_response(row, key_id, amount, description):
    return {
        "payment_ref": row["id"],
        "key_id": key_id,
        "order_id": row["razorpay_order_id"],
        "amount": row["amount_paise"],
        "gross_paise": row.get("gross_paise") or row["amount_paise"],
        "credit_paise": row.get("credit_paise", 0),
        "currency": "INR",
        "description": description,
        "prefill": {
            "name": g.user["name"],
            "email": g.user["email"] or "",
            "contact": g.user["mobile"],
        },
    }


def _reserve_order(kind, amount_paise, booking_id=None, provider_id=None, plan=None):
    key_id, _key_secret = _credentials()
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        if kind == "booking":
            existing = _existing_order(db, kind, amount_paise, booking_id=booking_id)
        else:
            existing = _existing_order(db, kind, amount_paise, provider_id=provider_id, plan=plan)
        if existing:
            return _checkout_response(
                existing, key_id, amount_paise,
                "Sajilo booking payment" if kind == "booking" else f"Sajilo {plan} membership",
            )
        ref = secrets.token_hex(12)
        now = int(time.time())
        db.execute("""
            INSERT INTO payment_orders
                (id,kind,user_id,booking_id,provider_id,membership_plan,amount_paise,
                 currency,status,created_at)
            VALUES (?,?,?,?,?,?,?,'INR','creating',?)
        """, (ref, kind, g.user["id"], booking_id, provider_id, plan, amount_paise, now))

    description = "Sajilo booking payment" if kind == "booking" else f"Sajilo {plan} membership"
    try:
        remote = _gateway_request("POST", "orders", {
            "amount": amount_paise,
            "currency": "INR",
            "receipt": "sjl_" + ref,
            "notes": {"sajilo_payment_ref": ref, "kind": kind},
        })
        order_id = remote.get("id")
        if not isinstance(order_id, str) or not order_id.startswith("order_"):
            raise APIError("Razorpay returned an invalid order. Please try again.", 502)
        if remote.get("amount") != amount_paise or remote.get("currency") != "INR":
            raise APIError("Razorpay order details did not match. Please try again.", 502)
    except Exception:
        with db:
            db.execute("UPDATE payment_orders SET status='failed' WHERE id=? AND status='creating'", (ref,))
        raise

    with db:
        cursor = db.execute(
            "UPDATE payment_orders SET razorpay_order_id=?,status='created' WHERE id=? AND status='creating'",
            (order_id, ref),
        )
        if cursor.rowcount != 1:
            raise APIError("Payment order could not be saved. Please try again.", 500)
        row = db.execute("SELECT * FROM payment_orders WHERE id=?", (ref,)).fetchone()
    return _checkout_response(row, key_id, amount_paise, description)


@payments.post("/bookings/<int:booking_id>/order")
@require_role("customer")
def create_booking_order(booking_id):
    from .booking_payments import create_order
    data = body()
    use = data.get("use_credits", False)
    if not isinstance(use, bool):
        raise APIError("Choose whether to use credits.")
    return jsonify(create_order(booking_id, use))


@payments.get("/bookings/<int:booking_id>/quote")
@require_role("customer")
def booking_quote(booking_id):
    from .booking_payments import quote
    use = request.args.get("use_credits", "false")
    if use not in ("true", "false"):
        raise APIError("Choose whether to use credits.")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        result = quote(db, booking_id, use == "true")
    return jsonify(result)


@payments.post("/membership/order")
@require_role("provider")
def create_membership_order():
    data = body()
    plan = data.get("plan")
    if plan not in ("monthly", "annual"):
        raise APIError("Choose the monthly or annual membership.")
    fees = membership_fees()
    fee = fees[plan]
    if fee is None:
        raise APIError(f"The {plan} membership fee has not been set by Sajilo yet.", 409)
    amount = _amount_paise(fee)
    return jsonify(_reserve_order(
        "membership", amount, provider_id=g.user["id"], plan=plan,
    ))


def _mark_captured(payment_ref, payment):
    payment_id = payment.get("id")
    order_id = payment.get("order_id")
    amount = payment.get("amount")
    currency = payment.get("currency")
    if (not isinstance(payment_id, str) or not payment_id.startswith("pay_")
            or not isinstance(order_id, str) or not order_id.startswith("order_")
            or isinstance(amount, bool) or not isinstance(amount, int)
            or currency != "INR"):
        raise APIError("Payment details from Razorpay were incomplete.", 400)

    db = get_db()
    now = int(time.time())
    with db:
        db.execute("BEGIN IMMEDIATE")
        order = db.execute(
            "SELECT * FROM payment_orders WHERE id=? AND razorpay_order_id=? FOR UPDATE",
            (payment_ref, order_id),
        ).fetchone()
        if not order:
            raise APIError("Payment order was not found.", 404)
        if amount != order["amount_paise"]:
            raise APIError("Payment amount does not match the Sajilo order.", 400)
        if order["status"] in ("paid", "paid_conflict"):
            if order["razorpay_payment_id"] != payment_id:
                raise APIError("A different payment was already recorded for this order.", 409)
            if order["status"] == "paid_conflict":
                return {"status": "paid_conflict", "message": "Payment was captured but needs Sajilo owner review."}
            return {"status": "paid", "message": "Payment already confirmed."}

        conflict = None
        if order["kind"] == "booking":
            from .booking_payments import credit_capture_problem
            from .referrals import paise, process_event
            from . import credits
            payer = db.execute(
                "SELECT role,status FROM users WHERE id=?", (order["user_id"],)
            ).fetchone()
            prior_capture = db.execute("""
                SELECT id FROM payment_orders
                WHERE booking_id=? AND id<>? AND status='paid' LIMIT 1
            """, (order["booking_id"], payment_ref)).fetchone()
            booking = db.execute("""
                SELECT id,status,payment_status,payment_method,price
                FROM bookings WHERE id=? FOR UPDATE
            """, (order["booking_id"],)).fetchone()
            if not payer or payer["role"] != "customer" or payer["status"] != "approved":
                conflict = "Customer account was anonymized before payment confirmation."
            elif prior_capture:
                conflict = "Another Razorpay order for this booking was already captured."
            elif not booking:
                conflict = "Booking no longer exists."
            elif booking["status"] == "Cancelled":
                conflict = "The booking was cancelled before payment confirmation."
            elif booking["payment_status"] == "Paid" and booking["payment_method"] != "Razorpay":
                conflict = "The booking was marked paid separately while checkout was open."
            elif booking["price"] is None or paise(booking["price"]) != (order["gross_paise"] or order["amount_paise"]):
                conflict = "The booking price changed while checkout was open."
            elif credit_capture_problem(db, order):
                conflict = "The credit reservation was released or changed before capture."
            else:
                if order["credit_redemption_id"]:
                    credits.transition(db, order["credit_redemption_id"], "spend")
                db.execute("""
                    UPDATE bookings SET payment_status='Paid',payment_method='Razorpay',paid_at=?,
                        credit_paid_paise=?,cash_paid_paise=?
                    WHERE id=? AND payment_status='Unpaid'
                """, (datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                      order["credit_paise"], order["amount_paise"], booking["id"]))
            if conflict and order["credit_redemption_id"]:
                credits.transition(db, order["credit_redemption_id"], "release")
        else:
            provider = db.execute(
                "SELECT id,status FROM users WHERE id=? AND role='provider' FOR UPDATE",
                (order["provider_id"],),
            ).fetchone()
            if not provider or provider["status"] != "approved":
                conflict = "Provider account is no longer active."
            else:
                today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
                current = db.execute(
                    "SELECT expires_on FROM provider_memberships WHERE user_id=? ORDER BY expires_on DESC LIMIT 1",
                    (provider["id"],),
                ).fetchone()
                start = max(today, date.fromisoformat(current["expires_on"]) + timedelta(days=1)) if current else today
                end = start + timedelta(days=30 if order["membership_plan"] == "monthly" else 365)
                db.execute("""
                    INSERT INTO provider_memberships(user_id,plan,amount,method,starts_on,expires_on)
                    VALUES (?,?,?,'Razorpay',?,?)
                """, (provider["id"], order["membership_plan"], order["amount_paise"] / 100,
                      start.isoformat(), end.isoformat()))

        state = "paid_conflict" if conflict else "paid"
        db.execute("""
            UPDATE payment_orders SET status=?,razorpay_payment_id=?,paid_at=?
            WHERE id=?
        """, (state, payment_id, now, payment_ref))
        from .booking_payments import apply_early_refunds
        apply_early_refunds(db, payment_id)
        if not conflict and order["kind"] == "booking":
            process_event(db, order["booking_id"])
    if conflict:
        LOGGER.warning("Captured Razorpay payment %s needs owner review: %s", payment_id, conflict)
        return {"status": "paid_conflict", "message": "Payment was captured but needs Sajilo owner review."}
    return {"status": "paid", "message": "Payment confirmed."}


def _mark_payment_link_paid(payment_link, payment=None):
    """Record a signed, full-amount hosted-link payment or flag it for manual review."""
    link_id = payment_link.get("id")
    amount = payment_link.get("amount")
    amount_paid = payment_link.get("amount_paid")
    currency = payment_link.get("currency")
    payment_id = payment.get("id") if isinstance(payment, dict) else None
    if (not isinstance(link_id, str) or not link_id.startswith("plink_")
            or isinstance(amount, bool) or not isinstance(amount, int)
            or isinstance(amount_paid, bool) or not isinstance(amount_paid, int)
            or currency != "INR" or payment_link.get("status") != "paid"):
        raise APIError("Razorpay payment-link details were incomplete.", 400)
    if payment_id is not None and (not isinstance(payment_id, str)
                                   or not re.fullmatch(r"pay_[A-Za-z0-9]+", payment_id)):
        raise APIError("Razorpay payment details were invalid.", 400)
    if payment is not None:
        payment_amount = payment.get("amount")
        if (payment.get("status") != "captured" or isinstance(payment_amount, bool)
                or not isinstance(payment_amount, int)):
            raise APIError("Razorpay payment was not captured.", 400)

    db = get_db()
    now = int(time.time())
    paid_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    conflict = None
    with db:
        db.execute("BEGIN IMMEDIATE")
        link = db.execute(
            "SELECT * FROM booking_payment_links WHERE razorpay_payment_link_id=? FOR UPDATE",
            (link_id,),
        ).fetchone()
        if not link:
            return {"status": "ignored", "message": "Payment link was not created by Sajilo."}
        if link["status"] in ("paid", "paid_conflict"):
            if payment_id is None or link["razorpay_payment_id"] in (None, payment_id):
                return {"status": link["status"], "message": "Payment already recorded."}
            conflict = "A different payment was already recorded for this link."
        elif amount != link["amount_paise"] or amount_paid != link["amount_paise"]:
            conflict = "The Razorpay payment-link amount did not match Sajilo's approved quote."
        elif payment is not None and (payment.get("currency") != "INR"
                                      or payment.get("amount") != link["amount_paise"]):
            conflict = "The captured Razorpay payment amount did not match the approved quote."
        elif link["status"] != "created":
            conflict = "A payment arrived for a link Sajilo had cancelled or marked expired."

        booking = db.execute(
            "SELECT * FROM bookings WHERE id=? FOR UPDATE", (link["booking_id"],)
        ).fetchone()
        if not booking:
            conflict = conflict or "The booking no longer exists."
        elif booking["status"] not in ("Approved", "Accepted", "Completed"):
            conflict = conflict or "The booking was cancelled or changed before payment confirmation."
        elif booking["price"] is None or _amount_paise(booking["price"]) != link["amount_paise"]:
            conflict = conflict or "The booking price changed after the payment link was issued."
        elif booking["payment_status"] != "Unpaid":
            conflict = conflict or "The booking was marked paid separately before this link settled."

        state = "paid_conflict" if conflict else "paid"
        if payment_id:
            prior = db.execute(
                "SELECT id FROM booking_payment_links WHERE razorpay_payment_id=? AND id<>?",
                (payment_id, link["id"]),
            ).fetchone()
            if prior:
                conflict = "This Razorpay payment ID was already used for another booking."
                state = "paid_conflict"
                payment_id = None
        db.execute("""
            UPDATE booking_payment_links
            SET status=?,razorpay_payment_id=?,paid_at=?
            WHERE id=?
        """, (state, payment_id, now, link["id"]))
        if not conflict and booking:
            db.execute("""
                UPDATE bookings SET payment_status='Paid',payment_method='Razorpay',
                    paid_at=?,cash_paid_paise=?,credit_paid_paise=0
                WHERE id=? AND payment_status='Unpaid'
            """, (paid_at, link["amount_paise"], booking["id"]))
            from .referrals import process_event
            process_event(db, booking["id"])
    if conflict:
        LOGGER.warning("Razorpay payment link %s needs owner review: %s", link_id, conflict)
        return {"status": "paid_conflict", "message": "Payment was captured but needs Sajilo owner review."}
    return {"status": "paid", "message": "Payment confirmed."}


@payments.post("/verify")
@require_role("customer", "provider")
def verify_payment():
    data = body()
    payment_ref = data.get("payment_ref")
    order_id = data.get("razorpay_order_id")
    payment_id = data.get("razorpay_payment_id")
    signature = data.get("razorpay_signature")
    if (not isinstance(payment_ref, str) or not re.fullmatch(r"[a-f0-9]{24}", payment_ref)
            or not isinstance(order_id, str) or not order_id.startswith("order_")
            or not isinstance(payment_id, str) or not re.fullmatch(r"pay_[A-Za-z0-9]+", payment_id)
            or not isinstance(signature, str) or not re.fullmatch(r"[a-f0-9]{64}", signature)):
        raise APIError("Payment confirmation details are invalid.")
    row = get_db().execute("""
        SELECT * FROM payment_orders
        WHERE id=? AND razorpay_order_id=? AND user_id=?
    """, (payment_ref, order_id, g.user["id"])).fetchone()
    if not row:
        raise APIError("Payment order was not found.", 404)
    if row["status"] == "paid":
        return jsonify(status="paid", message="Payment already confirmed.")

    _key_id, key_secret = _credentials()
    expected = hmac.new(
        key_secret.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise APIError("Razorpay payment signature could not be verified.", 400)

    remote = _gateway_request("GET", "payments/" + payment_id)
    if remote.get("order_id") != order_id:
        raise APIError("Payment does not belong to this Sajilo order.", 400)
    if remote.get("status") != "captured":
        raise APIError("Payment is not captured yet. Please wait before trying again.", 409)
    result = _mark_captured(payment_ref, remote)
    return jsonify(result), 200 if result["status"] == "paid" else 409


@payments.post("/webhook")
def razorpay_webhook():
    webhook_secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
    if not webhook_secret:
        raise APIError("Razorpay webhook is not configured.", 503)
    raw = request.get_data(cache=True)
    signature = request.headers.get("X-Razorpay-Signature", "")
    if len(raw) > 256 * 1024 or not re.fullmatch(r"[a-f0-9]{64}", signature):
        raise APIError("Invalid Razorpay webhook signature.", 403)
    expected = hmac.new(webhook_secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise APIError("Invalid Razorpay webhook signature.", 403)
    try:
        event = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise APIError("Invalid Razorpay webhook payload.", 400)
    if not isinstance(event, dict):
        raise APIError("Invalid Razorpay webhook payload.", 400)
    kind = event.get("event")
    payload = event.get("payload")
    if kind == "refund.processed":
        from .booking_payments import processed_refund
        refund_payload = payload.get("refund") if isinstance(payload, dict) else None
        refund = refund_payload.get("entity") if isinstance(refund_payload, dict) else None
        if not isinstance(refund, dict):
            raise APIError("Refund event was incomplete.")
        with get_db() as db:
            processed_refund(db, refund)
        return jsonify(received=True)
    if kind == "payment_link.paid":
        link_payload = payload.get("payment_link") if isinstance(payload, dict) else None
        link = link_payload.get("entity") if isinstance(link_payload, dict) else None
        payment_payload = payload.get("payment") if isinstance(payload, dict) else None
        payment = payment_payload.get("entity") if isinstance(payment_payload, dict) else None
        if not isinstance(link, dict):
            raise APIError("Payment-link event was incomplete.", 400)
        return jsonify(received=True, result=_mark_payment_link_paid(
            link, payment if isinstance(payment, dict) else None
        ))
    if kind in ("payment_link.cancelled", "payment_link.expired"):
        link_payload = payload.get("payment_link") if isinstance(payload, dict) else None
        link = link_payload.get("entity") if isinstance(link_payload, dict) else None
        if isinstance(link, dict) and isinstance(link.get("id"), str):
            state = "cancelled" if kind == "payment_link.cancelled" else "expired"
            with get_db() as db:
                db.execute("""
                    UPDATE booking_payment_links SET status=?
                    WHERE razorpay_payment_link_id=? AND status='created'
                """, (state, link["id"]))
        return jsonify(received=True)
    payment_payload = payload.get("payment") if isinstance(payload, dict) else None
    entity = payment_payload.get("entity") if isinstance(payment_payload, dict) else None
    if not isinstance(entity, dict):
        return jsonify(received=True)
    order = get_db().execute(
        "SELECT id,status,credit_redemption_id FROM payment_orders WHERE razorpay_order_id=?",
        (entity.get("order_id"),),
    ).fetchone()
    if not order:
        return jsonify(received=True)
    if kind == "payment.captured" and entity.get("status") == "captured":
        _mark_captured(order["id"], entity)
    elif kind == "payment.failed" and order["status"] not in ("paid", "paid_conflict"):
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                UPDATE payment_orders SET status='failed'
                WHERE id=? AND status IN ('creating','created','failed')
            """, (order["id"],))
            if order["credit_redemption_id"]:
                from . import credits
                credits.transition(db, order["credit_redemption_id"], "release")
    return jsonify(received=True)
