"""Published slots, atomic capacity and in-app availability notifications.

Write paths share the existing booking advisory lock. Slot times are immutable:
pause a slot and publish a replacement rather than moving a customer's reservation.
"""
import time
import uuid
from datetime import datetime, timedelta, timezone, date, time as clock_time
from zoneinfo import ZoneInfo
from flask import Blueprint, g, jsonify, request
from .database import booking_record, get_db
from .security import APIError, body, integer, require_role, text
from .arrival import stop_tracking

scheduling = Blueprint("scheduling", __name__, url_prefix="/sajilo-api")
IST = ZoneInfo("Asia/Kolkata")
ACTIVE = "('Pending Quote','Pending','Approved','Accepted')"
SLOTS = """SELECT s.*,u.name AS provider_name,u.status AS provider_status,
           COALESCE(sa.available,TRUE) AS service_available,sa.reason AS service_reason,
           COALESCE(pa.available,TRUE) AS provider_available,pa.reason AS provider_reason,
           (SELECT bp.reason FROM provider_busy_periods bp WHERE bp.provider_id=s.provider_id
             AND bp.start_at<s.end_at AND bp.end_at>s.start_at LIMIT 1) AS busy_reason,
           EXISTS(SELECT 1 FROM bookings bk WHERE bk.provider_id=s.provider_id
             AND bk.status IN ('Pending Quote','Pending','Approved','Accepted')
             AND bk.scheduled_at::timestamptz<s.end_at
             AND COALESCE(bk.schedule_end_at,bk.scheduled_at::timestamptz+interval '1 hour')>s.start_at) AS booking_busy,
           (SELECT COUNT(*) FROM bookings b WHERE b.slot_id=s.id AND b.status<>'Cancelled') AS reserved
           FROM working_slots s LEFT JOIN users u ON u.id=s.provider_id
           LEFT JOIN service_availability sa ON sa.category_id=s.category_id
           LEFT JOIN provider_availability pa ON pa.provider_id=s.provider_id"""


