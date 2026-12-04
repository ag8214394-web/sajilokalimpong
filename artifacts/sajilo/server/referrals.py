"""Owner-published referral versions, signup-only attribution and eligibility."""
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from flask import Blueprint, g, jsonify, redirect, request, session
from .database import get_db
from .security import APIError, body, integer, require_role, text, phone_key
from . import credits

referrals = Blueprint("referrals", __name__)
PREFIX = "/sajilo-api"


def paise(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number < 0 or number > 1000000:
            raise ValueError()
        return int((number * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (ValueError, InvalidOperation, TypeError, OverflowError):
        raise APIError("The booking price is invalid.", 409)


def identity(value):
    # Anti-replay tombstones, not reversible phone/email or a public identifier.
    return hmac.new(os.environ["SESSION_SECRET"].encode(), ("referral:" + value).encode(),
                    hashlib.sha256).hexdigest()


def current(db):
    settings = {r["key"]: r["value"] for r in db.execute(
        "SELECT key,value FROM settings WHERE key IN ('referral_program','referral_enabled')")}
    row = db.execute("SELECT * FROM referral_programs WHERE id=?", (settings.get("referral_program", ""),)).fetchone()
    return settings.get("referral_enabled") == "true" and bool(row), load_rules(row)


def load_rules(row):
    if not row:
        return None
    return {**json.loads(row["rules"]), "version": row["id"]}


def terms(rules):
    if not rules:
        return "Referral rewards are inactive. The owner has not published valid reward terms."
    money = lambda p: f"₹{p / 100:,.2f}"
    milestone = ("a completed booking's gross service price" if rules["milestone"] == "completed"
                 else "a completed and paid booking's cash-paid amount, net of refunds")
    return (
        f"The inviting customer earns {money(rules['reward_paise'])} once per new customer, after {milestone} "
        f"is at least {money(rules['qualifying_min_paise'])}. No signup bonus is given to the invited customer. "
        f"Credits expire {rules['expiry_days']} days after issuance. Lifetime limits per inviter identity: "
        f"{rules['max_referrals']} rewarded friends and {money(rules['earning_cap_paise'])} issued credits, "
        "including subsequently reversed rewards. Accepted invitations retain their original reward terms, even if new invitations pause. "
        f"Current checkout limits: minimum gross booking {money(rules['redemption_min_paise'])}, maximum credits "
        f"{money(rules['redemption_max_paise'])} and {rules['redemption_percent']}% of price per booking. "
        "These published checkout limits apply to future redemptions, including older credits. "
        "Razorpay cash remainder must be at least ₹1, unless credits cover the entire price. "
        "Any cancellation or processed partial/full refund of the qualifying booking revokes its referral reward; "
        "an already spent reward offsets future available credits. Credits redeemed on a cancelled booking or a "
        "fully cash-refunded booking return with their original expiry; partial cash refunds do not return credits. "
        "Cash refunds are never automatic. Credits are not cash, transferable or withdrawable. No retroactive rewards. "
        + rules["terms"]
    )


def active_customer(db, uid):
    row = db.execute("SELECT * FROM users WHERE id=? AND role='customer' AND status='approved' FOR UPDATE", (uid,)).fetchone()
    if not row or (uid == g.user["id"] and row["auth_version"] != g.user["auth_version"]):
        raise APIError("Your customer account changed. Please sign in again.", 401)
    return row


def lookup(db, code):
    if not isinstance(code, str) or not re.fullmatch(r"[a-f0-9]{32}", code):
        return None
    return db.execute("""SELECT c.*,u.phone_key,u.email FROM referral_codes c JOIN users u ON u.id=c.user_id
        WHERE c.code=? AND c.revoked=FALSE AND u.role='customer' AND u.status='approved'""", (code,)).fetchone()


def attach_signup(db, uid, data):
    code = data.get("referral_code") or None
    if not code:
        return
    if data.get("referral_consent") is not True:
        raise APIError("Agree to the referral terms, or remove the optional referral code.")
    enabled, rules = current(db)
    if not enabled:
        raise APIError("Referral rewards are paused. Remove the code to register without rewards.", 409)
    if data.get("referral_program_id") != rules["version"]:
        raise APIError("Referral terms changed. Refresh the referral terms before agreeing.", 409)
    inviter = lookup(db, code)
    user = db.execute("SELECT phone_key,email FROM users WHERE id=?", (uid,)).fetchone()
    if not inviter or inviter["user_id"] == uid:
        raise APIError("This referral code is not available.")
    keys = [identity("phone:" + user["phone_key"])]
    if user["email"]:
        keys.append(identity("email:" + user["email"].lower()))
    if (user["phone_key"] == inviter["phone_key"] or
            user["email"] and inviter["email"] and user["email"].lower() == inviter["email"].lower()):
        raise APIError("You cannot refer yourself.")
    for key in keys:
        if db.execute("SELECT 1 FROM referral_claim_keys WHERE key=?", (key,)).fetchone():
            raise APIError("This customer identity has already claimed a referral.", 409)
    now = int(time.time())
    for key in keys:
        db.execute("INSERT INTO referral_claim_keys VALUES (?,?)", (key, now))
    db.execute("""INSERT INTO referrals(id,referrer_id,referrer_key,invitee_id,program_id,created_at)
                  VALUES (?,?,?,?,?,?)""", (uuid.uuid4().hex, inviter["user_id"], inviter["identity_key"],
                                           uid, rules["version"], now))


def process_event(db, bid):
    """Run inside the same serialized booking/payment transaction. Never scan history."""
    booking = db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    if not booking:
        return
    ref = db.execute("SELECT * FROM referrals WHERE invitee_id=? FOR UPDATE", (booking["customer_id"],)).fetchone()
    if not ref:
        return
    rules = load_rules(db.execute("SELECT * FROM referral_programs WHERE id=?", (ref["program_id"],)).fetchone())
    if ref["status"] == "credited":
        if ref["qualifying_booking_id"] == bid and (
                booking["status"] == "Cancelled" or booking["payment_refunded_paise"] > 0 or
                rules["milestone"] == "completed_paid" and booking["payment_status"] != "Paid"):
            grant = db.execute("SELECT * FROM credit_grants WHERE referral_id=?", (ref["id"],)).fetchone()
            credits.revoke(db, grant)
            db.execute("UPDATE referrals SET status='reversed',reason='Qualifying booking cancelled or payment reversed.' WHERE id=?",
                       (ref["id"],))
        return
    if ref["status"] != "pending" or booking["status"] != "Completed" or booking["payment_refunded_paise"] > 0:
        return
    if rules["milestone"] == "completed_paid":
        if booking["payment_status"] != "Paid":
            return
        amount = booking["cash_paid_paise"]
        if amount is None:  # Existing offline payment path.
            if booking["price"] is None:
                return
            amount = paise(booking["price"])
    else:
        if booking["price"] is None:
            return
        amount = paise(booking["price"])
    if amount < rules["qualifying_min_paise"]:
        return
    eligible_accounts = db.execute("""SELECT COUNT(*) FROM users WHERE id IN (?,?)
        AND role='customer' AND status='approved'""", (ref["invitee_id"], ref["referrer_id"])).fetchone()[0]
    totals = db.execute("""SELECT COUNT(*) AS n,COALESCE(SUM(c.amount_paise),0) AS amount
        FROM credit_grants c JOIN referrals r ON r.id=c.referral_id WHERE r.referrer_key=?""",
        (ref["referrer_key"],)).fetchone()
    if eligible_accounts != 2 or totals["n"] >= rules["max_referrals"] or totals["amount"] + rules["reward_paise"] > rules["earning_cap_paise"]:
        db.execute("UPDATE referrals SET status='ineligible',reason='Account unavailable or lifetime reward cap reached.' WHERE id=?", (ref["id"],))
        return
    gid, now = uuid.uuid4().hex, int(time.time())
    db.execute("INSERT INTO credit_grants VALUES (?,?,?,?,?,?)",
        (gid, ref["referrer_id"], ref["id"], rules["reward_paise"], now + rules["expiry_days"] * 86400, now))
    credits.entry(db, ref["referrer_id"], gid, "issue", rules["reward_paise"], "issue:" + ref["id"], booking=bid)
    credits.settle_debt(db, ref["referrer_id"])
    db.execute("UPDATE referrals SET status='credited',qualifying_booking_id=? WHERE id=?", (bid, ref["id"]))


def retire_customer(db, uid):
    for row in db.execute("SELECT booking_id FROM credit_redemptions WHERE customer_id=? AND status='reserved'", (uid,)).fetchall():
        credits.release_open(db, row["booking_id"])
    db.execute("UPDATE referral_codes SET revoked=TRUE WHERE user_id=?", (uid,))
    db.execute("""UPDATE referrals SET status='ineligible',reason='Customer account removed.'
                  WHERE status='pending' AND (referrer_id=? OR invitee_id=?)""", (uid, uid))


def page(db, kind, uid, before=None):
    table = "credit_entries" if kind == "ledger" else "referrals"
    column = "customer_id" if kind == "ledger" else "referrer_id"
    args, clause = [uid], ""
    if before:
        row = db.execute(f"SELECT id,created_at FROM {table} WHERE id=? AND {column}=?", (before, uid)).fetchone()
        if not row:
            raise APIError("History position was not found.", 404)
        clause = " AND (created_at,id)<(?,?)"
        args += [row["created_at"], row["id"]]
    fields = ("id,kind,amount_paise,created_at,booking_id,grant_id" if kind == "ledger" else
              "id,status,reason,created_at,program_id,qualifying_booking_id")
    if kind == "ledger":
        fields += """,(SELECT expires_at FROM credit_grants WHERE id=credit_entries.grant_id) AS expires_at,
            CASE WHEN kind NOT IN ('issue','revoke') AND booking_id IS NOT NULL
            THEN 'SJL-'||LPAD(booking_id::text,5,'0') ELSE '' END AS booking_reference"""
    else:
        fields += """,(SELECT (rules::jsonb->>'reward_paise')::bigint FROM referral_programs WHERE id=referrals.program_id) AS reward_paise,
            (SELECT expires_at FROM credit_grants WHERE referral_id=referrals.id) AS expires_at"""
    rows = [dict(r) for r in db.execute(f"SELECT {fields} FROM {table} WHERE {column}=?{clause} ORDER BY created_at DESC,id DESC LIMIT 51", args)]
    for row in rows:
        row.pop("qualifying_booking_id", None)
        if row.get("kind") in ("issue", "revoke"):
            row.pop("booking_id", None)
        if row.get("kind") in ("settle_in", "settle_out"):
            row["description"] = ("Reversed reward debt repaid" if row["kind"] == "settle_in"
                                  else "Credits used to repay reversed reward")
    more = rows[49]["id"] if len(rows) > 50 else None
    return rows[:50], more


def customer_response(db):
    enabled, rules = current(db)
    code = db.execute("SELECT code FROM referral_codes WHERE user_id=? AND revoked=FALSE", (g.user["id"],)).fetchone()
    amount, debt = credits.balance(db, g.user["id"])
    invited, invite_next = page(db, "invitations", g.user["id"])
    ledger, next_id = page(db, "ledger", g.user["id"])
    reserved = db.execute("SELECT COALESCE(SUM(amount_paise),0) FROM credit_redemptions WHERE customer_id=? AND status='reserved'", (g.user["id"],)).fetchone()[0]
    return dict(enabled=enabled, config=rules, terms=terms(rules), code=code["code"] if code else None,
        invite_path="/r/" + code["code"] if code else None, balance_paise=amount, debt_paise=debt,
        reserved_paise=int(reserved), invitations=invited, invitations_next=invite_next, ledger=ledger, ledger_next=next_id)


@referrals.get("/r/<code>")
def invitation(code):
    if g.user:
        return redirect("/rewards" if g.user["role"] == "customer" else "/")
    if not lookup(get_db(), code):
        raise APIError("This referral invitation is unavailable.", 404)
    session["referral_code"] = code
    return redirect("/signup")


@referrals.get(PREFIX + "/referrals/signup")
def signup_info():
    code = request.args.get("code", session.get("referral_code"))
    if not lookup(get_db(), code):
        return jsonify(code=None, enabled=False, terms="No valid referral invitation selected.", program_id=None, config=None)
    if not g.user:
        session["referral_code"] = code
    enabled, rules = current(get_db())
    return jsonify(code=code, enabled=enabled, terms=terms(rules),
                   program_id=rules["version"] if rules else None, config=rules)


@referrals.get(PREFIX + "/referrals")
@require_role("customer")
def my_rewards():
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        credits.expire_reservations(db, g.user["id"])
        response = customer_response(db)
    return jsonify(response)


@referrals.post(PREFIX + "/referrals/code")
@require_role("customer")
def my_code():
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        user = active_customer(db, g.user["id"])
        db.execute("""INSERT INTO referral_codes(user_id,code,identity_key) VALUES (?,?,?)
            ON CONFLICT (user_id) DO NOTHING""", (user["id"], uuid.uuid4().hex, identity("phone:" + (user["phone_key"] or phone_key(user["mobile"])))))
    return jsonify(customer_response(db))


@referrals.get(PREFIX + "/referrals/<kind>")
@require_role("customer")
def reward_page(kind):
    if kind not in ("ledger", "invitations"):
        raise APIError("History not found.", 404)
    rows, next_id = page(get_db(), kind, g.user["id"], request.args.get("before"))
    return jsonify(**{kind: rows, kind + "_next": next_id})


@referrals.get(PREFIX + "/owner/referrals")
@require_role("admin")
def owner_rules():
    db = get_db()
    enabled, rules = current(db)
    totals = dict(db.execute("""SELECT
        COALESCE(SUM(CASE WHEN kind='issue' THEN amount_paise ELSE 0 END),0) AS issued_paise,
        COALESCE(-SUM(CASE WHEN kind='revoke' THEN amount_paise ELSE 0 END),0) AS revoked_paise FROM credit_entries""").fetchone())
    for status, name in (("reserved", "reserved_paise"), ("spent", "spent_paise")):
        totals[name] = db.execute("SELECT COALESCE(SUM(amount_paise),0) FROM credit_redemptions WHERE status=?", (status,)).fetchone()[0]
    totals = {key: int(value) for key, value in totals.items()}
    recent = [dict(r) for r in db.execute("SELECT id,customer_id,kind,amount_paise,booking_id,created_at FROM credit_entries ORDER BY created_at DESC,id DESC LIMIT 100")]
    return jsonify(enabled=enabled, config=rules, terms=terms(rules), summary=totals, recent=recent)


@referrals.put(PREFIX + "/owner/referrals")
@require_role("admin")
def save_rules():
    data = body()
    if not isinstance(data.get("enabled"), bool):
        raise APIError("Choose whether referral invitations are enabled.")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if set(data) != {"enabled"} or data["enabled"]:
            rules = {}
            for key, low, high in (
                ("reward_paise", 100, 100000000), ("expiry_days", 1, 3650),
                ("max_referrals", 1, 10000), ("earning_cap_paise", 100, 10000000000),
                ("qualifying_min_paise", 0, 100000000), ("redemption_min_paise", 0, 100000000),
                ("redemption_max_paise", 100, 100000000), ("redemption_percent", 1, 100)):
                rules[key] = integer(data, key, low, high)
            rules["milestone"] = data.get("milestone")
            rules["terms"] = text(data, "terms", 20, 5000)
            if rules["milestone"] not in ("completed", "completed_paid"):
                raise APIError("Choose the qualifying milestone.")
            if data.get("policy_ack") is not True or rules["earning_cap_paise"] < rules["reward_paise"]:
                raise APIError("Accept the published credit policy and set an earning cap of at least one reward.")
            version = uuid.uuid4().hex
            db.execute("INSERT INTO referral_programs VALUES (?,?,?)", (version, json.dumps(rules), int(time.time())))
            db.execute("INSERT INTO settings VALUES ('referral_program',?) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value", (version,))
        db.execute("INSERT INTO settings VALUES ('referral_enabled',?) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value",
                   ("true" if data["enabled"] else "false",))
    return owner_rules()
