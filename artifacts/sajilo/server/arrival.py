"""Foreground-only provider arrival sharing: explicit dispatch intent, not a booking status.

Approved -> Accepted stays the job workflow. Only 'On my way · Share location'
starts dispatch sharing; it never starts merely because a provider accepted a job.
"""
import time
import logging
import os
import threading
from datetime import datetime, timezone
from flask import Blueprint, g, jsonify
from .database import get_db
from .security import APIError, body, number, require_role

arrival = Blueprint("arrival", __name__, url_prefix="/sajilo-api")
_worker_pid = None


def purge_locations(db):
    now = int(time.time())
    db.execute("""UPDATE booking_tracking SET latitude=NULL,longitude=NULL,accuracy=NULL
                  WHERE (latitude IS NOT NULL OR longitude IS NOT NULL OR accuracy IS NOT NULL)
                  AND (updated_at<=? OR NOT sharing OR share_until<=?)""", (now - 300, now))
    db.execute("""UPDATE booking_tracking SET sharing=FALSE,state='stopped',reason='Sharing session expired.'
                  WHERE sharing AND share_until<=?""", (now,))


def start_retention_worker():
    """A minute sweep while the process is awake; also runs immediately on process startup.

    Expired points are inaccessible independently of this physical purge. No history
    is stored. Isolated test schemas must never leak into a background worker.
    """
    global _worker_pid
    if os.environ.get("SAJILO_DB_SCHEMA") or _worker_pid == os.getpid():
        return
    _worker_pid = os.getpid()

    def sweep():
        from .database import connect
        while True:
            try:
                with connect() as db:
                    if db.execute("SELECT pg_try_advisory_xact_lock(727403)").fetchone()[0]:
                        purge_locations(db)
                        from .provider_storage import cleanup as cleanup_provider_documents
                        cleanup_provider_documents(db, limit=1)
            except Exception:
                logging.getLogger(__name__).warning("Provider location retention sweep failed; it will retry.")
            time.sleep(60)
    threading.Thread(target=sweep, daemon=True, name="sajilo-location-retention").start()


def timestamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z") if epoch else None


def stop_tracking(db, booking_id, reason="Location sharing stopped.", state="stopped"):
    db.execute("""UPDATE booking_tracking SET sharing=FALSE,state=?,latitude=NULL,longitude=NULL,accuracy=NULL,
                  share_until=NULL,reason=? WHERE booking_id=?""", (state, reason, booking_id))


def job(db, booking_id, writing=False):
    row = db.execute("""SELECT b.id,b.provider_id,b.customer_id,b.status,u.status AS provider_status
                        FROM bookings b LEFT JOIN users u ON u.id=b.provider_id WHERE b.id=?""" +
                     (" FOR UPDATE OF b" if writing else ""), (booking_id,)).fetchone()
    if not row or not (g.user["role"] == "admin" or
                       (g.user["role"] == "customer" and row["customer_id"] == g.user["id"]) or
                       (g.user["role"] == "provider" and row["provider_id"] == g.user["id"])):
        raise APIError("Booking not found.", 404)
    return row


def eligible(row):
    return row["status"] == "Accepted" and row["provider_id"] is not None and row["provider_status"] == "approved"


def data(db, row):
    track = db.execute("SELECT * FROM booking_tracking WHERE booking_id=?", (row["id"],)).fetchone()
    now = int(time.time())
    result = dict(eligible=eligible(row), state="not_started", sharing=False, latitude=None, longitude=None,
                  accuracy=None, updated_at=None, expires_at=None,
                  reason="The provider has not started sharing. Accepting a job does not share location.")
    if not track:
        return result
    result.update(state=track["state"], updated_at=timestamp(track["updated_at"]), reason=track["reason"])
    if not eligible(row) or track["provider_id"] != row["provider_id"]:
        stop_tracking(db, row["id"], "Sharing ended because the job ended or its provider changed.",
                      "completed" if row["status"] == "Completed" else "stopped")
        result.update(state="completed" if row["status"] == "Completed" else "stopped",
                      reason="Location is not shared for this job.")
        return result
    if track["sharing"] and (track["share_until"] or 0) <= now:
        stop_tracking(db, row["id"], "The two-hour sharing session expired. The provider must start it again.")
        result.update(state="stopped", reason="Sharing session expired.")
        return result
    if not track["sharing"]:
        return result
    result.update(sharing=True, state="waiting", reason="Waiting for a foreground browser location update.",
                  expires_at=timestamp(track["share_until"]))
    age = now - (track["updated_at"] or track["share_until"] - 7200)
    if track["updated_at"] or age >= 60:
        state = "offline" if age >= 180 else "stale" if age >= 60 else "live"
        result.update(state=state, reason={"live": "Latest provider location; no arrival-time guarantee.",
                      "stale": "Location is stale. The browser may be hidden or location is unavailable.",
                      "offline": "No recent updates. The provider may be offline or the browser is closed."}[state])
        if age < 300 and track["updated_at"]:
            result.update(latitude=track["latitude"], longitude=track["longitude"], accuracy=track["accuracy"],
                          expires_at=timestamp(min(track["share_until"], track["updated_at"] + 300)))
        else:
            # Conditional deletion cannot wipe a point concurrently refreshed by its provider.
            db.execute("""UPDATE booking_tracking SET latitude=NULL,longitude=NULL,accuracy=NULL
                          WHERE booking_id=? AND updated_at<=?""", (row["id"], now - 300))
    return result


