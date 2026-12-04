"""Integer-paise, append-only credit accounting.

Call mutations inside the caller's BEGIN IMMEDIATE transaction; never commit here.
Reservations debit immediately. Spending a reservation is a zero-value audit event.
Revocation can create debt. Repayment permanently consumes source credit through
paired immutable entries; expiry must never reopen an already repaid reversal.
"""
import time
import uuid
from .security import APIError


def entry(db, uid, grant, kind, amount, key, redemption=None, booking=None, settlement=None):
    db.execute("""INSERT INTO credit_entries
        (id,customer_id,grant_id,redemption_id,booking_id,kind,amount_paise,event_key,created_at,settlement_id)
        VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT (event_key) DO NOTHING""",
        (uuid.uuid4().hex, uid, grant, redemption, booking, kind, amount, key, int(time.time()), settlement))


def lots(db, uid, excluding=None):
    return db.execute("""SELECT gr.*,
        COALESCE(SUM(CASE WHEN e.kind='reserve' AND e.redemption_id=? THEN 0 ELSE e.amount_paise END),0)::bigint AS remaining
        FROM credit_grants gr LEFT JOIN credit_entries e ON e.grant_id=gr.id
        WHERE gr.customer_id=? GROUP BY gr.id ORDER BY gr.expires_at,gr.id""",
        (excluding, uid)).fetchall()


def balance(db, uid, excluding=None):
    now = int(time.time())
    rows = lots(db, uid, excluding)
    net = sum(min(0, r["remaining"]) if r["expires_at"] <= now else r["remaining"] for r in rows)
    return max(0, net), max(0, -net)


def settle_debt(db, uid):
    """Permanent FIFO settlement, under the caller's serialized transaction.

    Each paired transfer closes negative principal on the debt lot, consuming
    the same amount on an unexpired source. Only genuine source remainder expires.
    """
    now = int(time.time())
    rows = lots(db, uid)
    debts = [dict(r) for r in rows if r["remaining"] < 0]
    sources = [dict(r) for r in rows if r["remaining"] > 0 and r["expires_at"] > now]
    index = 0
    for debt in debts:
        while debt["remaining"] < 0 and index < len(sources):
            source = sources[index]
            amount = min(-debt["remaining"], source["remaining"])
            sid = uuid.uuid4().hex
            db.execute("""INSERT INTO credit_debt_settlements
                (id,customer_id,debt_grant_id,source_grant_id,amount_paise,created_at)
                VALUES (?,?,?,?,?,?)""", (sid, uid, debt["id"], source["id"], amount, now))
            entry(db, uid, debt["id"], "settle_in", amount, "debt-in:" + sid, settlement=sid)
            entry(db, uid, source["id"], "settle_out", -amount, "debt-out:" + sid, settlement=sid)
            debt["remaining"] += amount
            source["remaining"] -= amount
            if not source["remaining"]:
                index += 1


def eligible_amount(db, uid, gross, rules, excluding=None):
    available, _ = balance(db, uid, excluding)
    if not rules or gross < rules["redemption_min_paise"]:
        return available, 0
    amount = min(available, gross, rules["redemption_max_paise"], gross * rules["redemption_percent"] // 100)
    # Razorpay requires >= ₹1. Cover entirely, or leave at least ₹1 cash.
    if 0 < gross - amount < 100:
        amount = max(0, gross - 100)
    return available, amount


def reserve(db, uid, bid, gross, amount, payment_ref):
    if amount <= 0:
        return None
    if balance(db, uid)[0] < amount:
        raise APIError("Your available credits changed. Review the payment again.", 409)
    rid = uuid.uuid4().hex
    db.execute("""INSERT INTO credit_redemptions
        (id,booking_id,customer_id,payment_ref,status,amount_paise,total_paise,created_at)
        VALUES (?,?,?,?,'reserved',?,?,?)""", (rid, bid, uid, payment_ref, amount, gross, int(time.time())))
    left = amount
    for lot in lots(db, uid):
        if lot["expires_at"] <= int(time.time()) or lot["remaining"] <= 0:
            continue
        take = min(left, lot["remaining"])
        db.execute("INSERT INTO credit_allocations VALUES (?,?,?)", (rid, lot["id"], take))
        entry(db, uid, lot["id"], "reserve", -take, f"reserve:{rid}:{lot['id']}", rid, bid)
        left -= take
        if not left:
            break
    if left:
        raise APIError("Credits changed while reserving. Please review again.", 409)
    return rid


def transition(db, rid, action):
    row = db.execute("SELECT * FROM credit_redemptions WHERE id=? FOR UPDATE", (rid,)).fetchone()
    if not row:
        raise APIError("Credit reservation was not found.", 409)
    expected, target = {"spend": ("reserved", "spent"), "release": ("reserved", "released"),
                        "restore": ("spent", "restored")}[action]
    if row["status"] != expected:
        return row["status"] == target
    for lot in db.execute("SELECT * FROM credit_allocations WHERE redemption_id=?", (rid,)):
        value = 0 if action == "spend" else lot["amount_paise"]
        entry(db, row["customer_id"], lot["grant_id"], action, value,
              f"{action}:{rid}:{lot['grant_id']}", rid, row["booking_id"])
    db.execute("UPDATE credit_redemptions SET status=? WHERE id=?", (target, rid))
    if action == "restore":
        db.execute("UPDATE bookings SET credit_restored_paise=credit_restored_paise+? WHERE id=?",
                   (row["amount_paise"], row["booking_id"]))
    if action in ("restore", "release"):
        settle_debt(db, row["customer_id"])
    return True


def release_open(db, bid):
    for row in db.execute("SELECT id FROM credit_redemptions WHERE booking_id=? AND status='reserved'", (bid,)).fetchall():
        transition(db, row["id"], "release")
    db.execute("""UPDATE payment_orders SET status='failed'
                  WHERE booking_id=? AND status IN ('creating','created')""", (bid,))


def expire_reservations(db, uid):
    for row in db.execute("""SELECT r.id,o.id AS order_id FROM credit_redemptions r
        JOIN payment_orders o ON o.id=r.payment_ref WHERE r.customer_id=? AND r.status='reserved'
        AND (o.created_at<? OR o.status='failed')""", (uid, int(time.time()) - 900)).fetchall():
        transition(db, row["id"], "release")
        db.execute("UPDATE payment_orders SET status='failed' WHERE id=? AND status IN ('creating','created')", (row["order_id"],))
    settle_debt(db, uid)


def restore_booking(db, bid):
    release_open(db, bid)
    for row in db.execute("SELECT id FROM credit_redemptions WHERE booking_id=? AND status='spent'", (bid,)).fetchall():
        transition(db, row["id"], "restore")


def revoke(db, grant):
    # A revoked reward cannot continue funding an open gateway checkout.
    for row in db.execute("""SELECT DISTINCT r.id,r.booking_id FROM credit_redemptions r
        JOIN credit_allocations a ON a.redemption_id=r.id
        WHERE a.grant_id=? AND r.status='reserved'""", (grant["id"],)).fetchall():
        release_open(db, row["booking_id"])
    entry(db, grant["customer_id"], grant["id"], "revoke", -grant["amount_paise"],
          "revoke:" + grant["id"])
    settle_debt(db, grant["customer_id"])
