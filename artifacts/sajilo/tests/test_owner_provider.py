"""Regression checks using an isolated temporary database, never live records."""
import sys
import os
import json
import hashlib
import hmac
import unittest
import uuid
import time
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

    def test_guests_are_gated_from_marketplace_pages_and_service_details(self):
        guest = self.app.test_client()
        for path in ("/", "/home", "/services", "/book", "/dashboard", "/provider/dashboard"):
            with self.subTest(path=path):
                response = guest.get(path)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.headers["Location"], "/login")

        for path in ("/contact", "/cancellation-refunds"):
            with self.subTest(public_support_page=path):
                response = guest.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertNotIn(b"From \xe2\x82\xb9", response.data)

        for path in ("/sajilo-api/categories", "/sajilo-api/locations", "/sajilo-api/providers",
                     "/sajilo-api/categories/1/image", "/sajilo-api/photos/1"):
            with self.subTest(path=path):
                self.assertEqual(guest.get(path).status_code, 401)

        choices = guest.get("/sajilo-api/provider/application-categories")
        self.assertEqual(choices.status_code, 200)
        self.assertTrue(choices.json)
        self.assertEqual(set(choices.json[0]), {"id", "name"})
        self.assertEqual(self.client.get("/sajilo-api/categories").status_code, 200)
        self.assertEqual(self.client.get("/").headers["Location"], "/owner-admin")
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,password_hash,role,status)
                VALUES ('Gate Customer','gate@example.test','9876543225','x','customer','approved')
            """).lastrowid
        customer = self.app.test_client()
        with customer.session_transaction() as session:
            session.update(uid=customer_id, version=1)
        self.assertEqual(customer.get("/").headers["Location"], "/dashboard")
        self.assertEqual(customer.get("/home").status_code, 200)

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

    def test_admin_adds_customer_with_one_time_reset_code(self):
        response = self.client.post("/sajilo-api/owner/customers", json={
            "name": "New Customer",
            "email": "new-customer@example.test",
            "mobile": "9876543220",
        }, headers=self.headers)
        self.assertEqual(response.status_code, 201, response.json)
        self.assertEqual(response.json["expires_in_minutes"], 60)
        self.assertEqual(response.json["name"], "New Customer")
        self.assertNotIn("password", response.json)
        self.assertRegex(response.json["reset_code"], r"^\d{6}$")

        customer_client = self.app.test_client()
        customer_csrf = customer_client.get("/sajilo-api/session").json["csrf"]
        reset = customer_client.post("/sajilo-api/auth/reset", json={
            "identifier": "9876543220",
            "role": "customer",
            "code": response.json["reset_code"],
            "new_password": "CustomerPassword123!",
        }, headers={"X-CSRF-Token": customer_csrf})
        self.assertEqual(reset.status_code, 200, reset.json)
        login = customer_client.post("/sajilo-api/auth/login", json={
            "identifier": "9876543220",
            "role": "customer",
            "password": "CustomerPassword123!",
        }, headers={"X-CSRF-Token": customer_csrf})
        self.assertEqual(login.status_code, 200, login.json)

    def test_customer_delete_anonymizes_personal_data_and_keeps_payment_history(self):
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,phone_key,password_hash,role,status)
                VALUES ('Private Customer','private@example.test','9876543221','919876543221','x','customer','approved')
            """).lastrowid
        booking_id = self.add_booking(None, customer_id, "Completed")
        with database.connect() as db:
            db.execute("""
                UPDATE bookings SET phone='9876543221',whatsapp_phone='919876543221',
                    whatsapp_opt_in=TRUE,address='Private address',city='Kalimpong',
                    latitude=27.0594,longitude=88.4692,notes='Private job details',
                    price=325,payment_status='Paid',payment_method='Razorpay',
                    rating=5,feedback='Private feedback',feedback_at='2027-01-01T13:00:00Z'
                WHERE id=?
            """, (booking_id,))
            db.execute("""
                INSERT INTO payment_orders
                    (id,kind,user_id,booking_id,amount_paise,currency,razorpay_order_id,
                     razorpay_payment_id,status,created_at,paid_at)
                VALUES ('deletedcustomerpayment123','booking',?,?,32500,'INR',
                        'order_deleted123','pay_deleted123','paid',100,200)
            """, (customer_id, booking_id))
            db.execute("""
                INSERT INTO whatsapp_messages
                    (id,booking_reference,recipient_suffix,status,status_rank,created_at,updated_at,source)
                VALUES ('wamid.deleted-customer-test',?, '3221','delivered',3,100,200,'webhook')
            """, (f"SJL-{booking_id:05d}",))

        customer_session = self.app.test_client()
        with customer_session.session_transaction() as session:
            session.update(uid=customer_id, version=1, csrf="customer-csrf")
        response = self.client.delete(f"/sajilo-api/owner/customers/{customer_id}", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertIn("retained anonymously", response.json["message"])

        with database.connect() as db:
            user = db.execute("SELECT name,email,mobile,phone_key,status,auth_version FROM users WHERE id=?",
                              (customer_id,)).fetchone()
            booking = db.execute("""
                SELECT status,phone,whatsapp_phone,whatsapp_opt_in,address,city,latitude,longitude,
                       notes,completion_code,rating,feedback,price,payment_status,payment_method
                FROM bookings WHERE id=?
            """, (booking_id,)).fetchone()
            payment = db.execute(
                "SELECT user_id,amount_paise,status FROM payment_orders WHERE booking_id=?", (booking_id,)
            ).fetchone()
            whatsapp = db.execute(
                "SELECT recipient_suffix,status FROM whatsapp_messages WHERE booking_reference=?",
                (f"SJL-{booking_id:05d}",),
            ).fetchone()
        self.assertEqual((user["name"], user["email"], user["mobile"], user["phone_key"], user["status"]),
                         ("Deleted customer", None, "", None, "rejected"))
        self.assertGreater(user["auth_version"], 1)
        self.assertEqual(booking["status"], "Completed")
        self.assertEqual((booking["phone"], booking["whatsapp_phone"], booking["whatsapp_opt_in"]),
                         ("", None, False))
        self.assertEqual((booking["address"], booking["city"], booking["latitude"], booking["longitude"]),
                         ("Removed for privacy", "Removed", 0, 0))
        self.assertEqual((booking["notes"], booking["completion_code"], booking["rating"], booking["feedback"]),
                         ("", None, None, None))
        self.assertEqual((booking["price"], booking["payment_status"], booking["payment_method"]),
                         (325.0, "Paid", "Razorpay"))
        self.assertEqual((payment["user_id"], payment["amount_paise"], payment["status"]),
                         (customer_id, 32500, "paid"))
        self.assertEqual((whatsapp["recipient_suffix"], whatsapp["status"]), ("", "delivered"))
        self.assertEqual(self.client.get("/sajilo-api/owner/customers").json, [])
        self.assertIsNone(customer_session.get("/sajilo-api/session").json["user"])
        login_client = self.app.test_client()
        login_csrf = login_client.get("/sajilo-api/session").json["csrf"]
        old_login = login_client.post("/sajilo-api/auth/login", json={
            "identifier": "private@example.test", "role": "customer", "password": "old-password",
        }, headers={"X-CSRF-Token": login_csrf})
        self.assertEqual(old_login.status_code, 401)

    def test_customer_deletion_blocks_active_bookings_and_open_checkout(self):
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,phone_key,password_hash,role,status)
                VALUES ('Busy Customer','busy@example.test','9876543222','919876543222','x','customer','approved')
            """).lastrowid
        booking_id = self.add_booking(None, customer_id, "Pending")
        active = self.client.delete(f"/sajilo-api/owner/customers/{customer_id}", headers=self.headers)
        self.assertEqual(active.status_code, 409)
        with database.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM users WHERE id=?", (customer_id,)).fetchone()[0],
                             "approved")
            db.execute("UPDATE bookings SET status='Cancelled' WHERE id=?", (booking_id,))
            db.execute("""
                INSERT INTO payment_orders
                    (id,kind,user_id,booking_id,amount_paise,currency,razorpay_order_id,status,created_at)
                VALUES ('opencheckout123456789012','booking',?,?,10000,'INR','order_open123','created',?)
            """, (customer_id, booking_id, int(time.time())))
        checkout = self.client.delete(f"/sajilo-api/owner/customers/{customer_id}", headers=self.headers)
        self.assertEqual(checkout.status_code, 409)
        self.assertEqual(self.client.get("/sajilo-api/owner/customers").json[0]["id"], customer_id)

    def test_late_capture_after_customer_anonymization_is_flagged_for_review(self):
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,phone_key,password_hash,role,status)
                VALUES ('Late Payer','late@example.test','9876543223','919876543223','x','customer','approved')
            """).lastrowid
        booking_id = self.add_booking(None, customer_id, "Completed")
        with database.connect() as db:
            db.execute("UPDATE bookings SET price=150,status='Completed' WHERE id=?", (booking_id,))
            db.execute("""
                INSERT INTO payment_orders
                    (id,kind,user_id,booking_id,amount_paise,currency,razorpay_order_id,status,created_at)
                VALUES ('latecapture12345678901234','booking',?,?,15000,'INR','order_late123','failed',100)
            """, (customer_id, booking_id))
        deleted = self.client.delete(f"/sajilo-api/owner/customers/{customer_id}", headers=self.headers)
        self.assertEqual(deleted.status_code, 200, deleted.json)

        event = {
            "event": "payment.captured",
            "payload": {"payment": {"entity": {
                "id": "pay_late123", "order_id": "order_late123", "amount": 15000,
                "currency": "INR", "status": "captured",
            }}},
        }
        raw = json.dumps(event, separators=(",", ":")).encode()
        webhook_secret = "test-customer-delete-webhook-secret"
        signature = hmac.new(webhook_secret.encode(), raw, hashlib.sha256).hexdigest()
        with patch.dict(os.environ, {"RAZORPAY_WEBHOOK_SECRET": webhook_secret}):
            response = self.app.test_client().post(
                "/sajilo-api/payments/webhook", data=raw, content_type="application/json",
                headers={"X-Razorpay-Signature": signature},
            )
        self.assertEqual(response.status_code, 200, response.json)
        with database.connect() as db:
            booking = db.execute("SELECT payment_status FROM bookings WHERE id=?", (booking_id,)).fetchone()
            order = db.execute(
                "SELECT status,razorpay_payment_id FROM payment_orders WHERE booking_id=?", (booking_id,)
            ).fetchone()
        self.assertEqual(booking["payment_status"], "Unpaid")
        self.assertEqual((order["status"], order["razorpay_payment_id"]), ("paid_conflict", "pay_late123"))

    def test_only_admin_can_add_or_delete_customers(self):
        anonymous = self.app.test_client()
        csrf = anonymous.get("/sajilo-api/session").json["csrf"]
        headers = {"X-CSRF-Token": csrf}
        self.assertEqual(anonymous.post("/sajilo-api/owner/customers", json={}, headers=headers).status_code, 401)
        self.assertEqual(anonymous.delete("/sajilo-api/owner/customers/1", headers=headers).status_code, 401)
        provider = self.post().json
        provider_client = self.app.test_client()
        with provider_client.session_transaction() as session:
            session.update(uid=provider["id"], version=1, csrf="provider-csrf")
        self.assertEqual(provider_client.post("/sajilo-api/owner/customers", json={},
                                              headers={"X-CSRF-Token": "provider-csrf"}).status_code, 403)
        self.assertEqual(provider_client.delete("/sajilo-api/owner/customers/1",
                                                headers={"X-CSRF-Token": "provider-csrf"}).status_code, 403)

    def test_quote_booking_starts_unpriced_and_sends_approved_payment_link_by_opt_in(self):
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
            "scheduled_at": "2027-01-01T04:30:00Z", "latitude": 27.0594, "longitude": 88.4692,
        }
        with patch("server.marketplace.whatsapp.send_update") as send_update:
            response = customer.post("/sajilo-api/bookings", json=payload, headers={"X-CSRF-Token": "customer-csrf"})
        self.assertEqual(response.status_code, 201, response.json)
        booking = response.json
        self.assertEqual(booking["whatsapp_phone"], "919123456789")
        self.assertTrue(booking["whatsapp_opt_in"])
        self.assertEqual(booking["status"], "Pending Quote")
        self.assertIsNone(booking["price"])
        self.assertFalse(booking["price_set"])
        send_update.assert_called_once()
        recipient, receipt = send_update.call_args.args
        self.assertEqual(recipient, "919123456789")
        self.assertIn("booking request mil gayi hai", receipt)
        self.assertIn("Plumbing", receipt)
        self.assertIn("payment nahi karna hai", receipt)
        self.assertIn("SJL-", receipt)

        blocked_order = customer.post(
            f"/sajilo-api/payments/bookings/{booking['id']}/order",
            json={}, headers={"X-CSRF-Token": "customer-csrf"},
        )
        self.assertEqual(blocked_order.status_code, 409)
        blocked_approval = self.client.patch(
            f"/sajilo-api/owner/bookings/{booking['id']}",
            json={"status": "Approved", "provider_id": provider["id"], "price": 750},
            headers=self.headers,
        )
        self.assertEqual(blocked_approval.status_code, 409)

        def create_link(_method, path, payload):
            self.assertEqual(path, "payment_links")
            ref = payload["reference_id"]
            return {
                "id": "plink_" + ref, "short_url": "https://rzp.io/i/" + ref,
                "amount": payload["amount"], "currency": "INR", "status": "created",
                "reference_id": ref,
            }

        with patch("server.payments._gateway_request", side_effect=create_link), \
                patch("server.marketplace.whatsapp.send_update") as send_update:
            approved = self.client.post(
                f"/sajilo-api/owner/bookings/{booking['id']}/quote",
                json={"price": 750, "provider_id": provider["id"]},
                headers=self.headers,
            )
        self.assertEqual(approved.status_code, 201, approved.json)
        self.assertEqual(approved.json["status"], "Approved")
        self.assertEqual(approved.json["price"], 750)
        self.assertTrue(approved.json["payment_link_url"].startswith("https://rzp.io/i/"))
        self.assertTrue(approved.json["whatsapp_queued"])
        send_update.assert_called_once()
        recipient, message = send_update.call_args.args
        self.assertEqual(recipient, "919123456789")
        self.assertIn("final quote approve kiya hai", message)
        self.assertIn("₹750.00", message)
        self.assertIn(approved.json["payment_link_url"], message)
        self.assertIn("Plumbing", message)
        self.assertIn(provider["name"], message)
        self.assertIn("SJL-", message)
        duplicate_order = customer.post(
            f"/sajilo-api/payments/bookings/{booking['id']}/order",
            json={}, headers={"X-CSRF-Token": "customer-csrf"},
        )
        self.assertEqual(duplicate_order.status_code, 409)

        provider_client = self.app.test_client()
        with provider_client.session_transaction() as session:
            session.update(uid=provider["id"], version=1, csrf="provider-csrf")
        provider_booking = provider_client.get("/sajilo-api/bookings").json[0]
        self.assertNotIn("whatsapp_phone", provider_booking)
        self.assertNotIn("whatsapp_opt_in", provider_booking)
        self.assertNotIn("payment_link_url", provider_booking)

        payload["whatsapp_opt_in"] = False
        payload["whatsapp_phone"] = ""
        payload["scheduled_at"] = "2027-01-02T04:30:00Z"
        with patch("server.marketplace.whatsapp.send_update") as send_update:
            no_opt_in = customer.post(
                "/sajilo-api/bookings", json=payload, headers={"X-CSRF-Token": "customer-csrf"}
            )
        send_update.assert_not_called()
        self.assertEqual(no_opt_in.status_code, 201)
        self.assertEqual(no_opt_in.json["status"], "Pending Quote")
        self.assertFalse(no_opt_in.json["whatsapp_opt_in"])
        self.assertIsNone(no_opt_in.json["whatsapp_phone"])
        with patch("server.payments._gateway_request", side_effect=create_link), \
                patch("server.marketplace.whatsapp.send_update") as send_update:
            approved_without_opt_in = self.client.post(
                f"/sajilo-api/owner/bookings/{no_opt_in.json['id']}/quote",
                json={"price": 900, "provider_id": provider["id"]},
                headers=self.headers,
            )
        self.assertEqual(approved_without_opt_in.status_code, 201, approved_without_opt_in.json)
        self.assertTrue(approved_without_opt_in.json["payment_link_url"].startswith("https://rzp.io/i/"))
        self.assertFalse(approved_without_opt_in.json["whatsapp_queued"])
        send_update.assert_not_called()

    def test_invalid_razorpay_quote_link_does_not_approve_or_set_a_price(self):
        provider = self.post().json
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,password_hash,role,status)
                VALUES ('Quote Customer','quote@example.test','9876543212','x','customer','approved')
            """).lastrowid
        booking_id = self.add_booking(None, customer_id, "Pending Quote")
        bad_link = {
            "id": "plink_wrongamount", "short_url": "https://rzp.io/i/wrongamount",
            "amount": 49900, "currency": "INR", "status": "created",
        }
        with patch("server.payments._gateway_request", side_effect=[bad_link, {}]) as gateway:
            response = self.client.post(
                f"/sajilo-api/owner/bookings/{booking_id}/quote",
                json={"price": 500, "provider_id": provider["id"]},
                headers=self.headers,
            )
        self.assertEqual(response.status_code, 502, response.json)
        self.assertEqual(gateway.call_count, 2)
        self.assertEqual(gateway.call_args_list[1].args[:2],
                         ("POST", "payment_links/plink_wrongamount/cancel"))
        with database.connect() as db:
            booking = db.execute("SELECT status,price FROM bookings WHERE id=?", (booking_id,)).fetchone()
            link_status = db.execute(
                "SELECT status FROM booking_payment_links WHERE booking_id=?", (booking_id,)
            ).fetchone()[0]
        self.assertEqual((booking["status"], booking["price"], link_status),
                         ("Pending Quote", None, "failed"))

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
                patch("server.whatsapp.update_template_ready", return_value=True), \
                patch("server.whatsapp._connector_request") as connector:
            connector.return_value = {"messages": [{"id": "wamid.admin-template-test"}]}
            whatsapp.send_update("919876543210", "Booking approved.")
        sent = connector.call_args.kwargs["body"]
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
        self.assertEqual(guest.get("/sajilo-api/categories/1/image").status_code, 401)
        img = self.client.get("/sajilo-api/categories/1/image")
        self.assertEqual((img.status_code, img.mimetype, img.data), (200, "image/png", png))
        self.assertEqual(guest.put(url, data=png).status_code, 403)
        self.assertEqual(self.client.put(url, data=png, headers=self.headers).json["image_version"], 2)
        self.assertEqual(self.client.delete(url, headers=self.headers).json["image_version"], None)
        self.assertEqual(self.client.get("/sajilo-api/categories/1/image").status_code, 404)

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
        listed = self.client.get("/sajilo-api/providers").json[0]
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
        listed = self.client.get("/sajilo-api/providers").json[0]
        self.assertEqual(len(listed["work_photos"]), 6)
        guest = self.app.test_client()
        self.assertEqual(guest.get(f"/sajilo-api/photos/{listed['profile_photo']}").status_code, 401)
        self.assertEqual(worker.get(f"/sajilo-api/photos/{listed['profile_photo']}").data, png)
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

    def make_customer_client(self, email="payer@example.test"):
        with database.connect() as db:
            customer_id = db.execute("""
                INSERT INTO users(name,email,mobile,password_hash,role,status)
                VALUES ('Payment Customer',?,'9876543211','x','customer','approved')
            """, (email,)).lastrowid
        client = self.app.test_client()
        with client.session_transaction() as session:
            session.update(uid=customer_id, version=1, csrf="payment-csrf")
        return client

    def test_booking_checkout_uses_server_price_and_marks_only_verified_capture_paid(self):
        provider = self.post().json
        customer = self.make_customer_client()
        with customer.session_transaction() as session:
            customer_id = session["uid"]
        booking_id = self.add_booking(provider["id"], customer_id)
        with database.connect() as db:
            db.execute("UPDATE bookings SET customer_id=?,provider_id=?,price=799.99,status='Approved' WHERE id=?",
                       (customer_id, provider["id"], booking_id))

        with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "rzp_test_id", "RAZORPAY_KEY_SECRET": "fake-test-secret"}), \
                patch("server.payments._gateway_request", return_value={
                    "id": "order_test123", "amount": 79999, "currency": "INR",
                }) as gateway:
            order_response = customer.post(
                f"/sajilo-api/payments/bookings/{booking_id}/order",
                json={"amount": 1},
                headers={"X-CSRF-Token": "payment-csrf"},
            )
            self.assertEqual(order_response.status_code, 200, order_response.json)
            order = order_response.json
            self.assertEqual((order["amount"], order["currency"]), (79999, "INR"))
            self.assertEqual(order["key_id"], "rzp_test_id")
            self.assertNotIn("key_secret", order)
            gateway.assert_called_once()
            self.assertEqual(gateway.call_args.args[1], "orders")

            payment_id = "pay_test123"
            signature = hmac.new(
                b"fake-test-secret",
                f"order_test123|{payment_id}".encode(),
                hashlib.sha256,
            ).hexdigest()
            with patch("server.payments._gateway_request", return_value={
                "id": payment_id, "order_id": "order_test123", "amount": 79999,
                "currency": "INR", "status": "captured",
            }) as payment_lookup:
                verified = customer.post("/sajilo-api/payments/verify", json={
                    "payment_ref": order["payment_ref"],
                    "razorpay_order_id": "order_test123",
                    "razorpay_payment_id": payment_id,
                    "razorpay_signature": signature,
                }, headers={"X-CSRF-Token": "payment-csrf"})

        self.assertEqual(verified.status_code, 200, verified.json)
        payment_lookup.assert_called_once()
        with database.connect() as db:
            booking = db.execute(
                "SELECT payment_status,payment_method,price FROM bookings WHERE id=?", (booking_id,)
            ).fetchone()
            transaction = db.execute(
                "SELECT status,amount_paise,razorpay_payment_id FROM payment_orders WHERE id=?",
                (order["payment_ref"],),
            ).fetchone()
        self.assertEqual((booking["payment_status"], booking["payment_method"]), ("Paid", "Razorpay"))
        self.assertEqual(booking["price"], 799.99)
        self.assertEqual((transaction["status"], transaction["amount_paise"], transaction["razorpay_payment_id"]),
                         ("paid", 79999, payment_id))

    def test_zero_price_booking_rejects_online_payment_before_gateway_order(self):
        provider = self.post().json
        customer = self.make_customer_client("zero-price@example.test")
        with customer.session_transaction() as session:
            customer_id = session["uid"]
        booking_id = self.add_booking(provider["id"], customer_id, booking_status="Accepted")
        with database.connect() as db:
            db.execute("UPDATE bookings SET price=0 WHERE id=?", (booking_id,))

        with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "rzp_test_id", "RAZORPAY_KEY_SECRET": "fake-test-secret"}), \
                patch("server.payments._gateway_request") as gateway:
            response = customer.post(
                f"/sajilo-api/payments/bookings/{booking_id}/order",
                json={}, headers={"X-CSRF-Token": "payment-csrf"},
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("₹0 price", response.json["error"])
        gateway.assert_not_called()
        with database.connect() as db:
            orders = db.execute(
                "SELECT COUNT(*) FROM payment_orders WHERE booking_id=?", (booking_id,)
            ).fetchone()[0]
        self.assertEqual(orders, 0)

    def test_invalid_payment_signature_never_marks_booking_paid(self):
        provider = self.post().json
        customer = self.make_customer_client("invalid-payer@example.test")
        with customer.session_transaction() as session:
            customer_id = session["uid"]
        booking_id = self.add_booking(provider["id"], customer_id)
        with database.connect() as db:
            db.execute("UPDATE bookings SET price=250,status='Approved' WHERE id=?", (booking_id,))
        with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "rzp_test_id", "RAZORPAY_KEY_SECRET": "fake-test-secret"}), \
                patch("server.payments._gateway_request", return_value={
                    "id": "order_bad123", "amount": 25000, "currency": "INR",
                }):
            order = customer.post(
                f"/sajilo-api/payments/bookings/{booking_id}/order",
                json={}, headers={"X-CSRF-Token": "payment-csrf"},
            ).json
            with patch("server.payments._gateway_request") as payment_lookup:
                response = customer.post("/sajilo-api/payments/verify", json={
                    "payment_ref": order["payment_ref"],
                    "razorpay_order_id": order["order_id"],
                    "razorpay_payment_id": "pay_bad123",
                    "razorpay_signature": "0" * 64,
                }, headers={"X-CSRF-Token": "payment-csrf"})
        self.assertEqual(response.status_code, 400)
        payment_lookup.assert_not_called()
        with database.connect() as db:
            booking = db.execute("SELECT payment_status FROM bookings WHERE id=?", (booking_id,)).fetchone()
        self.assertEqual(booking["payment_status"], "Unpaid")

    def test_changed_booking_price_uses_new_order_and_quarantines_late_old_capture(self):
        provider = self.post().json
        customer = self.make_customer_client("changed-price@example.test")
        with customer.session_transaction() as session:
            customer_id = session["uid"]
        booking_id = self.add_booking(provider["id"], customer_id)
        with database.connect() as db:
            db.execute("UPDATE bookings SET price=250,status='Approved' WHERE id=?", (booking_id,))
        with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "rzp_test_id", "RAZORPAY_KEY_SECRET": "fake-test-secret"}), \
                patch("server.payments._gateway_request", side_effect=[
                    {"id": "order_old123", "amount": 25000, "currency": "INR"},
                    {"id": "order_new123", "amount": 30000, "currency": "INR"},
                ]) as gateway:
            old_order = customer.post(
                f"/sajilo-api/payments/bookings/{booking_id}/order",
                json={}, headers={"X-CSRF-Token": "payment-csrf"},
            ).json
            with database.connect() as db:
                db.execute("UPDATE bookings SET price=300 WHERE id=?", (booking_id,))
            new_order = customer.post(
                f"/sajilo-api/payments/bookings/{booking_id}/order",
                json={}, headers={"X-CSRF-Token": "payment-csrf"},
            ).json
            self.assertNotEqual(old_order["order_id"], new_order["order_id"])
            self.assertEqual((old_order["amount"], new_order["amount"]), (25000, 30000))
            self.assertEqual(gateway.call_count, 2)
            payment_id = "pay_old123"
            signature = hmac.new(
                b"fake-test-secret",
                f"{old_order['order_id']}|{payment_id}".encode(),
                hashlib.sha256,
            ).hexdigest()
            with patch("server.payments._gateway_request", return_value={
                "id": payment_id, "order_id": old_order["order_id"], "amount": 25000,
                "currency": "INR", "status": "captured",
            }):
                response = customer.post("/sajilo-api/payments/verify", json={
                    "payment_ref": old_order["payment_ref"],
                    "razorpay_order_id": old_order["order_id"],
                    "razorpay_payment_id": payment_id,
                    "razorpay_signature": signature,
                }, headers={"X-CSRF-Token": "payment-csrf"})
        self.assertEqual(response.status_code, 409)
        with database.connect() as db:
            booking = db.execute("SELECT payment_status FROM bookings WHERE id=?", (booking_id,)).fetchone()
            status = db.execute(
                "SELECT status FROM payment_orders WHERE id=?", (old_order["payment_ref"],)
            ).fetchone()[0]
        self.assertEqual(booking["payment_status"], "Unpaid")
        self.assertEqual(status, "paid_conflict")

    def test_provider_membership_payment_activates_only_after_verified_capture(self):
        provider = self.post().json
        with database.connect() as db:
            db.execute("INSERT INTO settings(key,value) VALUES ('membership_monthly_fee','199')")
        worker = self.app.test_client()
        with worker.session_transaction() as session:
            session.update(uid=provider["id"], version=1, csrf="provider-payment-csrf")

        with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "rzp_test_id", "RAZORPAY_KEY_SECRET": "fake-test-secret"}), \
                patch("server.payments._gateway_request", return_value={
                    "id": "order_member123", "amount": 19900, "currency": "INR",
                }):
            order_response = worker.post(
                "/sajilo-api/payments/membership/order",
                json={"plan": "monthly"},
                headers={"X-CSRF-Token": "provider-payment-csrf"},
            )
            self.assertEqual(order_response.status_code, 200, order_response.json)
            order = order_response.json
            payment_id = "pay_member123"
            signature = hmac.new(
                b"fake-test-secret",
                f"order_member123|{payment_id}".encode(),
                hashlib.sha256,
            ).hexdigest()
            with patch("server.payments._gateway_request", return_value={
                "id": payment_id, "order_id": "order_member123", "amount": 19900,
                "currency": "INR", "status": "captured",
            }):
                verified = worker.post("/sajilo-api/payments/verify", json={
                    "payment_ref": order["payment_ref"],
                    "razorpay_order_id": "order_member123",
                    "razorpay_payment_id": payment_id,
                    "razorpay_signature": signature,
                }, headers={"X-CSRF-Token": "provider-payment-csrf"})
        self.assertEqual(verified.status_code, 200, verified.json)
        with database.connect() as db:
            membership = db.execute(
                "SELECT amount,method,plan FROM provider_memberships WHERE user_id=?", (provider["id"],)
            ).fetchone()
        self.assertEqual((membership["amount"], membership["method"], membership["plan"]),
                         (199.0, "Razorpay", "monthly"))

    def test_signed_razorpay_webhook_is_csrf_exempt_and_idempotent(self):
        provider = self.post().json
        customer = self.make_customer_client("webhook-payer@example.test")
        with customer.session_transaction() as session:
            customer_id = session["uid"]
        booking_id = self.add_booking(provider["id"], customer_id)
        with database.connect() as db:
            db.execute("UPDATE bookings SET price=350,status='Approved' WHERE id=?", (booking_id,))
        with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "rzp_test_id", "RAZORPAY_KEY_SECRET": "fake-test-secret"}), \
                patch("server.payments._gateway_request", return_value={
                    "id": "order_hook123", "amount": 35000, "currency": "INR",
                }):
            order = customer.post(
                f"/sajilo-api/payments/bookings/{booking_id}/order",
                json={}, headers={"X-CSRF-Token": "payment-csrf"},
            ).json
        raw = json.dumps({
            "event": "payment.captured",
            "payload": {"payment": {"entity": {
                "id": "pay_hook123", "order_id": order["order_id"],
                "amount": 35000, "currency": "INR", "status": "captured",
            }}},
        }, separators=(",", ":")).encode()
        webhook_secret = "razorpay-hook-secret"
        signature = hmac.new(webhook_secret.encode(), raw, hashlib.sha256).hexdigest()
        with patch.dict(os.environ, {"RAZORPAY_WEBHOOK_SECRET": webhook_secret}):
            bad = self.app.test_client().post(
                "/sajilo-api/payments/webhook", data=raw,
                content_type="application/json", headers={"X-Razorpay-Signature": "0" * 64},
            )
            client = self.app.test_client()
            first = client.post(
                "/sajilo-api/payments/webhook", data=raw, content_type="application/json",
                headers={"X-Razorpay-Signature": signature},
            )
            duplicate = client.post(
                "/sajilo-api/payments/webhook", data=raw, content_type="application/json",
                headers={"X-Razorpay-Signature": signature},
            )
        self.assertEqual(bad.status_code, 403)
        self.assertEqual((first.status_code, duplicate.status_code), (200, 200))
        with database.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM provider_memberships").fetchone()[0], 0)
            booking = db.execute(
                "SELECT payment_status,payment_method FROM bookings WHERE id=?", (booking_id,)
            ).fetchone()
            membership_count = db.execute(
                "SELECT COUNT(*) FROM payment_orders WHERE razorpay_payment_id='pay_hook123' AND status='paid'"
            ).fetchone()[0]
        self.assertEqual((booking["payment_status"], booking["payment_method"]), ("Paid", "Razorpay"))
        self.assertEqual(membership_count, 1)

    def test_signed_payment_link_webhook_verifies_quote_amount_and_is_idempotent(self):
        provider = self.post().json
        customer = self.make_customer_client("quote-webhook@example.test")
        with customer.session_transaction() as session:
            customer_id = session["uid"]
        booking_id = self.add_booking(provider["id"], customer_id)
        with database.connect() as db:
            db.execute("UPDATE bookings SET price=350,status='Approved' WHERE id=?", (booking_id,))
            db.execute("""
                INSERT INTO booking_payment_links
                    (id,booking_id,amount_paise,razorpay_payment_link_id,short_url,status,created_at)
                VALUES ('quote-link-ref-000000000001',?,35000,'plink_quotehook1',
                        'https://rzp.io/i/quotehook','created',?)
            """, (booking_id, int(time.time())))
        event = {
            "event": "payment_link.paid",
            "payload": {
                "payment_link": {"entity": {
                    "id": "plink_quotehook1", "amount": 35000, "amount_paid": 35000,
                    "currency": "INR", "status": "paid",
                }},
                "payment": {"entity": {
                    "id": "pay_quotehook1", "amount": 35000, "currency": "INR",
                    "status": "captured",
                }},
            },
        }
        raw = json.dumps(event, separators=(",", ":")).encode()
        secret = "quote-payment-link-hook-secret"
        signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        with patch.dict(os.environ, {"RAZORPAY_WEBHOOK_SECRET": secret}):
            client = self.app.test_client()
            first = client.post("/sajilo-api/payments/webhook", data=raw, content_type="application/json",
                                headers={"X-Razorpay-Signature": signature})
            duplicate = client.post("/sajilo-api/payments/webhook", data=raw, content_type="application/json",
                                    headers={"X-Razorpay-Signature": signature})
        self.assertEqual((first.status_code, duplicate.status_code), (200, 200))
        self.assertEqual(first.json["result"]["status"], "paid")
        with database.connect() as db:
            booking = db.execute("SELECT payment_status,payment_method,cash_paid_paise FROM bookings WHERE id=?",
                                 (booking_id,)).fetchone()
            link = db.execute("SELECT status,razorpay_payment_id FROM booking_payment_links WHERE booking_id=?",
                              (booking_id,)).fetchone()
        self.assertEqual((booking["payment_status"], booking["payment_method"], booking["cash_paid_paise"]),
                         ("Paid", "Razorpay", 35000))
        self.assertEqual((link["status"], link["razorpay_payment_id"]), ("paid", "pay_quotehook1"))
        history = self.client.get("/sajilo-api/owner/payments").json
        self.assertTrue(any(row["checkout_type"] == "payment_link"
                            and row["booking_reference"] == f"SJL-{booking_id:05d}"
                            and row["status"] == "paid" for row in history))

        conflict_booking = self.add_booking(provider["id"], customer_id)
        with database.connect() as db:
            db.execute("UPDATE bookings SET price=350,status='Approved' WHERE id=?", (conflict_booking,))
            db.execute("""
                INSERT INTO booking_payment_links
                    (id,booking_id,amount_paise,razorpay_payment_link_id,status,created_at)
                VALUES ('quote-link-ref-000000000002',?,35000,'plink_quotehook2','created',?)
            """, (conflict_booking, int(time.time())))
        bad_event = {
            "event": "payment_link.paid",
            "payload": {"payment_link": {"entity": {
                "id": "plink_quotehook2", "amount": 35000, "amount_paid": 34000,
                "currency": "INR", "status": "paid",
            }}},
        }
        bad_raw = json.dumps(bad_event, separators=(",", ":")).encode()
        bad_signature = hmac.new(secret.encode(), bad_raw, hashlib.sha256).hexdigest()
        with patch.dict(os.environ, {"RAZORPAY_WEBHOOK_SECRET": secret}):
            mismatch = self.app.test_client().post(
                "/sajilo-api/payments/webhook", data=bad_raw, content_type="application/json",
                headers={"X-Razorpay-Signature": bad_signature},
            )
        self.assertEqual(mismatch.status_code, 200, mismatch.json)
        self.assertEqual(mismatch.json["result"]["status"], "paid_conflict")
        with database.connect() as db:
            status = db.execute("SELECT payment_status FROM bookings WHERE id=?", (conflict_booking,)).fetchone()[0]
            link_status = db.execute("SELECT status FROM booking_payment_links WHERE booking_id=?",
                                     (conflict_booking,)).fetchone()[0]
        self.assertEqual((status, link_status), ("Unpaid", "paid_conflict"))

    def test_owner_payment_history_is_admin_only(self):
        provider = self.post().json
        customer = self.make_customer_client("ledger-payer@example.test")
        with customer.session_transaction() as session:
            customer_id = session["uid"]
        booking_id = self.add_booking(provider["id"], customer_id)
        with database.connect() as db:
            db.execute("""
                INSERT INTO payment_orders
                    (id,kind,user_id,booking_id,amount_paise,currency,razorpay_order_id,
                     razorpay_payment_id,status,created_at,paid_at)
                VALUES ('ledger12345678901234567890','booking',?,?,25000,'INR','order_ledger123',
                        'pay_ledger123','paid',100,200)
            """, (customer_id, booking_id))
        response = self.client.get("/sajilo-api/owner/payments")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json[0]["payer_name"], "Payment Customer")
        self.assertEqual(response.json[0]["booking_reference"], f"SJL-{booking_id:05d}")
        self.assertEqual(response.json[0]["amount_paise"], 25000)
        self.assertEqual(self.app.test_client().get("/sajilo-api/owner/payments").status_code, 401)
        self.assertEqual(customer.get("/sajilo-api/owner/payments").status_code, 403)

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