@arrival.get("/bookings/<int:booking_id>/tracking")
@require_role("customer", "provider", "admin")
def get_tracking(booking_id):
    db = get_db()
    with db:
        row = job(db, booking_id, True)
        result = data(db, row)
    return jsonify(result)


@arrival.post("/bookings/<int:booking_id>/tracking/start")
@require_role("provider")
def start_tracking(booking_id):
    # Calling this endpoint is the provider's explicit dispatch/share action.
    if body().get("consent") is not True:
        raise APIError("Explicitly agree to foreground location sharing first.")
    db = get_db()
    with db:
        row = job(db, booking_id, True)
        if not eligible(row):
            raise APIError("Share location only for your assigned, accepted job.", 409)
        now = int(time.time())
        db.execute("""INSERT INTO booking_tracking(booking_id,provider_id,sharing,state,share_until)
                      VALUES (?,?,TRUE,'waiting',?) ON CONFLICT(booking_id)
                      DO UPDATE SET provider_id=excluded.provider_id,sharing=TRUE,state='waiting',
                      latitude=NULL,longitude=NULL,accuracy=NULL,updated_at=NULL,
                      share_until=excluded.share_until,reason=''""", (booking_id, g.user["id"], now + 7200))
        result = data(db, row)
    return jsonify(result)


@arrival.patch("/bookings/<int:booking_id>/tracking")
@require_role("provider")
def update_tracking(booking_id):
    values = body()
    latitude = number(values, "latitude", -90, 90)
    longitude = number(values, "longitude", -180, 180)
    accuracy = number(values, "accuracy", 0, 5000)
    db = get_db()
    with db:
        row = job(db, booking_id, True)
        track = db.execute("SELECT * FROM booking_tracking WHERE booking_id=?", (booking_id,)).fetchone()
        now = int(time.time())
        if not eligible(row) or not track or not track["sharing"] or track["provider_id"] != g.user["id"] or (track["share_until"] or 0) <= now:
            raise APIError("Sharing is not active. Start it explicitly for this accepted job.", 409)
        if track["last_sent_at"] and now - track["last_sent_at"] < 10:
            raise APIError("Please wait at least 10 seconds between location updates.", 429)
        db.execute("""UPDATE booking_tracking SET latitude=?,longitude=?,accuracy=?,updated_at=?,last_sent_at=?,state='live',reason=''
                      WHERE booking_id=?""", (latitude, longitude, accuracy, now, now, booking_id))
        result = data(db, row)
    return jsonify(result)


@arrival.post("/bookings/<int:booking_id>/tracking/state")
@arrival.delete("/bookings/<int:booking_id>/tracking")
@require_role("provider")
def pause_tracking(booking_id):
    from flask import request
    state = "stopped" if request.method == "DELETE" else body().get("state")
    if state not in ("stopped", "paused", "denied"):
        raise APIError("Choose paused or denied.")
    reason = {"stopped": "The provider stopped sharing.", "paused": "Sharing paused; keep the browser open and foreground to share.",
              "denied": "The provider's browser denied location permission."}[state]
    db = get_db()
    with db:
        job(db, booking_id, True)
        stop_tracking(db, booking_id, reason, state)
    return jsonify(message=reason, sharing=False, state=state)
