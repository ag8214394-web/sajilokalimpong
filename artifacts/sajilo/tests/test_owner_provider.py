"""Regression checks using an isolated temporary database, never live records."""
import sys
import os
import json
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from werkzeug.security import generate_password_hash

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import database
from werkzeug.security import check_password_hash


class OwnerProviderTests(unittest.TestCase):
    def setUp(self):
        schema = "test_" + uuid.uuid4().hex[:12]
        os.environ.pop("SAJILO_DB_SCHEMA", None)
        with database.connect() as db:
            db.execute(f"CREATE SCHEMA {schema}")
        os.environ["SAJILO_DB_SCHEMA"] = schema
        self.addCleanup(self.drop_schema, schema)
        with database.connect() as db:
            db._conn.execute(database.SCHEMA_FILE.read_text())
        from app import create_app
        self.app = create_app()
        self.app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
        self.client = self.app.test_client()
        with database.connect() as db:
            db.execute("UPDATE users SET must_change_password=0 WHERE role='admin'")
        with self.client.session_transaction() as session:
            session.update(uid=1, version=1, csrf="test-csrf")
        self.headers = {"X-CSRF-Token": "test-csrf"}
        self.data = dict(name="Test Provider", email="provider@example.test",
                         mobile="9876543210", password="TestProviderOnly123!",
                         category_id=1, city="Kalimpong", experience=3,
                         bio="Plumbing services", status="approved")

    @staticmethod
    def drop_schema(schema):
        os.environ.pop("SAJILO_DB_SCHEMA", None)
        with database.connect() as db:
            db.execute(f"DROP SCHEMA {schema} CASCADE")

    def test_admin_sees_stored_customer_data(self):
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,password_hash,role,status)
                VALUES ('Test Customer','customer@example.test','9876543211','x','customer','approved')
            """).lastrowid
        self.add_booking(None, customer_id, "Pending")
        rows = self.client.get("/sajilo-api/owner/customers").json
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["email"], "customer@example.test")
        self.assertEqual(rows[0]["booking_count"], 1)
        self.assertEqual(rows[0]["last_phone"], "9876543210")
        self.assertNotIn("password_hash", rows[0])
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.get("/sajilo-api/owner/customers").status_code, 401)

    def test_booking_whatsapp_opt_in_sends_confirmation_to_booking_number(self):
        provider = self.post().json
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,phone_key,password_hash,role,status)
                VALUES ('WhatsApp Customer','wa@example.test','9876543210','919876543210','x','customer','approved')
            """).lastrowid
        customer = self.app.test_client()
        with customer.session_transaction() as session:
            session.update(uid=customer_id, version=1, csrf="customer-csrf")
        payload = {
            "category_id": 1, "address": "Test address, Kalimpong", "city": "Kalimpong",
            "phone": "9876543210", "whatsapp_phone": "+91 9123456789", "whatsapp_opt_in": True,
            "scheduled_at": "2027-01-01T12:00:00Z", "latitude": 27.0594, "longitude": 88.4692,
        }
        with patch("server.marketplace.whatsapp.send_update") as send_update:
            response = customer.post("/sajilo-api/bookings", json=payload, headers={"X-CSRF-Token": "customer-csrf"})
        self.assertEqual(response.status_code, 201)
        booking = response.json
        self.assertEqual(booking["whatsapp_phone"], "919123456789")
        self.assertTrue(booking["whatsapp_opt_in"])
        send_update.assert_called_once()
        recipient, receipt = send_update.call_args.args
        self.assertEqual(recipient, "919123456789")
        self.assertIn("booking request mil gayi hai", receipt)
        self.assertIn("Plumbing", receipt)
        self.assertIn("review me hai", receipt)
        self.assertIn("SJL-", receipt)
        with patch("server.marketplace.whatsapp.send_update") as send_update:
            approved = self.client.patch(
                f"/sajilo-api/owner/bookings/{booking['id']}",
                json={"status": "Approved", "provider_id": provider["id"]},
                headers=self.headers,
            )
        self.assertEqual(approved.status_code, 200)
        send_update.assert_called_once()
        recipient, message = send_update.call_args.args
        self.assertEqual(recipient, "919123456789")
        self.assertIn("booking confirm ho gayi", message)
        self.assertIn("Plumbing", message)
        self.assertIn(provider["name"], message)
        self.assertIn("SJL-", message)

        provider_client = self.app.test_client()
        with provider_client.session_transaction() as session:
            session.update(uid=provider["id"], version=1, csrf="provider-csrf")
        provider_booking = provider_client.get("/sajilo-api/bookings").json[0]
        self.assertNotIn("whatsapp_phone", provider_booking)
        self.assertNotIn("whatsapp_opt_in", provider_booking)

        payload["whatsapp_opt_in"] = False
        payload["whatsapp_phone"] = ""
        payload["scheduled_at"] = "2027-01-02T12:00:00Z"
        with patch("server.marketplace.whatsapp.send_update") as send_update:
            no_opt_in = customer.post(
                "/sajilo-api/bookings", json=payload, headers={"X-CSRF-Token": "customer-csrf"}
            )
        send_update.assert_not_called()
        self.assertEqual(no_opt_in.status_code, 201)
        self.assertFalse(no_opt_in.json["whatsapp_opt_in"])
        self.assertIsNone(no_opt_in.json["whatsapp_phone"])
        with patch("server.marketplace.whatsapp.send_update") as send_update:
            approved_without_opt_in = self.client.patch(
                f"/sajilo-api/owner/bookings/{no_opt_in.json['id']}",
                json={"status": "Approved", "provider_id": provider["id"]},
                headers=self.headers,
            )
        self.assertEqual(approved_without_opt_in.status_code, 200)
        send_update.assert_not_called()

    def test_admin_can_update_whatsapp_template_name_used_for_notifications(self):
        from server import whatsapp

        initial = self.client.get("/sajilo-api/owner/whatsapp-template")
        self.assertEqual(initial.status_code, 200)
        self.assertTrue(initial.json["template_name"])

        saved = self.client.put(
            "/sajilo-api/owner/whatsapp-template",
            json={"template_name": "booking_update_v2"},
            headers=self.headers,
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json["template_name"], "booking_update_v2")
        self.assertEqual(self.client.get("/sajilo-api/owner/whatsapp-template").json["template_name"],
                         "booking_update_v2")
        self.assertEqual(whatsapp.update_config()["template_name"], "booking_update_v2")

        for invalid in ("", "Booking-Update", "template name", "template.update"):
            response = self.client.put(
                "/sajilo-api/owner/whatsapp-template",
                json={"template_name": invalid},
                headers=self.headers,
            )
            self.assertEqual(response.status_code, 400, invalid)

        anonymous = self.app.test_client()
        self.assertEqual(anonymous.get("/sajilo-api/owner/whatsapp-template").status_code, 401)
        anonymous_csrf = anonymous.get("/sajilo-api/session").json["csrf"]
        self.assertEqual(anonymous.put(
            "/sajilo-api/owner/whatsapp-template",
            json={"template_name": "booking_update_v3"},
            headers={"X-CSRF-Token": anonymous_csrf},
        ).status_code, 401)

        class InlineThread:
            def __init__(self, target, daemon=False):
                self.target = target

            def start(self):
                self.target()

        with patch.dict(os.environ, {"WHATSAPP_PHONE_NUMBER_ID": "test-phone-id"}), \
                patch("threading.Thread", InlineThread), \
                patch("server.whatsapp._identity_headers", return_value={}), \
                patch("server.whatsapp._audience", return_value="https://connector.example"), \
                patch("server.whatsapp.urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = b'{"messages":[{"id":"wamid.admin-template-test"}]}'
            whatsapp.send_update("919876543210", "Booking approved.")
        sent = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual(sent["template"]["name"], "booking_update_v2")
        self.assertEqual(sent["template"]["language"]["code"], whatsapp.UPDATE_LANGUAGE)

    def test_admin_sets_booking_price_and_customer_sees_it(self):
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,password_hash,role,status)
                VALUES ('Test Customer','customer@example.test','9876543211','x','customer','approved')
            """).lastrowid
        booking_id = self.add_booking(None, customer_id, "Pending")
        url = f"/sajilo-api/owner/bookings/{booking_id}"
        self.assertEqual(self.client.patch(url, json={"price": 750}, headers=self.headers).json["price"], 750)
        for bad in (-1, "abc", True):
            self.assertEqual(self.client.patch(url, json={"price": bad}, headers=self.headers).status_code, 400)
        customer = self.app.test_client()
        with customer.session_transaction() as session:
            session.update(uid=customer_id, version=1, csrf="c")
        self.assertEqual(customer.get("/sajilo-api/bookings").json[0]["price"], 750)
        self.assertEqual(customer.patch(url, json={"price": 1}, headers={"X-CSRF-Token": "c"}).status_code, 403)

    def test_customer_signs_up_and_logs_in_with_mobile_without_email(self):
        guest = self.app.test_client()
        csrf = guest.get("/sajilo-api/session").json["csrf"]
        headers = {"X-CSRF-Token": csrf}
        r = guest.post("/sajilo-api/auth/register", headers=headers, json=dict(
            name="Mobile Customer", mobile="98765 43210", password="CustomerPass123!", role="customer"))
        self.assertEqual(r.status_code, 201, r.json)
        self.assertIsNone(r.json["user"]["email"])
        for identifier in ("9876543210", "+91 98765-43210", "09876543210"):
            other = self.app.test_client()
            token = other.get("/sajilo-api/session").json["csrf"]
            ok = other.post("/sajilo-api/auth/login", headers={"X-CSRF-Token": token}, json=dict(
                identifier=identifier, password="CustomerPass123!", role="customer"))
            self.assertEqual(ok.status_code, 200, identifier)
        dup = self.app.test_client()
        token = dup.get("/sajilo-api/session").json["csrf"]
        self.assertEqual(dup.post("/sajilo-api/auth/register", headers={"X-CSRF-Token": token}, json=dict(
            name="Other", mobile="9876543210", password="CustomerPass123!", role="customer")).status_code, 409)
        bad = dup.post("/sajilo-api/auth/login", headers={"X-CSRF-Token": token}, json=dict(
            identifier="9876543210", password="wrong-password", role="customer"))
        self.assertEqual(bad.status_code, 401)

    def test_admin_uploads_category_image(self):
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
        url = "/sajilo-api/owner/categories/1/image"
        self.assertEqual(self.client.put(url, data=b"not an image", headers=self.headers).status_code, 400)
        r = self.client.put(url, data=png, headers=self.headers, content_type="image/png")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json["image_version"], 1)
        guest = self.app.test_client()
        img = guest.get("/sajilo-api/categories/1/image")
        self.assertEqual((img.status_code, img.mimetype, img.data), (200, "image/png", png))
        self.assertEqual(guest.put(url, data=png).status_code, 403)
        self.assertEqual(self.client.put(url, data=png, headers=self.headers).json["image_version"], 2)
        self.assertEqual(self.client.delete(url, headers=self.headers).json["image_version"], None)
        self.assertEqual(guest.get("/sajilo-api/categories/1/image").status_code, 404)

    def test_completion_needs_admin_issued_code_then_customer_can_review(self):
        provider = self.post().json
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,password_hash,role,status)
                VALUES ('Test Customer','customer@example.test','9876543211','x','customer','approved')
            """).lastrowid
        booking_id = self.add_booking(provider["id"], customer_id, "Accepted")
        worker = self.app.test_client()
        with worker.session_transaction() as session:
            session.update(uid=provider["id"], version=1, csrf="w")
        customer = self.app.test_client()
        with customer.session_transaction() as session:
            session.update(uid=customer_id, version=1, csrf="c")
        wh, ch = {"X-CSRF-Token": "w"}, {"X-CSRF-Token": "c"}
        url = f"/sajilo-api/bookings/{booking_id}"
        done = lambda code=None: worker.patch(url, json={"status": "Completed", "code": code}, headers=wh)
        self.assertEqual(done("123456").status_code, 409)  # no code issued yet
        issued = self.client.post(f"/sajilo-api/owner/bookings/{booking_id}/completion-code", headers=self.headers)
        code = issued.json["completion_code"]
        self.assertRegex(code, r"^\d{6}$")
        self.assertEqual(customer.get("/sajilo-api/bookings").json[0]["completion_code"], code)
        provider_view = worker.get("/sajilo-api/bookings").json[0]
        self.assertNotIn("completion_code", provider_view)
        self.assertTrue(provider_view["code_issued"])
        self.assertEqual(done("000000" if code != "000000" else "111111").status_code, 403)
        self.assertEqual(done().status_code, 403)
        self.assertEqual(customer.post(f"{url}/feedback", json={"rating": 5}, headers=ch).status_code, 409)
        self.assertEqual(done(code).json["status"], "Completed")
        self.assertEqual(customer.post(f"{url}/feedback", json={"rating": 6}, headers=ch).status_code, 400)
        ok = customer.post(f"{url}/feedback", json={"rating": 4, "feedback": "Good work"}, headers=ch)
        self.assertEqual((ok.status_code, ok.json["rating"], ok.json["feedback"]), (200, 4, "Good work"))
        self.assertEqual(customer.post(f"{url}/feedback", json={"rating": 5}, headers=ch).status_code, 409)
        self.assertEqual(worker.post(f"{url}/feedback", json={"rating": 5}, headers=wh).status_code, 403)

    def test_password_reset_code_and_admin_recovery(self):
        provider = self.post().json
        guest = self.app.test_client()
        h = {"X-CSRF-Token": guest.get("/sajilo-api/session").json["csrf"]}
        reset = lambda code, pw="NewProviderPass1!": guest.post("/sajilo-api/auth/reset", headers=h, json=dict(
            identifier="9876543210", role="provider", code=code, new_password=pw))
        self.assertEqual(reset("123456").status_code, 403)
        code = self.client.post(f"/sajilo-api/owner/users/{provider['id']}/reset-code", headers=self.headers).json["code"]
        self.assertEqual(guest.post(f"/sajilo-api/owner/users/{provider['id']}/reset-code", headers=h).status_code, 401)
        self.assertEqual(reset(code, "short").status_code, 400)
        self.assertEqual(reset(code).status_code, 200)
        self.assertEqual(reset(code).status_code, 403)  # single use
        ok = guest.post("/sajilo-api/auth/login", headers=h, json=dict(
            identifier="9876543210", password="NewProviderPass1!", role="provider"))
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(self.client.post("/sajilo-api/owner/users/1/reset-code", headers=self.headers).status_code, 404)
        guest = self.app.test_client()
        h = {"X-CSRF-Token": guest.get("/sajilo-api/session").json["csrf"]}
        rec = lambda **d: guest.post("/sajilo-api/owner/recover", headers=h, json=d)
        os.environ.pop("ADMIN_RECOVERY_KEY", None)
        self.assertEqual(rec(key="x" * 20, new_password="BrandNewOwner123!").status_code, 503)
        os.environ["ADMIN_RECOVERY_KEY"] = "recovery-key-for-tests"
        self.addCleanup(os.environ.pop, "ADMIN_RECOVERY_KEY", None)
        self.assertEqual(rec(key="wrong-key-wrong", new_password="BrandNewOwner123!").status_code, 403)
        self.assertEqual(rec(key="recovery-key-for-tests", new_password="BrandNewOwner123!").status_code, 200)
        login = guest.post("/sajilo-api/owner/login", headers=h, json=dict(username="admin", password="BrandNewOwner123!"))
        self.assertEqual(login.status_code, 200)

    def test_customer_cancel_and_provider_rating(self):
        provider = self.post().json
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,password_hash,role,status)
                VALUES ('Test Customer','customer@example.test','9876543211','x','customer','approved')
            """).lastrowid
        done = self.add_booking(provider["id"], customer_id, "Completed")
        active = self.add_booking(provider["id"], customer_id, "Approved")
        with database.connect() as db:
            db.execute("UPDATE bookings SET rating=4 WHERE id=?", (done,))
        listed = self.app.test_client().get("/sajilo-api/providers").json[0]
        self.assertEqual((listed["avg_rating"], listed["rating_count"]), (4.0, 1))
        customer = self.app.test_client()
        with customer.session_transaction() as session:
            session.update(uid=customer_id, version=1, csrf="c")
        h = {"X-CSRF-Token": "c"}
        self.assertEqual(customer.post(f"/sajilo-api/bookings/{done}/cancel", headers=h).status_code, 409)
        self.assertEqual(customer.post(f"/sajilo-api/bookings/{active}/cancel", headers=h).json["status"], "Cancelled")
        self.assertEqual(self.client.post(f"/sajilo-api/bookings/{active}/cancel", headers=self.headers).status_code, 403)

    def test_payment_record_and_provider_photos(self):
        provider = self.post().json
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,password_hash,role,status)
                VALUES ('Test Customer','customer@example.test','9876543211','x','customer','approved')
            """).lastrowid
        bid = self.add_booking(provider["id"], customer_id, "Completed")
        url = f"/sajilo-api/owner/bookings/{bid}/payment"
        self.assertEqual(self.client.post(url, json={"status": "Paid"}, headers=self.headers).status_code, 400)
        paid = self.client.post(url, json={"status": "Paid", "method": "UPI"}, headers=self.headers).json
        self.assertEqual((paid["payment_status"], paid["payment_method"]), ("Paid", "UPI"))
        self.assertTrue(paid["paid_at"])
        self.assertEqual(self.client.post(url, json={"status": "Unpaid"}, headers=self.headers).json["payment_method"], None)
        worker = self.app.test_client()
        with worker.session_transaction() as session:
            session.update(uid=provider["id"], version=1, csrf="w")
        h = {"X-CSRF-Token": "w"}
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 40
        self.assertEqual(worker.put("/sajilo-api/provider/photos/work", data=b"nope", headers=h).status_code, 400)
        self.assertEqual(worker.put("/sajilo-api/provider/photos/profile", data=png, headers=h).status_code, 200)
        for _ in range(6):
            r = worker.put("/sajilo-api/provider/photos/work", data=png, headers=h)
            self.assertEqual(r.status_code, 200)
        self.assertEqual(worker.put("/sajilo-api/provider/photos/work", data=png, headers=h).status_code, 409)
        listed = self.app.test_client().get("/sajilo-api/providers").json[0]
        self.assertEqual(len(listed["work_photos"]), 6)
        guest = self.app.test_client()
        self.assertEqual(guest.get(f"/sajilo-api/photos/{listed['profile_photo']}").data, png)
        self.assertEqual(guest.put("/sajilo-api/provider/photos/work", data=png).status_code, 403)
        self.assertEqual(self.client.delete(f"/sajilo-api/owner/photos/{listed['work_photos'][0]}", headers=self.headers).status_code, 200)
        self.assertEqual(worker.delete(f"/sajilo-api/provider/photos/{listed['work_photos'][1]}", headers=h).status_code, 200)

    def test_membership_fees_and_activation(self):
        provider = self.post().json
        base = f"/sajilo-api/owner/providers/{provider['id']}/membership"
        self.assertEqual(self.client.post(base, json={"plan": "monthly", "method": "UPI"}, headers=self.headers).status_code, 409)
        fees = self.client.put("/sajilo-api/owner/membership-fees", json={"monthly": 199, "annual": 1999}, headers=self.headers)
        self.assertEqual(fees.json, {"monthly": 199.0, "annual": 1999.0})
        self.assertEqual(self.client.put("/sajilo-api/owner/membership-fees", json={"monthly": -5}, headers=self.headers).status_code, 400)
        first = self.client.post(base, json={"plan": "monthly", "method": "UPI"}, headers=self.headers).json
        self.assertTrue(first["membership_active"])
        second = self.client.post(base, json={"plan": "annual", "method": "Cash"}, headers=self.headers).json
        self.assertGreater(second["membership_expires"], first["membership_expires"])
        self.assertEqual(self.client.post(base, json={"plan": "weekly", "method": "UPI"}, headers=self.headers).status_code, 400)
        worker = self.app.test_client()
        with worker.session_transaction() as session:
            session.update(uid=provider["id"], version=1, csrf="w")
        self.assertEqual(worker.get("/sajilo-api/provider/membership").json["annual"], 1999.0)
        self.assertEqual(self.app.test_client().get("/sajilo-api/provider/membership").status_code, 401)

    def test_commission_default_override_and_snapshot(self):
        provider = self.post().json
        base = "/sajilo-api/owner"
        self.assertEqual(self.client.put(base + "/commission", json={"percent": 101}, headers=self.headers).status_code, 400)
        self.assertEqual(self.client.put(base + "/commission", json={"percent": 10}, headers=self.headers).json["percent"], 10.0)
        self.assertEqual(self.client.get(f"/sajilo-api/providers").json[0].get("commission_percent"), None)
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,password_hash,role,status)
                VALUES ('Comm Customer','comm@example.test','9876543222','x','customer','approved')
            """).lastrowid
        first = self.add_booking(provider["id"], customer_id, "Approved")
        done = self.client.patch(f"{base}/bookings/{first}", json={"status": "Completed", "price": 1000}, headers=self.headers)
        self.assertEqual(done.status_code, 200)
        self.assertEqual(done.json["commission_percent"], 10.0)
        over = self.client.put(f"{base}/providers/{provider['id']}/commission", json={"percent": 5}, headers=self.headers).json
        self.assertEqual((over["commission_override"], over["commission_percent"]), (5.0, 5.0))
        self.client.put(base + "/commission", json={"percent": 20}, headers=self.headers)
        second = self.add_booking(provider["id"], customer_id, "Approved")
        self.assertEqual(self.client.patch(f"{base}/bookings/{second}", json={"status": "Completed", "price": 1000}, headers=self.headers).json["commission_percent"], 5.0)
        cleared = self.client.put(f"{base}/providers/{provider['id']}/commission", json={"percent": ""}, headers=self.headers).json
        self.assertEqual((cleared["commission_override"], cleared["commission_percent"]), (None, 20.0))
        self.assertEqual(self.client.get(base + "/summary").json["commission_earned"], 150.0)
        self.client.put(base + "/membership-fees", json={"monthly": 199}, headers=self.headers)
        custom = self.client.post(f"{base}/providers/{provider['id']}/membership", json={"plan": "monthly", "method": "UPI", "amount": 99}, headers=self.headers)
        self.assertEqual(custom.status_code, 200)
        with database.connect() as db:
            self.assertEqual(db.execute("SELECT amount FROM provider_memberships WHERE user_id=?", (provider["id"],)).fetchone()[0], 99.0)

    def post(self, **changes):
        return self.client.post("/sajilo-api/owner/providers",
                                json={**self.data, **changes}, headers=self.headers)

    def add_booking(self, provider_id, customer_id, booking_status="Approved"):
        with database.connect() as db:
            cursor = db.execute("""
                INSERT INTO bookings
                    (customer_id,category_id,provider_id,phone,address,city,scheduled_at,latitude,longitude,status)
                VALUES (?,1,?,'9876543210','Test address, Kalimpong','Kalimpong',
                        '2027-01-01T12:00:00Z',27.0594,88.4692,?)
            """, (customer_id, provider_id, booking_status))
            return cursor.lastrowid

    def test_creation_is_atomic_private_and_keeps_admin_session(self):
        response = self.post(role="admin")
        self.assertEqual(response.status_code, 201)
        provider = response.json
        self.assertEqual(provider["status"], "approved")
        self.assertNotIn("password", provider)
        self.assertNotIn("password_hash", provider)
        with database.connect() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (provider["id"],)).fetchone()
            self.assertEqual(row["role"], "provider")
            self.assertTrue(check_password_hash(row["password_hash"], self.data["password"]))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM provider_profiles").fetchone()[0], 1)
        self.assertEqual(self.client.get("/sajilo-api/session").json["user"]["role"], "admin")
        self.assertEqual(self.client.get("/sajilo-api/owner/summary").json["approved_providers"], 1)
        self.assertEqual(self.client.get("/sajilo-api/owner/providers").json[0]["id"], provider["id"])
        login = self.app.test_client()
        csrf = login.get("/sajilo-api/session").json["csrf"]
        result = login.post("/sajilo-api/auth/login", json={
            "email": self.data["email"], "password": self.data["password"], "role": "provider"
        }, headers={"X-CSRF-Token": csrf})
        self.assertEqual(result.status_code, 200)

    def test_duplicate_does_not_create_orphan(self):
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(self.post(email=self.data["email"].upper()).status_code, 409)
        with database.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM provider_profiles").fetchone()[0], 1)

    def test_admin_can_delete_provider_without_bookings(self):
        provider = self.post().json
        with database.connect() as db:
            db.execute(
                "INSERT INTO provider_photos(user_id,kind,content_type,data) VALUES (?,'profile','image/png',?)",
                (provider["id"], b"profile"),
            )
            db.execute(
                "INSERT INTO provider_memberships(user_id,plan,amount,method,starts_on,expires_on) "
                "VALUES (?,'monthly',199,'Cash','2027-01-01','2027-02-01')",
                (provider["id"],),
            )
        response = self.client.delete(f"/sajilo-api/owner/providers/{provider['id']}", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        with database.connect() as db:
            self.assertIsNone(db.execute("SELECT id FROM users WHERE id=?", (provider["id"],)).fetchone())
            self.assertIsNone(db.execute("SELECT user_id FROM provider_profiles WHERE user_id=?", (provider["id"],)).fetchone())
            self.assertEqual(db.execute("SELECT COUNT(*) FROM provider_photos WHERE user_id=?", (provider["id"],)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM provider_memberships WHERE user_id=?", (provider["id"],)).fetchone()[0], 0)
        self.assertEqual(self.client.delete(f"/sajilo-api/owner/providers/{provider['id']}", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.delete(f"/sajilo-api/owner/providers/{provider['id']}").status_code, 403)

    def test_delete_provider_preserves_booking_history_and_blocks_active_jobs(self):
        provider = self.post().json
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,password_hash,role,status)
                VALUES ('History Customer','history@example.test','9876543211','x','customer','approved')
            """).lastrowid
        completed_id = self.add_booking(provider["id"], customer_id, "Completed")
        active_id = self.add_booking(provider["id"], customer_id, "Accepted")
        denied = self.client.delete(f"/sajilo-api/owner/providers/{provider['id']}", headers=self.headers)
        self.assertEqual(denied.status_code, 409)
        with database.connect() as db:
            self.assertIsNotNone(db.execute("SELECT id FROM users WHERE id=?", (provider["id"],)).fetchone())
            db.execute("UPDATE bookings SET status='Cancelled' WHERE id=?", (active_id,))

        deleted = self.client.delete(f"/sajilo-api/owner/providers/{provider['id']}", headers=self.headers)
        self.assertEqual(deleted.status_code, 200, deleted.json)
        with database.connect() as db:
            rows = db.execute(
                "SELECT id,provider_id,provider_name_snapshot FROM bookings WHERE id IN (?,?) ORDER BY id",
                (completed_id, active_id),
            ).fetchall()
        self.assertEqual([row["provider_id"] for row in rows], [None, None])
        self.assertEqual([row["provider_name_snapshot"] for row in rows], ["Test Provider", "Test Provider"])
        history = {row["id"]: row for row in self.client.get("/sajilo-api/bookings").json}
        self.assertEqual(history[completed_id]["provider_name"], "Test Provider")
        self.assertEqual(history[active_id]["provider_name"], "Test Provider")

    def test_validation_and_invalid_category_leave_no_accounts(self):
        for changes in [{"category_id": 99999}, {"experience": -1}, {"experience": 61},
                        {"email": "bad"}, {"mobile": "123"}, {"password": "short"},
                        {"status": "rejected"}, {"name": ""}]:
            with self.subTest(changes=list(changes)):
                self.assertEqual(self.post(**changes).status_code, 400)
        with database.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM users WHERE role='provider'").fetchone()[0], 0)

    def test_pending_requires_approval(self):
        self.assertEqual(self.post(status="pending").status_code, 201)
        login = self.app.test_client()
        csrf = login.get("/sajilo-api/session").json["csrf"]
        result = login.post("/sajilo-api/auth/login", json={
            "email": self.data["email"], "password": self.data["password"], "role": "provider"
        }, headers={"X-CSRF-Token": csrf})
        self.assertEqual(result.status_code, 403)

    def test_access_and_csrf_are_enforced(self):
        self.assertEqual(self.client.post("/sajilo-api/owner/providers", json=self.data).status_code, 403)
        anonymous = self.app.test_client()
        csrf = anonymous.get("/sajilo-api/session").json["csrf"]
        self.assertEqual(anonymous.post("/sajilo-api/owner/providers", json=self.data,
                                       headers={"X-CSRF-Token": csrf}).status_code, 401)
        with database.connect() as db:
            db.execute("UPDATE users SET role='customer' WHERE id=1")
        self.assertEqual(self.post().status_code, 403)

    def test_assigned_provider_can_cancel_active_booking_and_customer_sees_it(self):
        provider = self.post().json
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,password_hash,role,status)
                VALUES ('Test Customer','customer@example.test','9876543211',?,'customer','approved')
            """, (generate_password_hash("CustomerPassword123!"),)).lastrowid
        booking_id = self.add_booking(provider["id"], customer_id)

        worker = self.app.test_client()
        with worker.session_transaction() as session:
            session.update(uid=provider["id"], version=1, csrf="worker-csrf")
        response = worker.patch(f"/sajilo-api/bookings/{booking_id}",
                                json={"status": "Cancelled"},
                                headers={"X-CSRF-Token": "worker-csrf"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "Cancelled")
        self.assertTrue(any(b["id"] == booking_id and b["status"] == "Cancelled"
                            for b in worker.get("/sajilo-api/bookings").json))

        customer = self.app.test_client()
        with customer.session_transaction() as session:
            session.update(uid=customer_id, version=1, csrf="customer-csrf")
        self.assertTrue(any(b["id"] == booking_id and b["status"] == "Cancelled"
                            for b in customer.get("/sajilo-api/bookings").json))
        self.assertEqual(worker.patch(f"/sajilo-api/bookings/{booking_id}",
                                     json={"status": "Completed"},
                                     headers={"X-CSRF-Token": "worker-csrf"}).status_code, 409)

    def test_provider_cannot_cancel_another_providers_or_completed_job(self):
        provider = self.post().json
        other_data = dict(self.data, email="another-provider@example.test", mobile="9876543299")
        other_provider = self.post(**other_data).json
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,password_hash,role,status)
                VALUES ('Test Customer','customer@example.test','9876543211',?,'customer','approved')
            """, (generate_password_hash("CustomerPassword123!"),)).lastrowid
        another_jobs_booking = self.add_booking(other_provider["id"], customer_id)
        completed_booking = self.add_booking(provider["id"], customer_id, "Completed")
        worker = self.app.test_client()
        with worker.session_transaction() as session:
            session.update(uid=provider["id"], version=1, csrf="worker-csrf")

        self.assertEqual(worker.patch(f"/sajilo-api/bookings/{another_jobs_booking}",
                                     json={"status": "Cancelled"},
                                     headers={"X-CSRF-Token": "worker-csrf"}).status_code, 404)
        self.assertEqual(worker.patch(f"/sajilo-api/bookings/{completed_booking}",
                                     json={"status": "Cancelled"},
                                     headers={"X-CSRF-Token": "worker-csrf"}).status_code, 409)


if __name__ == "__main__":
    unittest.main()