def iso(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if value else None


def instant(value):
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None:
            raise ValueError()
        return result.astimezone(timezone.utc)
    except (AttributeError, ValueError, TypeError):
        raise APIError("Enter a valid date and time with timezone.")


def within_customer_hours(start, end):
    """Only expose full, provider-published slots inside the daily IST service window."""
    local_start, local_end = start.astimezone(IST), end.astimezone(IST)
    return (
        local_start.date() == local_end.date()
        and local_start.time() >= clock_time(9, 0)
        and local_end.time() <= clock_time(18, 0)
    )


def interval(data, busy=False):
    start, end = instant(data.get("start_at")), instant(data.get("end_at"))
    now = datetime.now(timezone.utc)
    if start < now - (timedelta(days=1) if busy else timedelta()) or end > now + timedelta(days=365):
        raise APIError("Choose times within the next year.")
    if end <= now or end - start < timedelta(minutes=15) or end - start > timedelta(days=31 if busy else 0, hours=0 if busy else 8):
        raise APIError("Choose a valid interval: slots are 15 minutes to 8 hours; busy periods up to 31 days.")
    return start, end


def category(db, category_id):
    row = db.execute("SELECT id,name FROM categories WHERE id=?", (category_id,)).fetchone()
    if not row:
        raise APIError("Service not found.", 404)
    return row


def provider(db, provider_id, category_id=None):
    row = db.execute("""SELECT u.id,u.name,p.category_id FROM users u JOIN provider_profiles p ON p.user_id=u.id
                        WHERE u.id=? AND u.role='provider' AND u.status='approved'""", (provider_id,)).fetchone()
    if not row or (category_id is not None and row["category_id"] != category_id):
        raise APIError("Choose an approved provider for this service.")
    return row


def manage_provider(provider_id):
    if g.user["role"] == "provider" and provider_id != g.user["id"]:
        raise APIError("You can manage only your own schedule.", 403)


def service_problem(db, category_id):
    row = db.execute("SELECT * FROM service_availability WHERE category_id=?", (category_id,)).fetchone()
    return row["reason"] or "This service is paused." if row and not row["available"] else None


def provider_problem(db, provider_id, start, end, exclude=None):
    if not provider_id:
        return None
    account = db.execute("SELECT status FROM users WHERE id=? AND role='provider'", (provider_id,)).fetchone()
    if not account or account["status"] != "approved":
        return "This provider is no longer available."
    row = db.execute("SELECT available,reason FROM provider_availability WHERE provider_id=?", (provider_id,)).fetchone()
    if row and not row["available"]:
        return row["reason"] or "This provider is unavailable."
    row = db.execute("""SELECT reason FROM provider_busy_periods WHERE provider_id=?
                        AND start_at<? AND end_at>? LIMIT 1""", (provider_id, end, start)).fetchone()
    if row:
        return row["reason"]
    conflict = db.execute(f"""SELECT 1 FROM bookings WHERE provider_id=? AND status IN {ACTIVE}
              AND (?::integer IS NULL OR id<>?) AND scheduled_at::timestamptz<?
              AND COALESCE(schedule_end_at,scheduled_at::timestamptz+interval '1 hour')>? LIMIT 1""",
                          (provider_id, exclude, exclude, end, start)).fetchone()
    return "This provider already has a booking in this time window." if conflict else None


def slot_data(db, row, preferred=None, exclude_booking=None):
    remaining = max(0, row["capacity"] - row["reserved"])
    booking_busy = bool(row["booking_busy"])
    if exclude_booking is not None and row["provider_id"]:
        booking_busy = bool(db.execute("""SELECT 1 FROM bookings b WHERE b.provider_id=?
            AND b.id<>? AND b.status IN ('Pending Quote','Pending','Approved','Accepted')
            AND b.scheduled_at::timestamptz<? AND
            COALESCE(b.schedule_end_at,b.scheduled_at::timestamptz+interval '1 hour')>? LIMIT 1""",
            (row["provider_id"], exclude_booking, row["end_at"], row["start_at"])).fetchone())
    reason = (row["service_reason"] or "This service is paused.") if not row["service_available"] else None
    if not reason and not row["enabled"]:
        reason = row["reason"] or "This slot is closed."
    if not reason and row["start_at"] <= datetime.now(timezone.utc):
        reason = "This slot has already started."
    if not reason and not remaining:
        reason = "All places in this slot are reserved."
    if not reason and row["provider_id"] and row["provider_status"] != "approved":
        reason = "This provider is no longer available."
    if not reason and row["provider_id"]:
        reason = (row["provider_reason"] or "This provider is unavailable.") if not row["provider_available"] else (
            row["busy_reason"] or ("This provider already has a booking in this time window." if booking_busy else None))
    if not reason and preferred and not row["provider_id"]:
        reason = provider_problem(db, preferred, row["start_at"], row["end_at"], exclude_booking)
    return dict(id=row["id"], category_id=row["category_id"], provider_id=row["provider_id"],
                provider_name=row["provider_name"], start_at=iso(row["start_at"]), end_at=iso(row["end_at"]),
                capacity=row["capacity"], remaining=remaining, available=not bool(reason),
                reason=reason or "", enabled=row["enabled"])


def scope_slots(db, category_id, provider_id=None, start=None, end=None):
    query, args = SLOTS + " WHERE s.category_id=? AND s.start_at>now()", [category_id]
    if provider_id:
        query += " AND (s.provider_id IS NULL OR s.provider_id=?)"
        args.append(provider_id)
    if start:
        query += " AND s.start_at>=?"
        args.append(start)
    if end:
        query += " AND s.start_at<?"
        args.append(end)
    return db.execute(query + " ORDER BY s.start_at,s.id", args).fetchall()


def first_available(db, category_id, provider_id=None):
    # Compute the next genuine opening in one query, not N queries per future slot.
    # This is also shared across subscribers of the same service/provider in refresh_alerts.
    return db.execute(f"""SELECT x.* FROM ({SLOTS} WHERE s.category_id=? AND s.start_at>now()) x
            CROSS JOIN LATERAL (SELECT COALESCE(x.provider_id,?::integer) AS id) target
            WHERE x.enabled AND x.service_available AND x.provider_available AND x.reserved<x.capacity
            AND x.busy_reason IS NULL AND NOT x.booking_busy
             AND (x.start_at AT TIME ZONE 'Asia/Kolkata')::date=(x.end_at AT TIME ZONE 'Asia/Kolkata')::date
             AND (x.start_at AT TIME ZONE 'Asia/Kolkata')::time>=TIME '09:00'
             AND (x.end_at AT TIME ZONE 'Asia/Kolkata')::time<=TIME '18:00'
            AND (?::integer IS NULL OR x.provider_id IS NULL OR x.provider_id=?)
            AND (target.id IS NULL OR EXISTS(SELECT 1 FROM users u WHERE u.id=target.id AND u.status='approved'))
            AND NOT EXISTS(SELECT 1 FROM provider_availability pa WHERE pa.provider_id=target.id AND NOT pa.available)
            AND NOT EXISTS(SELECT 1 FROM provider_busy_periods bp WHERE bp.provider_id=target.id
                           AND bp.start_at<x.end_at AND bp.end_at>x.start_at)
            AND NOT EXISTS(SELECT 1 FROM bookings b WHERE b.provider_id=target.id AND b.status IN {ACTIVE}
                           AND b.scheduled_at::timestamptz<x.end_at
                           AND COALESCE(b.schedule_end_at,b.scheduled_at::timestamptz+interval '1 hour')>x.start_at)
            ORDER BY x.start_at,x.id LIMIT 1""", (category_id, provider_id, provider_id, provider_id)).fetchone()


def refresh_alerts(db, category_id=None, notify=True):
    """Called before (baseline) and after a real availability mutation under the write lock.

    Re-baselining also accounts for slots that expired naturally since the last mutation.
    """
    query = "SELECT a.*,c.name FROM availability_subscriptions a JOIN categories c ON c.id=a.category_id WHERE a.active"
    rows = db.execute(query + (" AND a.category_id=?" if category_id else ""),
                      (category_id,) if category_id else ()).fetchall()
    cache = {}
    for sub in rows:
        key = sub["category_id"], sub["provider_id"]
        if key not in cache:
            cache[key] = first_available(db, *key)
        available = bool(cache[key])
        if notify and available and not sub["last_available"]:
            local = cache[key]["start_at"].astimezone(IST).strftime("%d %b, %I:%M %p")
            db.execute("""INSERT INTO availability_notifications(id,customer_id,category_id,provider_id,message,created_at)
                          VALUES (?,?,?,?,?,?)""", (uuid.uuid4().hex, sub["customer_id"], *key,
                          f"{sub['name']}: a booking slot is available from {local} IST. Check current availability; no place is reserved.",
                          int(time.time())))
        if available != sub["last_available"]:
            db.execute("UPDATE availability_subscriptions SET last_available=? WHERE id=?", (available, sub["id"]))


def reserve(db, category_id, provider_id, scheduled, slot_id, exclude_booking=None,
            enforce_customer_hours=True):
    """Validate while holding the existing global booking lock; insertion follows in same transaction."""
    problem = service_problem(db, category_id)
    if problem:
        raise APIError(problem, 409)
    if slot_id is None:
        row = db.execute("SELECT slots_required FROM service_availability WHERE category_id=?", (category_id,)).fetchone()
        if row and row["slots_required"]:
            raise APIError("Select a published available time slot. Refresh the booking form.", 409)
        # Compatibility for old clients until the owner first publishes this service's schedule.
        end = scheduled + timedelta(hours=1)
        if enforce_customer_hours and not within_customer_hours(scheduled, end):
            raise APIError("Customer booking times are available from 9:00 AM to 6:00 PM IST.", 409)
        problem = provider_problem(db, provider_id, scheduled, end, exclude_booking)
        if problem:
            raise APIError(problem, 409)
        return provider_id, None, end
    row = db.execute(SLOTS + " WHERE s.id=?", (slot_id,)).fetchone()
    if not row or row["category_id"] != category_id:
        raise APIError("Choose a valid slot for this service.", 409)
    if row["provider_id"] and provider_id and provider_id != row["provider_id"]:
        raise APIError("This slot belongs to a different provider.", 409)
    if row["start_at"] != scheduled:
        raise APIError("The selected slot time does not match. Refresh availability.", 409)
    if enforce_customer_hours and not within_customer_hours(row["start_at"], row["end_at"]):
        raise APIError("Customer booking times are available from 9:00 AM to 6:00 PM IST.", 409)
    data = slot_data(db, row, provider_id, exclude_booking)
    if not data["available"]:
        raise APIError(data["reason"], 409)
    return row["provider_id"] or provider_id, row["id"], row["end_at"]


def customer_booking(db, booking_id, lock=False):
    if lock:
        account = db.execute("SELECT status,auth_version FROM users WHERE id=? AND role='customer' FOR UPDATE",
                             (g.user["id"],)).fetchone()
        if not account or account["status"] != "approved" or account["auth_version"] != g.user["auth_version"]:
            raise APIError("Your session expired. Please sign in again.", 401)
    row = db.execute("SELECT * FROM bookings WHERE id=? AND customer_id=?" +
                     (" FOR UPDATE" if lock else ""), (booking_id, g.user["id"])).fetchone()
    if not row:
        raise APIError("Booking not found.", 404)
    if row["status"] not in ("Pending Quote", "Pending", "Approved"):
        if row["status"] == "Accepted":
            raise APIError("Your provider has accepted or started this job. Contact them or Sajilo to coordinate a time change.", 409)
        raise APIError("This booking has ended or was cancelled. Create a new booking instead.", 409)
    if instant(row["scheduled_at"]) <= datetime.now(timezone.utc):
        raise APIError("Past appointments cannot be rescheduled.", 409)
    return row


@scheduling.get("/customer/bookings/<int:booking_id>/reschedule-slots")
@require_role("customer")
def reschedule_slots(booking_id):
    db = get_db()
    booking = customer_booking(db, booking_id)
    try:
        day = date.fromisoformat(request.args.get("date", ""))
        today = datetime.now(IST).date()
        if day < today or day > (datetime.now(IST) + timedelta(days=365)).date():
            raise ValueError()
    except ValueError:
        raise APIError("Choose a date within the next year in Asia/Kolkata.")
    start = datetime.combine(day, datetime.min.time(), IST)
    rows = [row for row in scope_slots(
        db, booking["category_id"], booking["provider_id"], start, start + timedelta(days=1)
    ) if within_customer_hours(row["start_at"], row["end_at"])]
    slots = [slot_data(db, r, booking["provider_id"], booking_id) for r in rows]
    return jsonify(timezone="Asia/Kolkata", date=day.isoformat(), slots=slots,
                   available=any(s["available"] and s["id"] != booking["slot_id"] for s in slots),
                   current_slot_id=booking["slot_id"])


@scheduling.post("/customer/bookings/<int:booking_id>/reschedule")
@require_role("customer")
def reschedule_booking(booking_id):
    data = body()
    if set(data) != {"slot_id"}:
        raise APIError("Select one available appointment slot.")
    slot_id = integer(data, "slot_id")
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        booking = customer_booking(db, booking_id, lock=True)
        slot = db.execute("SELECT * FROM working_slots WHERE id=?", (slot_id,)).fetchone()
        if not slot or slot["category_id"] != booking["category_id"]:
            raise APIError("Choose a valid slot for this service.", 409)
        if slot_id == booking["slot_id"] or slot["start_at"] == instant(booking["scheduled_at"]):
            raise APIError("Choose a different appointment time.", 409)
        refresh_alerts(db, booking["category_id"], False)
        provider_id, reserved_slot, end_at = reserve(
            db, booking["category_id"], booking["provider_id"], slot["start_at"], slot_id,
            exclude_booking=booking_id,
        )
        # A newly chosen time is a fresh request for owner review. In particular, moving an
        # already Approved appointment must not imply the provider has reconfirmed it.
        old_status = booking["status"]
        old_start = booking["scheduled_at"]
        old_slot = booking["slot_id"]
        new_status = "Pending Quote" if old_status == "Pending Quote" else "Pending"
        stop_tracking(db, booking_id, "Location sharing ended because the appointment was rescheduled.")
        db.execute("""UPDATE bookings SET scheduled_at=?,slot_id=?,schedule_end_at=?,provider_id=?,status=?
                      WHERE id=?""",
                   (iso(slot["start_at"]), reserved_slot, end_at, provider_id, new_status, booking_id))
        db.execute("""INSERT INTO booking_schedule_changes
            (booking_id,changed_by,previous_scheduled_at,new_scheduled_at,previous_slot_id,new_slot_id,
             previous_status,new_status)
            VALUES (?,?,?,?,?,?,?,?)""",
                   (booking_id, g.user["id"], old_start, iso(slot["start_at"]), old_slot,
                    reserved_slot, old_status, new_status))
        refresh_alerts(db, booking["category_id"])
    from .marketplace import notify_customer
    try:
        notify_customer(booking_id, "your appointment time changed and is waiting for Sajilo review.")
    except Exception:
        from flask import current_app
        current_app.logger.exception("Could not send appointment reschedule update")
    result = booking_record(booking_id, keep_code=True)
    result["message"] = "Appointment rescheduled. Sajilo must review the updated time."
    return jsonify(result)


@scheduling.get("/bookings/<int:booking_id>/schedule-history")
@require_role("customer", "provider", "admin")
def schedule_history(booking_id):
    db = get_db()
    booking = db.execute("SELECT customer_id,provider_id FROM bookings WHERE id=?", (booking_id,)).fetchone()
    if not booking or not (
        g.user["role"] == "admin" or
        (g.user["role"] == "customer" and booking["customer_id"] == g.user["id"]) or
        (g.user["role"] == "provider" and booking["provider_id"] == g.user["id"])
    ):
        raise APIError("Booking not found.", 404)
    rows = db.execute("""SELECT previous_scheduled_at,new_scheduled_at,previous_slot_id,new_slot_id,
        previous_status,new_status,created_at
        FROM booking_schedule_changes WHERE booking_id=? ORDER BY id""", (booking_id,)).fetchall()
    return jsonify([dict(row) for row in rows])


def validate_assignment(db, booking, provider_id, status):
    if status in ("Cancelled", "Completed"):
        return
    start = instant(booking["scheduled_at"])
    end = booking["schedule_end_at"] or start + timedelta(hours=1)
    if booking["status"] == "Cancelled":
        if start <= datetime.now(timezone.utc):
            raise APIError("Past reservations cannot be reopened. Make a new booking.", 409)
        # Reopening must reserve capacity again, not revive a now-full reservation.
        reserve(db, booking["category_id"], provider_id, start, booking["slot_id"],
                enforce_customer_hours=False)
    if provider_id:
        problem = provider_problem(db, provider_id, start, end, booking["id"])
        if problem:
            raise APIError(problem, 409)
        slot = db.execute("SELECT provider_id FROM working_slots WHERE id=?", (booking["slot_id"],)).fetchone()
        if slot and slot["provider_id"] and slot["provider_id"] != provider_id:
            raise APIError("A provider-owned slot cannot be reassigned. Cancel and book a suitable slot.", 409)


@scheduling.get("/scheduling/slots")
@require_role("customer", "provider", "admin")
def list_slots():
    cid = integer(request.args, "category_id")
    pid = integer(request.args, "provider_id") if request.args.get("provider_id") else None
    db = get_db()
    category(db, cid)
    if pid:
        provider(db, pid, cid)
    try:
        day = date.fromisoformat(request.args.get("date", ""))
        if day < datetime.now(IST).date() or day > (datetime.now(IST) + timedelta(days=365)).date():
            raise ValueError()
    except ValueError:
        raise APIError("Choose a date within the next year in Asia/Kolkata.")
    start = datetime.combine(day, datetime.min.time(), IST)
    rows = [row for row in scope_slots(db, cid, pid, start, start + timedelta(days=1))
            if within_customer_hours(row["start_at"], row["end_at"])]
    slots = [slot_data(db, r, pid) for r in rows]
    first = first_available(db, cid, pid) if not any(s["available"] for s in slots) else None
    return jsonify(timezone="Asia/Kolkata", date=day.isoformat(), slots=slots,
                   available=any(s["available"] for s in slots),
                   reason=service_problem(db, cid) or ("" if any(s["available"] for s in slots) else
                          "No available published slots on this date. Try another date or contact Sajilo."),
                   next_available_date=first["start_at"].astimezone(IST).date().isoformat() if first else None)


@scheduling.get("/scheduling/manage")
@require_role("admin", "provider")
def manage():
    db = get_db()
    own = g.user["id"] if g.user["role"] == "provider" else None
    ps = db.execute("""SELECT u.id,u.name,p.category_id FROM users u JOIN provider_profiles p ON p.user_id=u.id
                       WHERE u.status='approved'""" + (" AND u.id=?" if own else ""), (own,) if own else ()).fetchall()
    cats = db.execute("SELECT id,name FROM categories" + (" WHERE id=?" if own else ""),
                      (ps[0]["category_id"],) if own and ps else ()).fetchall() if not own or ps else []
    slots = db.execute(SLOTS + " WHERE s.end_at>now()" + (" AND s.provider_id=?" if own else "") +
                       " ORDER BY s.start_at", (own,) if own else ()).fetchall()
    busy = db.execute("SELECT * FROM provider_busy_periods WHERE end_at>now()" +
                      (" AND provider_id=?" if own else ""), (own,) if own else ()).fetchall()
    return jsonify(role=g.user["role"], own_provider_id=own, providers=ps, categories=cats,
                   slots=[slot_data(db, r) for r in slots],
                   busy_periods=[dict(r, start_at=iso(r["start_at"]), end_at=iso(r["end_at"])) for r in busy],
                   service_availability=db.execute("SELECT * FROM service_availability" +
                       (" WHERE category_id=?" if own else ""), (ps[0]["category_id"],) if own and ps else ()).fetchall() if not own or ps else [],
                   provider_availability=db.execute("SELECT * FROM provider_availability" +
                       (" WHERE provider_id=?" if own else ""), (own,) if own else ()).fetchall())


@scheduling.post("/scheduling/slots")
@require_role("admin", "provider")
def add_slot():
    data = body()
    cid = integer(data, "category_id")
    pid = integer(data, "provider_id") if data.get("provider_id") is not None else None
    manage_provider(pid)
    start, end = interval(data)
    capacity = integer(data, "capacity", 1, 20)
    if pid and capacity != 1:
        raise APIError("A provider slot has capacity one.")
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        category(db, cid)
        if pid:
            provider(db, pid, cid)
        refresh_alerts(db, cid, False)
        if db.execute("""SELECT 1 FROM working_slots WHERE category_id=? AND provider_id IS NOT DISTINCT FROM ?
                         AND start_at<? AND end_at>? AND (enabled OR EXISTS(
                             SELECT 1 FROM bookings b WHERE b.slot_id=working_slots.id AND b.status<>'Cancelled'))
                         LIMIT 1""", (cid, pid, end, start)).fetchone():
            raise APIError("Working slots for the same service/provider cannot overlap.", 409)
        if pid and provider_problem(db, pid, start, end):
            raise APIError("This provider has a busy period or booking in this interval.", 409)
        db.execute("""INSERT INTO working_slots(category_id,provider_id,start_at,end_at,capacity) VALUES (?,?,?,?,?)""",
                   (cid, pid, start, end, capacity))
        db.execute("""INSERT INTO service_availability(category_id,slots_required) VALUES (?,TRUE)
                      ON CONFLICT(category_id) DO UPDATE SET slots_required=TRUE""", (cid,))
        refresh_alerts(db, cid)
    return jsonify(message="Working slot published."), 201


@scheduling.patch("/scheduling/slots/<int:slot_id>")
@require_role("admin", "provider")
def change_slot(slot_id):
    data, db = body(), get_db()
    if set(data) - {"enabled", "reason", "capacity"}:
        raise APIError("Published slot times and ownership are fixed. Close it and publish another slot.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(SLOTS + " WHERE s.id=?", (slot_id,)).fetchone()
        if not row:
            raise APIError("Slot not found.", 404)
        manage_provider(row["provider_id"])
        enabled = data.get("enabled", row["enabled"])
        if type(enabled) is not bool:
            raise APIError("Choose whether the slot is open.")
        capacity = integer(data, "capacity", 1, 20) if "capacity" in data else row["capacity"]
        if capacity < row["reserved"] or (row["provider_id"] and capacity != 1):
            raise APIError("Capacity cannot be below existing reservations; provider capacity is one.", 409)
        reason = text(data, "reason", 0 if enabled else 3, 240, row["reason"])
        if enabled and not row["enabled"] and db.execute("""SELECT 1 FROM working_slots WHERE id<>?
                  AND (enabled OR EXISTS(SELECT 1 FROM bookings b WHERE b.slot_id=working_slots.id AND b.status<>'Cancelled'))
                  AND category_id=? AND provider_id IS NOT DISTINCT FROM ? AND start_at<? AND end_at>? LIMIT 1""",
                  (slot_id, row["category_id"], row["provider_id"], row["end_at"], row["start_at"])).fetchone():
            raise APIError("Reopening would overlap another working slot.", 409)
        refresh_alerts(db, row["category_id"], False)
        db.execute("UPDATE working_slots SET enabled=?,capacity=?,reason=? WHERE id=?", (enabled, capacity, reason, slot_id))
        refresh_alerts(db, row["category_id"])
    return jsonify(message="Slot updated. Existing reservations were not changed.")


@scheduling.post("/scheduling/busy")
@require_role("admin", "provider")
def add_busy():
    data, db = body(), get_db()
    pid = integer(data, "provider_id")
    manage_provider(pid)
    start, end = interval(data, True)
    reason = text(data, "reason", 3, 240)
    with db:
        db.execute("BEGIN IMMEDIATE")
        p = provider(db, pid)
        # Only already-assigned bookings block busy edits; a pause never cancels work silently.
        if db.execute(f"""SELECT 1 FROM bookings WHERE provider_id=? AND status IN {ACTIVE}
              AND scheduled_at::timestamptz<? AND COALESCE(schedule_end_at,scheduled_at::timestamptz+interval '1 hour')>?""",
                      (pid, end, start)).fetchone():
            raise APIError("Reassign or cancel existing bookings before adding this busy period.", 409)
        refresh_alerts(db, p["category_id"], False)
        db.execute("INSERT INTO provider_busy_periods(provider_id,start_at,end_at,reason) VALUES (?,?,?,?)",
                   (pid, start, end, reason))
        refresh_alerts(db, p["category_id"])
    return jsonify(message="Busy period saved."), 201


@scheduling.delete("/scheduling/busy/<int:busy_id>")
@require_role("admin", "provider")
def remove_busy(busy_id):
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM provider_busy_periods WHERE id=?", (busy_id,)).fetchone()
        if not row:
            raise APIError("Busy period not found.", 404)
        manage_provider(row["provider_id"])
        refresh_alerts(db, notify=False)
        db.execute("DELETE FROM provider_busy_periods WHERE id=?", (busy_id,))
        refresh_alerts(db)
    return jsonify(message="Busy period removed.")


@scheduling.put("/scheduling/<kind>-availability/<int:subject_id>")
@require_role("admin", "provider")
def set_availability(kind, subject_id):
    if kind not in ("service", "provider"):
        raise APIError("Availability type not found.", 404)
    if kind == "service" and g.user["role"] != "admin":
        raise APIError("Only the owner can pause a whole service.", 403)
    if kind == "provider":
        manage_provider(subject_id)
    data, db = body(), get_db()
    available = data.get("available")
    if type(available) is not bool:
        raise APIError("Choose whether bookings are available.")
    reason = text(data, "reason", 0 if available else 3, 240, "")
    with db:
        db.execute("BEGIN IMMEDIATE")
        cid = subject_id if kind == "service" else provider(db, subject_id)["category_id"]
        category(db, cid)
        refresh_alerts(db, cid, False)
        table, key = ("service_availability", "category_id") if kind == "service" else ("provider_availability", "provider_id")
        db.execute(f"""INSERT INTO {table}({key},available,reason) VALUES (?,?,?)
                       ON CONFLICT({key}) DO UPDATE SET available=excluded.available,reason=excluded.reason""",
                   (subject_id, available, reason))
        refresh_alerts(db, cid)
    return jsonify(message="Availability updated. Existing bookings are unchanged.")


@scheduling.post("/availability-alerts")
@require_role("customer")
def subscribe():
    data, db = body(), get_db()
    cid = integer(data, "category_id")
    pid = integer(data, "provider_id") if data.get("provider_id") is not None else None
    if data.get("consent") is not True:
        raise APIError("Please opt in to in-app availability alerts.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        # Serialize against anonymization so a racing request cannot recreate private data.
        user = db.execute("SELECT status FROM users WHERE id=? FOR UPDATE", (g.user["id"],)).fetchone()
        if not user or user["status"] != "approved":
            raise APIError("Please sign in again.", 401)
        category(db, cid)
        if pid:
            provider(db, pid, cid)
        if first_available(db, cid, pid):
            raise APIError("Times are available now. Select a date and slot instead.", 409)
        db.execute("""INSERT INTO availability_subscriptions(id,customer_id,category_id,provider_id,scope_key)
                      VALUES (?,?,?,?,?) ON CONFLICT(customer_id,category_id,scope_key)
                      DO UPDATE SET active=TRUE,last_available=FALSE""",
                   (uuid.uuid4().hex, g.user["id"], cid, pid, str(pid) if pid else "any"))
    return jsonify(message="In-app alert enabled. No WhatsApp message will be sent."), 201


@scheduling.get("/availability-alerts")
@require_role("customer")
def alerts():
    db = get_db()
    rows = db.execute("""SELECT a.id,a.category_id,c.name AS category_name,a.provider_id,u.name AS provider_name,a.active
                         FROM availability_subscriptions a JOIN categories c ON c.id=a.category_id
                         LEFT JOIN users u ON u.id=a.provider_id WHERE a.customer_id=? AND a.active""", (g.user["id"],)).fetchall()
    notifications = db.execute("""SELECT id,category_id,provider_id,message,created_at,read
                                  FROM availability_notifications WHERE customer_id=?
                                  ORDER BY created_at DESC,id DESC LIMIT 50""", (g.user["id"],)).fetchall()
    return jsonify(subscriptions=rows, notifications=[dict(r, created_at=iso(datetime.fromtimestamp(r["created_at"], timezone.utc))) for r in notifications])


@scheduling.delete("/availability-alerts/<subscription_id>")
@require_role("customer")
def unsubscribe(subscription_id):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        cursor = db.execute("UPDATE availability_subscriptions SET active=FALSE WHERE id=? AND customer_id=?",
                            (subscription_id, g.user["id"]))
        if not cursor.rowcount:
            raise APIError("Subscription not found.", 404)
    return jsonify(message="Availability alert stopped.")


@scheduling.patch("/availability-notifications/<notification_id>")
@require_role("customer")
def read_notification(notification_id):
    with get_db() as db:
        cursor = db.execute("UPDATE availability_notifications SET read=TRUE WHERE id=? AND customer_id=?",
                            (notification_id, g.user["id"]))
        if not cursor.rowcount:
            raise APIError("Notification not found.", 404)
    return jsonify(message="Marked as read.")
