"""Slot races, explicit dispatch consent and private latest-point lifecycle.

Every test uses a fresh PostgreSQL schema; no real notifications or coordinates.
"""
import sys
import time
import uuid
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_owner_provider as fixtures
from server import database
from server import arrival
from server.scheduling import iso


class SchedulingTests(unittest.TestCase):
    setUp = fixtures.OwnerProviderTests.setUp
    drop_schema = staticmethod(fixtures.OwnerProviderTests.drop_schema)
    post = fixtures.OwnerProviderTests.post
    add_booking = fixtures.OwnerProviderTests.add_booking
    IST = ZoneInfo("Asia/Kolkata")

    def account(self):
        name = uuid.uuid4().hex[:10]
        with database.connect() as db:
            uid = db.execute("""INSERT INTO users(name,email,mobile,password_hash,role,status)
                                VALUES (?,?,'9876543211','x','customer','approved')""",
                             (name, name + "@example.test")).lastrowid
        return uid, self.session(uid)

    def session(self, uid):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session.update(uid=uid, version=1, csrf="test-csrf")
        return client

    def slot(self, pid=None, capacity=1, offset=2, hour=10):
        start = (datetime.now(self.IST) + timedelta(days=offset)).replace(
            hour=hour, minute=0, second=0, microsecond=0
        )
        payload = dict(category_id=1, provider_id=pid, capacity=capacity,
                       start_at=iso(start), end_at=iso(start + timedelta(hours=1)))
        response = self.client.post("/sajilo-api/scheduling/slots", json=payload, headers=self.headers)
        self.assertEqual(response.status_code, 201, response.json)
        with database.connect() as db:
            sid = db.execute("SELECT MAX(id) FROM working_slots").fetchone()[0]
        return sid, payload

    def book(self, client, sid, slot, **changes):
        payload = dict(category_id=1, phone="9876543211", address="Isolated test address", city="Kalimpong",
                       latitude=27.06, longitude=88.47, scheduled_at=slot["start_at"], slot_id=sid)
        return client.post("/sajilo-api/bookings", json={**payload, **changes}, headers=self.headers)

    def test_ist_dates_horizon_permissions_and_no_invented_capacity(self):
        uid, customer = self.account()
        sid, slot = self.slot()
        # Customer availability is keyed to the Asia/Kolkata calendar date.
        with database.connect() as db:
            start = (datetime.now(self.IST) + timedelta(days=3)).replace(hour=9, minute=30, second=0, microsecond=0)
            db.execute("UPDATE working_slots SET start_at=?,end_at=? WHERE id=?", (start, start + timedelta(hours=1), sid))
        day = start.date().isoformat()
        response = customer.get(f"/sajilo-api/scheduling/slots?category_id=1&date={day}")
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["timezone"], "Asia/Kolkata")
        self.assertEqual(response.json["slots"][0]["id"], sid)
        self.assertEqual(response.json["slots"][0]["remaining"], 1)
        old_day = (start - timedelta(days=30)).date().isoformat()
        self.assertEqual(customer.get(f"/sajilo-api/scheduling/slots?category_id=1&date={old_day}").status_code, 400)
        self.assertEqual(customer.post("/sajilo-api/scheduling/slots", json=slot, headers=self.headers).status_code, 403)
        self.assertEqual(self.app.test_client().get("/sajilo-api/scheduling/manage").status_code, 401)
        self.assertEqual(self.client.post("/sajilo-api/scheduling/slots", json={**slot, "start_at": "2028-01-01T10:00:00"}, headers=self.headers).status_code, 400)

    def test_customer_booking_window_is_daily_9_to_6_ist(self):
        _, customer = self.account()
        for hour, offset, visible, bookable in (
            (8, 2, False, False),
            (9, 3, True, True),
            (17, 4, True, True),
            (18, 5, False, False),
        ):
            sid, slot = self.slot(hour=hour, offset=offset)
            day = datetime.fromisoformat(slot["start_at"].replace("Z", "+00:00")).astimezone(self.IST).date().isoformat()
            listed = customer.get(f"/sajilo-api/scheduling/slots?category_id=1&date={day}")
            self.assertEqual(listed.status_code, 200, listed.json)
            self.assertEqual(any(item["id"] == sid for item in listed.json["slots"]), visible)
            result = self.book(customer, sid, slot)
            self.assertEqual(result.status_code == 201, bookable, result.json)
            if not bookable:
                self.assertIn("9:00 AM to 6:00 PM IST", result.json["error"])

    def test_customer_rescheduling_only_lists_and_accepts_slots_inside_window(self):
        _, customer = self.account()
        current_id, current = self.slot(hour=10, offset=2)
        booking = self.book(customer, current_id, current).json
        early_id, _ = self.slot(hour=8, offset=2)
        open_id, _ = self.slot(hour=9, offset=2)
        day = datetime.fromisoformat(current["start_at"].replace("Z", "+00:00")).astimezone(self.IST).date().isoformat()
        listed = customer.get(
            f"/sajilo-api/customer/bookings/{booking['id']}/reschedule-slots?date={day}"
        )
        self.assertEqual(listed.status_code, 200, listed.json)
        ids = {item["id"] for item in listed.json["slots"]}
        self.assertIn(current_id, ids)
        self.assertIn(open_id, ids)
        self.assertNotIn(early_id, ids)
        moved = customer.post(
            f"/sajilo-api/customer/bookings/{booking['id']}/reschedule",
            json={"slot_id": early_id}, headers=self.headers,
        )
        self.assertEqual(moved.status_code, 409, moved.json)
        self.assertIn("9:00 AM to 6:00 PM IST", moved.json["error"])

    def test_simultaneous_reservations_cannot_oversell_and_cancel_releases(self):
        sid, slot = self.slot()
        _, a = self.account()
        _, b = self.account()
        barrier = Barrier(2)
        def submit(client):
            barrier.wait()
            return self.book(client, sid, slot)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(submit, [a, b]))
        self.assertEqual(sorted(r.status_code for r in responses), [201, 409], [r.json for r in responses])
        win = next(i for i, r in enumerate(responses) if r.status_code == 201)
        client = [a, b][win]
        bid = responses[win].json["id"]
        result = client.post(f"/sajilo-api/bookings/{bid}/cancel", json={}, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertEqual(self.book([a, b][1 - win], sid, slot).status_code, 201)
        self.assertEqual(self.client.patch(f"/sajilo-api/owner/bookings/{bid}", json={"status": "Pending"}, headers=self.headers).status_code, 409)

    def test_provider_work_busy_and_service_pause(self):
        p = self.post().json
        worker = self.session(p["id"])
        sid, slot = self.slot(p["id"])
        other = self.post(mobile="9876543219", email="other@example.test").json
        self.assertEqual(self.session(other["id"]).patch(f"/sajilo-api/scheduling/slots/{sid}", json={"enabled": False, "reason": "Busy today"}, headers=self.headers).status_code, 403)
        busy = worker.post("/sajilo-api/scheduling/busy", json=dict(provider_id=p["id"], start_at=slot["start_at"], end_at=slot["end_at"], reason="Not taking jobs"), headers=self.headers)
        self.assertEqual(busy.status_code, 201, busy.json)
        uid, customer = self.account()
        self.assertEqual(self.book(customer, sid, slot).status_code, 409)
        busy_id = worker.get("/sajilo-api/scheduling/manage").json["busy_periods"][0]["id"]
        self.assertEqual(worker.delete(f"/sajilo-api/scheduling/busy/{busy_id}", headers=self.headers).status_code, 200)
        created = self.book(customer, sid, slot)
        self.assertEqual(created.status_code, 201, created.json)
        self.assertEqual(created.json["provider_id"], p["id"])
        self.assertEqual(worker.post("/sajilo-api/scheduling/busy", json=dict(provider_id=p["id"], start_at=slot["start_at"], end_at=slot["end_at"], reason="Not taking jobs"), headers=self.headers).status_code, 409)
        self.assertEqual(worker.put("/sajilo-api/scheduling/service-availability/1", json={"available": False, "reason": "Closed today"}, headers=self.headers).status_code, 403)
        self.assertEqual(self.client.put("/sajilo-api/scheduling/service-availability/1", json={"available": False, "reason": "Closed today"}, headers=self.headers).status_code, 200)
        self.assertEqual(self.book(customer, None, slot).status_code, 409)

    def test_assignment_cannot_double_book_a_provider(self):
        p = self.post().json
        sid, slot = self.slot(capacity=2)
        _, a = self.account()
        _, b = self.account()
        first, second = self.book(a, sid, slot).json, self.book(b, sid, slot).json
        def create_link(_method, path, payload):
            self.assertEqual(path, "payment_links")
            return {
                "id": "plink_" + payload["reference_id"],
                "short_url": "https://rzp.io/i/" + payload["reference_id"],
                "amount": payload["amount"], "currency": "INR", "status": "created",
                "reference_id": payload["reference_id"],
            }
        with patch("server.payments._gateway_request", side_effect=create_link):
            for booking, expected in [(first, 201), (second, 409)]:
                result = self.client.post(f"/sajilo-api/owner/bookings/{booking['id']}/quote",
                                          json={"price": 500, "provider_id": p["id"]}, headers=self.headers)
                self.assertEqual(result.status_code, expected, result.json)
        self.assertEqual(self.client.patch(f"/sajilo-api/scheduling/slots/{sid}",
                         json={"capacity": 1}, headers=self.headers).status_code, 409)
        self.assertEqual(self.book(a, None, slot).status_code, 409)

    def test_real_availability_edges_deduplicate_and_unsubscribe_is_private(self):
        uid, a = self.account()
        _, other = self.account()
        self.assertEqual(a.post("/sajilo-api/availability-alerts", json={"category_id": 1}, headers=self.headers).status_code, 400)
        sub = a.post("/sajilo-api/availability-alerts", json={"category_id": 1, "consent": True}, headers=self.headers)
        self.assertEqual(sub.status_code, 201, sub.json)
        sid, slot = self.slot()
        alerts = a.get("/sajilo-api/availability-alerts").json
        self.assertEqual(len(alerts["notifications"]), 1)
        self.assertFalse(other.get("/sajilo-api/availability-alerts").json["notifications"])
        notification, subscription = alerts["notifications"][0], alerts["subscriptions"][0]
        self.assertEqual(other.delete(f"/sajilo-api/availability-alerts/{subscription['id']}", headers=self.headers).status_code, 404)
        self.assertEqual(other.patch(f"/sajilo-api/availability-notifications/{notification['id']}", json={"read": True}, headers=self.headers).status_code, 404)
        self.client.patch(f"/sajilo-api/scheduling/slots/{sid}", json={"enabled": True}, headers=self.headers)
        self.assertEqual(len(a.get("/sajilo-api/availability-alerts").json["notifications"]), 1)
        self.assertEqual(a.patch(f"/sajilo-api/availability-notifications/{notification['id']}", json={"read": True}, headers=self.headers).status_code, 200)
        self.assertEqual(a.delete(f"/sajilo-api/availability-alerts/{subscription['id']}", headers=self.headers).status_code, 200)
        self.client.patch(f"/sajilo-api/scheduling/slots/{sid}", json={"enabled": False, "reason": "Not accepting new jobs"}, headers=self.headers)
        self.client.patch(f"/sajilo-api/scheduling/slots/{sid}", json={"enabled": True}, headers=self.headers)
        self.assertEqual(len(a.get("/sajilo-api/availability-alerts").json["notifications"]), 1)

    def test_capacity_release_notifies_and_expired_baseline_allows_next_date_alert(self):
        uid, a = self.account()
        _, b = self.account()
        sid, slot = self.slot()
        booking = self.book(a, sid, slot).json
        self.assertEqual(b.post("/sajilo-api/availability-alerts", json={"category_id": 1, "consent": True}, headers=self.headers).status_code, 201)
        a.post(f"/sajilo-api/bookings/{booking['id']}/cancel", json={}, headers=self.headers)
        self.assertEqual(len(b.get("/sajilo-api/availability-alerts").json["notifications"]), 1)
        with database.connect() as db:
            db.execute("UPDATE working_slots SET start_at=now()-interval '2 hour',end_at=now()-interval '1 hour' WHERE id=?", (sid,))
        self.slot(offset=4)
        self.assertEqual(len(b.get("/sajilo-api/availability-alerts").json["notifications"]), 2)

    def tracking_fixture(self, status="Accepted"):
        p = self.post().json
        uid, customer = self.account()
        _, other = self.account()
        booking = self.add_booking(p["id"], uid, status)
        return booking, customer, self.session(p["id"]), other, p["id"]

    def test_tracking_requires_explicit_consent_and_is_job_scoped(self):
        bid, customer, worker, other, _ = self.tracking_fixture("Approved")
        path = f"/sajilo-api/bookings/{bid}/tracking"
        self.assertEqual(worker.post(path + "/start", json={"consent": True}, headers=self.headers).status_code, 409)
        self.assertEqual(worker.post(path + "/start", json={}, headers=self.headers).status_code, 400)
        self.assertEqual(other.get(path).status_code, 404)
        self.assertEqual(customer.post(path + "/start", json={"consent": True}, headers=self.headers).status_code, 403)
        self.assertEqual(worker.patch(f"/sajilo-api/bookings/{bid}", json={"status": "Accepted"}, headers=self.headers).status_code, 200)
        self.assertEqual(customer.get(path).json["state"], "not_started")
        self.assertEqual(worker.patch(path, json={"latitude": 27, "longitude": 88, "accuracy": 4}, headers=self.headers).status_code, 409)
        self.assertEqual(worker.post(path + "/start", json={"consent": True}, headers=self.headers).status_code, 200)
        self.assertFalse(worker.post(path + "/start", json={"consent": True}).status_code < 400)
        result = worker.patch(path, json={"latitude": 27.06, "longitude": 88.47, "accuracy": 4}, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertEqual(customer.get(path).json["state"], "live")
        self.assertEqual(self.client.get(path).json["latitude"], 27.06)
        self.assertEqual(worker.patch(path, json={"latitude": 27, "longitude": 88, "accuracy": 4}, headers=self.headers).status_code, 429)
        self.assertEqual(worker.patch(path, json={"latitude": float("nan"), "longitude": 88, "accuracy": 4}, headers=self.headers).status_code, 400)

    def test_tracking_stale_offline_retention_denial_and_session_expiry(self):
        bid, customer, worker, _, _ = self.tracking_fixture()
        path = f"/sajilo-api/bookings/{bid}/tracking"
        now = int(time.time())
        with patch("server.arrival.time.time", return_value=now):
            worker.post(path + "/start", json={"consent": True}, headers=self.headers)
            worker.patch(path, json={"latitude": 27, "longitude": 88, "accuracy": 5}, headers=self.headers)
        for age, state, visible in [(61, "stale", True), (181, "offline", True), (301, "offline", False), (7201, "stopped", False)]:
            with patch("server.arrival.time.time", return_value=now + age):
                result = customer.get(path).json
            self.assertEqual(result["state"], state)
            self.assertEqual(result["latitude"] is not None, visible)
        self.assertEqual(worker.post(path + "/start", json={"consent": True}, headers=self.headers).status_code, 200)
        self.assertEqual(worker.post(path + "/state", json={"state": "denied"}, headers=self.headers).status_code, 200)
        self.assertEqual(customer.get(path).json["state"], "denied")
        self.assertIsNone(customer.get(path).json["latitude"])
        worker.post(path + "/start", json={"consent": True}, headers=self.headers)
        worker.post(path + "/state", json={"state": "paused"}, headers=self.headers)
        self.assertEqual(customer.get(path).json["state"], "paused")
        worker.delete(path, headers=self.headers)
        self.assertEqual(customer.get(path).json["state"], "stopped")

    def test_terminal_changes_and_reassignment_clear_coordinates_atomically(self):
        for action in ("customer_cancel", "provider_cancel", "owner_complete", "provider_complete", "reassign"):
            with self.subTest(action=action):
                # One provider can hold multiple legacy bookings in this isolated lifecycle test.
                if action == "customer_cancel":
                    bid, customer, worker, _, pid = self.tracking_fixture()
                else:
                    uid, customer = self.account()
                    bid = self.add_booking(pid, uid, "Accepted")
                path = f"/sajilo-api/bookings/{bid}/tracking"
                worker.post(path + "/start", json={"consent": True}, headers=self.headers)
                worker.patch(path, json={"latitude": 27, "longitude": 88, "accuracy": 5}, headers=self.headers)
                if action == "customer_cancel":
                    result = customer.post(f"/sajilo-api/bookings/{bid}/cancel", json={}, headers=self.headers)
                elif action == "provider_cancel":
                    result = worker.patch(f"/sajilo-api/bookings/{bid}", json={"status": "Cancelled"}, headers=self.headers)
                elif action == "provider_complete":
                    with database.connect() as db:
                        db.execute("UPDATE bookings SET completion_code='123456' WHERE id=?", (bid,))
                    result = worker.patch(f"/sajilo-api/bookings/{bid}", json={"status": "Completed", "code": "123456"}, headers=self.headers)
                else:
                    result = self.client.patch(f"/sajilo-api/owner/bookings/{bid}", json={"status": "Completed"} if action == "owner_complete" else {"provider_id": None, "status": "Pending"}, headers=self.headers)
                self.assertEqual(result.status_code, 200, result.json)
                with database.connect() as db:
                    track = db.execute("SELECT sharing,latitude FROM booking_tracking WHERE booking_id=?", (bid,)).fetchone()
                self.assertFalse(track["sharing"])
                self.assertIsNone(track["latitude"])

    def test_periodic_retention_purges_without_a_viewer(self):
        bid, _, worker, _, _ = self.tracking_fixture()
        path = f"/sajilo-api/bookings/{bid}/tracking"
        worker.post(path + "/start", json={"consent": True}, headers=self.headers)
        worker.patch(path, json={"latitude": 27, "longitude": 88, "accuracy": 5}, headers=self.headers)
        with database.connect() as db:
            db.execute("UPDATE booking_tracking SET updated_at=? WHERE booking_id=?", (int(time.time()) - 301, bid))
            arrival.purge_locations(db)
            self.assertIsNone(db.execute("SELECT latitude FROM booking_tracking WHERE booking_id=?", (bid,)).fetchone()[0])

    def test_closing_booked_slot_cannot_duplicate_its_capacity(self):
        sid, slot = self.slot()
        _, customer = self.account()
        self.assertEqual(self.book(customer, sid, slot).status_code, 201)
        self.client.patch(f"/sajilo-api/scheduling/slots/{sid}",
                          json={"enabled": False, "reason": "No new bookings"}, headers=self.headers)
        response = self.client.post("/sajilo-api/scheduling/slots", json=slot, headers=self.headers)
        self.assertEqual(response.status_code, 409, response.json)
        self.assertEqual(self.client.patch(f"/sajilo-api/scheduling/slots/{sid}",
                          json={"start_at": slot["end_at"]}, headers=self.headers).status_code, 400)

    def test_logout_revokes_points_and_account_removal_clears_alert_data(self):
        bid, customer, worker, _, _ = self.tracking_fixture()
        path = f"/sajilo-api/bookings/{bid}/tracking"
        worker.post(path + "/start", json={"consent": True}, headers=self.headers)
        worker.patch(path, json={"latitude": 27, "longitude": 88, "accuracy": 5}, headers=self.headers)
        self.assertEqual(worker.post("/sajilo-api/auth/logout", json={}, headers=self.headers).status_code, 200)
        self.assertFalse(customer.get(path).json["sharing"])
        self.assertIsNone(customer.get(path).json["latitude"])
        uid, a = self.account()
        a.post("/sajilo-api/availability-alerts", json={"category_id": 1, "consent": True}, headers=self.headers)
        self.slot()
        self.assertTrue(a.get("/sajilo-api/availability-alerts").json["notifications"])
        self.assertEqual(self.client.delete(f"/sajilo-api/owner/customers/{uid}", headers=self.headers).status_code, 200)
        with database.connect() as db:
            for table in ("availability_subscriptions", "availability_notifications"):
                self.assertFalse(db.execute(f"SELECT 1 FROM {table} WHERE customer_id=?", (uid,)).fetchone())

    def test_booking_cannot_recreate_data_after_racing_account_removal(self):
        uid, customer = self.account()
        sid, slot = self.slot()
        from server.database import get_db
        def revoke_after_authentication():
            db = get_db()
            db.execute("UPDATE users SET status='rejected',auth_version=auth_version+1 WHERE id=?", (uid,))
            db.commit()
            return db
        with patch("server.marketplace.get_db", side_effect=revoke_after_authentication):
            result = self.book(customer, sid, slot)
        self.assertEqual(result.status_code, 401, result.json)
        with database.connect() as db:
            self.assertFalse(db.execute("SELECT 1 FROM bookings WHERE customer_id=?", (uid,)).fetchone())


if __name__ == "__main__":
    unittest.main()
