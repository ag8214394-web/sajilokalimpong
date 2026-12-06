"""Rescheduling invariants and private provider-ID application/review controls."""
import os
import sys
import time
import uuid
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_owner_provider as fixtures
from server import database


class ReschedulingIdentityTests(unittest.TestCase):
    def setUp(self):
        fixtures.OwnerProviderTests.setUp(self)
        self.original_private_dir = os.environ.get("PRIVATE_OBJECT_DIR")
        self.addCleanup(self._restore_private_dir)

    def _restore_private_dir(self):
        if self.original_private_dir is None:
            os.environ.pop("PRIVATE_OBJECT_DIR", None)
        else:
            os.environ["PRIVATE_OBJECT_DIR"] = self.original_private_dir
    drop_schema = staticmethod(fixtures.OwnerProviderTests.drop_schema)
    post = fixtures.OwnerProviderTests.post
    add_booking = fixtures.OwnerProviderTests.add_booking

    def account(self, email=None):
        name = uuid.uuid4().hex[:10]
        mobile = "98" + str(int(uuid.uuid4().hex[:8], 16)).zfill(8)
        with database.connect() as db:
            uid = db.execute("""INSERT INTO users(name,email,mobile,password_hash,role,status)
                                VALUES (?,?,?,'x','customer','approved')""",
                             (name, email or name + "@example.test", mobile)).lastrowid
        return uid, self.session(uid)

    def session(self, uid):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session.update(uid=uid, version=1, csrf="test-csrf")
        return client

    def slot(self, offset=2, provider_id=None, capacity=1):
        from server.scheduling import iso
        start = (datetime.now(timezone.utc) + timedelta(days=offset)).replace(minute=0, second=0, microsecond=0)
        payload = dict(category_id=1, provider_id=provider_id, capacity=capacity,
                       start_at=iso(start), end_at=iso(start + timedelta(hours=1)))
        response = self.client.post("/sajilo-api/scheduling/slots", json=payload, headers=self.headers)
        self.assertEqual(response.status_code, 201, response.json)
        with database.connect() as db:
            sid = db.execute("SELECT MAX(id) FROM working_slots").fetchone()[0]
        return sid, payload

    def book(self, client, sid, slot):
        return client.post("/sajilo-api/bookings", json={
            "category_id": 1, "phone": "9876543211", "address": "Kalimpong test address",
            "city": "Kalimpong", "latitude": 27.06, "longitude": 88.47,
            "scheduled_at": slot["start_at"], "slot_id": sid,
        }, headers=self.headers)

    def test_pending_booking_reschedules_atomically_and_preserves_financial_history(self):
        _, customer = self.account()
        first_id, first_slot = self.slot(offset=2)
        second_id, second_slot = self.slot(offset=3)
        created = self.book(customer, first_id, first_slot)
        self.assertEqual(created.status_code, 201, created.json)
        booking_id = created.json["id"]
        with database.connect() as db:
            db.execute("""UPDATE bookings SET price=725,payment_method='Cash',payment_status='Unpaid'
                          WHERE id=?""", (booking_id,))
        date = (datetime.fromisoformat(second_slot["start_at"].replace("Z", "+00:00")) + timedelta(hours=5, minutes=30)).date().isoformat()
        listed = customer.get(f"/sajilo-api/customer/bookings/{booking_id}/reschedule-slots?date={date}")
        self.assertEqual(listed.status_code, 200, listed.json)
        self.assertEqual(listed.json["timezone"], "Asia/Kolkata")
        self.assertTrue(any(s["id"] == second_id and s["available"] for s in listed.json["slots"]))
        with patch("server.marketplace.notify_customer"):
            changed = customer.post(f"/sajilo-api/customer/bookings/{booking_id}/reschedule",
                                    json={"slot_id": second_id}, headers=self.headers)
        self.assertEqual(changed.status_code, 200, changed.json)
        self.assertEqual(changed.json["slot_id"], second_id)
        self.assertEqual(changed.json["status"], "Pending Quote")
        self.assertEqual(changed.json["price"], 725)
        self.assertEqual(changed.json["payment_method"], "Cash")
        self.assertEqual(changed.json["payment_status"], "Unpaid")
        self.assertEqual(changed.json["reference"], created.json["reference"])
        history = customer.get(f"/sajilo-api/bookings/{booking_id}/schedule-history")
        self.assertEqual(history.status_code, 200, history.json)
        self.assertEqual(len(history.json), 1)
        self.assertEqual(history.json[0]["previous_slot_id"], first_id)
        self.assertEqual(history.json[0]["new_slot_id"], second_id)
        self.assertEqual(self.client.get("/sajilo-api/bookings").json[0]["scheduled_at"], changed.json["scheduled_at"])
        _, other = self.account()
        self.assertEqual(other.get(f"/sajilo-api/bookings/{booking_id}/schedule-history").status_code, 404)
        self.assertEqual(other.get(f"/sajilo-api/customer/bookings/{booking_id}/reschedule-slots?date={date}").status_code, 404)

    def test_full_slot_keeps_old_reservation_and_approved_change_returns_to_pending(self):
        provider = self.post().json
        _, customer = self.account()
        _, other = self.account()
        first_id, first_slot = self.slot(offset=2, capacity=1)
        second_id, second_slot = self.slot(offset=3, capacity=1)
        created = self.book(customer, first_id, first_slot)
        self.assertEqual(created.status_code, 201, created.json)
        occupied = self.book(other, second_id, second_slot)
        self.assertEqual(occupied.status_code, 201, occupied.json)
        booking_id = created.json["id"]
        # Keep this test on the legacy review state; newly created requests now use Pending Quote.
        with database.connect() as db:
            db.execute("UPDATE bookings SET status='Pending' WHERE id=?", (booking_id,))
        self.assertEqual(self.client.patch(f"/sajilo-api/owner/bookings/{booking_id}",
                                           json={"status": "Approved", "provider_id": provider["id"]},
                                           headers=self.headers).status_code, 200)
        with database.connect() as db:
            db.execute("""INSERT INTO booking_tracking(booking_id,provider_id,sharing,state,latitude,longitude,updated_at)
                          VALUES (?, ?, TRUE, 'live', 27.06, 88.47, ?)""",
                       (booking_id, provider["id"], int(time.time())))
        with patch("server.marketplace.notify_customer"):
            denied = customer.post(f"/sajilo-api/customer/bookings/{booking_id}/reschedule",
                                   json={"slot_id": second_id}, headers=self.headers)
        self.assertEqual(denied.status_code, 409, denied.json)
        with database.connect() as db:
            before = db.execute("SELECT scheduled_at,slot_id,status FROM bookings WHERE id=?", (booking_id,)).fetchone()
            self.assertEqual((before["slot_id"], before["status"]), (first_id, "Approved"))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM booking_schedule_changes WHERE booking_id=?", (booking_id,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM bookings WHERE slot_id=? AND status<>'Cancelled'", (first_id,)).fetchone()[0], 1)

        third_id, third_slot = self.slot(offset=4, capacity=1)
        with patch("server.marketplace.notify_customer"):
            changed = customer.post(f"/sajilo-api/customer/bookings/{booking_id}/reschedule",
                                    json={"slot_id": third_id}, headers=self.headers)
        self.assertEqual(changed.status_code, 200, changed.json)
        self.assertEqual(changed.json["status"], "Pending")
        self.assertEqual(changed.json["provider_id"], provider["id"])
        provider_client = self.session(provider["id"])
        provider_rows = provider_client.get("/sajilo-api/bookings").json
        self.assertFalse(any(row["id"] == booking_id for row in provider_rows),
                         "A rescheduled request must not appear as provider-approved work before review.")
        approved_again = self.client.patch(f"/sajilo-api/owner/bookings/{booking_id}",
                                           json={"status": "Approved", "provider_id": provider["id"]},
                                           headers=self.headers)
        self.assertEqual(approved_again.status_code, 200, approved_again.json)
        provider_rows = provider_client.get("/sajilo-api/bookings").json
        self.assertEqual(next(row for row in provider_rows if row["id"] == booking_id)["scheduled_at"],
                         changed.json["scheduled_at"])
        with database.connect() as db:
            track = db.execute("SELECT sharing,latitude FROM booking_tracking WHERE booking_id=?", (booking_id,)).fetchone()
        self.assertFalse(track["sharing"])
        self.assertIsNone(track["latitude"])

    def test_accepted_or_ended_bookings_explain_reschedule_gate(self):
        _, customer = self.account()
        sid, slot = self.slot()
        created = self.book(customer, sid, slot)
        booking_id = created.json["id"]
        with database.connect() as db:
            db.execute("UPDATE bookings SET status='Accepted' WHERE id=?", (booking_id,))
        accepted = customer.post(f"/sajilo-api/customer/bookings/{booking_id}/reschedule",
                                 json={"slot_id": sid + 1}, headers=self.headers)
        self.assertEqual(accepted.status_code, 409)
        self.assertIn("accepted or started", accepted.json["error"])
        with database.connect() as db:
            db.execute("UPDATE bookings SET status='Completed' WHERE id=?", (booking_id,))
        ended = customer.post(f"/sajilo-api/customer/bookings/{booking_id}/reschedule",
                              json={"slot_id": sid + 1}, headers=self.headers)
        self.assertEqual(ended.status_code, 409)
        self.assertIn("ended or was cancelled", ended.json["error"])

    def applicant(self, email=None, consent=True):
        guest = self.app.test_client()
        csrf = guest.get("/sajilo-api/session").json["csrf"]
        email = email or uuid.uuid4().hex + "@example.test"
        mobile = "9" + str(int(uuid.uuid4().hex[:9], 16)).zfill(9)
        result = guest.post("/sajilo-api/provider-applications", headers={"X-CSRF-Token": csrf}, json={
            "name": "Provider Applicant", "email": email,
            "mobile": mobile, "password": "ProviderApply123!",
            "category_id": 1, "city": "Kalimpong", "experience": 4,
            "bio": "Repair work", "identity_consent": consent,
        })
        return guest, csrf, result, email

    def upload_document(self, client, csrf, token, data=b"%PDF-1.7\nprivate-test-file"):
        os.environ["PRIVATE_OBJECT_DIR"] = "test-bucket/private"
        upload_headers = {"X-CSRF-Token": csrf}
        with patch("server.provider_applications.storage.signed_url", return_value="https://storage.invalid/upload"):
            ticket = client.post("/sajilo-api/provider-applications/upload-url", headers=upload_headers, json={
                "application_token": token, "size": len(data), "content_type": "application/pdf",
                "document_type": "masked_aadhaar", "identity_consent": True,
            })
        self.assertEqual(ticket.status_code, 201, ticket.json)
        with patch("server.provider_applications.storage.download", return_value=data), \
             patch("server.provider_applications.storage.upload"):
            submitted = client.post("/sajilo-api/provider-applications/submit", headers=upload_headers,
                                    json={"application_token": token, "upload_id": ticket.json["upload_id"]})
        return submitted

    def test_provider_application_requires_consent_and_private_document_before_approval(self):
        guest, csrf, refused, _ = self.applicant(consent=False)
        self.assertEqual(refused.status_code, 400)
        legacy = guest.post("/sajilo-api/auth/register", headers={"X-CSRF-Token": csrf}, json={
            "name": "Legacy Provider", "email": "legacy-provider@example.test", "mobile": "9876543212",
            "password": "ProviderApply123!", "role": "provider", "category_id": 1,
            "city": "Kalimpong", "experience": 2,
        })
        self.assertEqual(legacy.status_code, 400)
        with database.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM users WHERE role='provider'").fetchone()[0], 0)
        guest, csrf, started, applicant_email = self.applicant()
        self.assertEqual(started.status_code, 201, started.json)
        token = started.json["application_token"]
        with database.connect() as db:
            provider_id = db.execute("SELECT id FROM users WHERE email=?", (applicant_email,)).fetchone()[0]
        self.assertEqual(self.client.patch(f"/sajilo-api/owner/providers/{provider_id}",
                                           json={"status": "approved"}, headers=self.headers).status_code, 409)
        login = self.app.test_client()
        login_csrf = login.get("/sajilo-api/session").json["csrf"]
        denied = login.post("/sajilo-api/auth/login", headers={"X-CSRF-Token": login_csrf}, json={
            "identifier": applicant_email, "password": "ProviderApply123!", "role": "provider",
        })
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.upload_document(guest, csrf, token).status_code, 200)
        rows = self.client.get("/sajilo-api/owner/providers").json
        record = next(item for item in rows if item["id"] == provider_id)
        self.assertEqual(record["application_status"], "submitted")
        self.assertEqual(record["identity_document"]["status"], "pending_review")
        self.assertNotIn("object_path", record["identity_document"])
        self.assertNotIn("application_token_hash", record)
        self.assertEqual(self.client.patch(f"/sajilo-api/owner/providers/{provider_id}",
                                           json={"status": "approved"}, headers=self.headers).status_code, 409)
        view_url = f"/sajilo-api/owner/providers/{provider_id}/identity-document"
        with patch("server.provider_applications.storage.download", return_value=b"%PDF-1.7\nreviewed"):
            document = self.client.get(view_url)
        self.assertEqual(document.status_code, 200)
        self.assertEqual(document.headers["Cache-Control"], "private, no-store")
        self.assertEqual(document.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("attachment", document.headers["Content-Disposition"])
        _, customer = self.account()
        self.assertEqual(customer.get(view_url).status_code, 403)
        another_provider = self.post(mobile="9876543224", email="unrelated-provider@example.test").json
        self.assertEqual(self.session(another_provider["id"]).get(view_url).status_code, 403)
        self.assertEqual(self.app.test_client().get(view_url).status_code, 401)
        bad_note = self.client.post(f"/sajilo-api/owner/providers/{provider_id}/identity-review",
                                    json={"decision": "verified", "reason": "ID number 123456789012"},
                                    headers=self.headers)
        self.assertEqual(bad_note.status_code, 400)
        reviewed = self.client.post(f"/sajilo-api/owner/providers/{provider_id}/identity-review",
                                    json={"decision": "verified", "reason": "Masked ID is legible"},
                                    headers=self.headers)
        self.assertEqual(reviewed.status_code, 200, reviewed.json)
        approved = self.client.patch(f"/sajilo-api/owner/providers/{provider_id}",
                                     json={"status": "approved"}, headers=self.headers)
        self.assertEqual(approved.status_code, 200, approved.json)
        with database.connect() as db:
            row = db.execute("""SELECT a.status,d.status AS document_status,d.delete_after
                FROM provider_applications a JOIN provider_identity_documents d ON d.application_id=a.id
                WHERE a.user_id=?""", (provider_id,)).fetchone()
            self.assertEqual((row["status"], row["document_status"]), ("approved", "verified"))
            self.assertGreater(row["delete_after"], int(time.time()))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM provider_document_access_log WHERE action='viewed'").fetchone()[0], 1)
        public_client = self.account()[1]
        public_providers = public_client.get("/sajilo-api/providers").json
        self.assertNotIn("identity_document", public_providers[0])

    def test_id_upload_checks_content_size_resubmission_and_withdrawal(self):
        guest, csrf, started, applicant_email = self.applicant()
        self.assertEqual(started.status_code, 201, started.json)
        token = started.json["application_token"]
        oversized = guest.post("/sajilo-api/provider-applications/upload-url", headers={"X-CSRF-Token": csrf}, json={
            "application_token": token, "size": 5 * 1024 * 1024 + 1, "content_type": "application/pdf",
            "document_type": "masked_aadhaar", "identity_consent": True,
        })
        self.assertEqual(oversized.status_code, 400)
        self.assertEqual(self.upload_document(guest, csrf, token).status_code, 200)
        with database.connect() as db:
            provider_id = db.execute("SELECT id FROM users WHERE email=?", (applicant_email,)).fetchone()[0]
        needs = self.client.post(f"/sajilo-api/owner/providers/{provider_id}/identity-review",
                                 json={"decision": "needs_resubmission", "reason": "Please upload a clearer masked ID."},
                                 headers=self.headers)
        self.assertEqual(needs.status_code, 200, needs.json)
        status = guest.post("/sajilo-api/provider-applications/status", headers={"X-CSRF-Token": csrf},
                            json={"application_token": token})
        self.assertEqual(status.json["status"], "needs_resubmission")
        self.assertIn("clearer masked", status.json["review_reason"])
        self.assertEqual(self.upload_document(guest, csrf, token, b"%PDF-1.7\nreplacement").status_code, 200)
        with database.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM provider_identity_documents WHERE user_id=?", (provider_id,)).fetchone()[0], "pending_review")
            self.assertTrue(db.execute("SELECT 1 FROM storage_deletions WHERE object_path LIKE '%/review/%' LIMIT 1").fetchone())
        with patch("server.provider_applications.storage.cleanup"):
            withdrawn = guest.post("/sajilo-api/provider-applications/withdraw", headers={"X-CSRF-Token": csrf},
                                   json={"application_token": token})
        self.assertEqual(withdrawn.status_code, 200, withdrawn.json)
        with database.connect() as db:
            self.assertIsNone(db.execute("SELECT id FROM users WHERE id=?", (provider_id,)).fetchone())
            self.assertIsNotNone(db.execute("SELECT 1 FROM provider_document_access_log WHERE action='withdrawn'").fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM storage_deletions WHERE object_path LIKE '%/review/%' LIMIT 1").fetchone())

    def test_provider_document_cleanup_keeps_the_callers_database_connection_open(self):
        from server.provider_storage import cleanup
        with database.connect() as db:
            cleanup(db, limit=1)
            self.assertEqual(db.execute("SELECT 1").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
