"""Referral/credit money tests. Fresh PostgreSQL schemas and mocked gateways only."""
import hashlib
import hmac
import json
import os
import sys
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_owner_provider as fixtures
from server import database, credits
from server.referrals import paise


class ReferralTests(unittest.TestCase):
    setUp = fixtures.OwnerProviderTests.setUp
    drop_schema = staticmethod(fixtures.OwnerProviderTests.drop_schema)
    def post(self, **changes):
        return fixtures.OwnerProviderTests.post(self, email=uuid.uuid4().hex + "@example.test",
            mobile="99" + str(uuid.uuid4().int % 100000000).zfill(8), **changes)

    def add_booking(self, provider_id, customer_id, booking_status="Approved"):
        bid = fixtures.OwnerProviderTests.add_booking(self, provider_id, customer_id, booking_status)
        with database.connect() as db:
            db.execute("UPDATE bookings SET price=500 WHERE id=?", (bid,))
        return bid

    RULES = dict(enabled=True, policy_ack=True, reward_paise=10000, milestone="completed_paid",
                 expiry_days=30, max_referrals=50, earning_cap_paise=1000000,
                 qualifying_min_paise=10000, redemption_min_paise=100,
                 redemption_max_paise=100000, redemption_percent=100,
                 terms="Test-only terms accepted by a synthetic customer. No real rewards.")

    def config(self, **changes):
        r = self.client.put("/sajilo-api/owner/referrals", json={**self.RULES, **changes}, headers=self.headers)
        self.assertEqual(r.status_code, 200, r.json)
        return r.json

    def session(self, uid):
        client = self.app.test_client()
        with client.session_transaction() as s:
            s.update(uid=uid, version=1, csrf="test-csrf")
        return client

    def account(self):
        key = uuid.uuid4().hex[:12]
        mobile = "97" + str(uuid.uuid4().int % 100000000).zfill(8)
        with database.connect() as db:
            uid = db.execute("""INSERT INTO users(name,email,mobile,phone_key,password_hash,role,status)
                VALUES (?,?,?,?,'x','customer','approved')""",
                (key, key + "@example.test", mobile, "91" + mobile)).lastrowid
        return uid, self.session(uid)

    def invite(self, referrer):
        r = referrer.post("/sajilo-api/referrals/code", json={}, headers=self.headers)
        self.assertEqual(r.status_code, 200, r.json)
        return r.json["code"]

    def join(self, code, **changes):
        client = self.app.test_client()
        info = client.get("/sajilo-api/referrals/signup?code=" + code).json
        csrf = client.get("/sajilo-api/session").json["csrf"]
        mobile = "98" + str(uuid.uuid4().int % 100000000).zfill(8)
        data = dict(name="Referral test friend", email=uuid.uuid4().hex + "@example.test",
                    mobile=mobile, password="SyntheticCustomerOnly123!", role="customer",
                    referral_code=code, referral_program_id=info["program_id"], referral_consent=True)
        r = client.post("/sajilo-api/auth/register", json={**data, **changes}, headers={"X-CSRF-Token": csrf})
        if r.status_code == 201:
            with client.session_transaction() as session:
                session["csrf"] = "test-csrf"
        return r, client, data

    @staticmethod
    def gateway(method, path, payload=None):
        assert method == "POST" and path == "orders", "No real gateway calls allowed"
        return dict(id="order_" + uuid.uuid4().hex, amount=payload["amount"], currency="INR")

    def order(self, client, bid, use=True):
        with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "test_key", "RAZORPAY_KEY_SECRET": "test_secret"}), \
                patch("server.payments._gateway_request", side_effect=self.gateway):
            return client.post(f"/sajilo-api/payments/bookings/{bid}/order",
                               json={"use_credits": use, "amount": 1, "credit_paise": 999999999}, headers=self.headers)

    def capture(self, client, order, payment=None):
        pid = payment or "pay_" + uuid.uuid4().hex
        signature = hmac.new(b"test_secret", (order["order_id"] + "|" + pid).encode(), hashlib.sha256).hexdigest()
        data = dict(payment_ref=order["payment_ref"], razorpay_order_id=order["order_id"],
                    razorpay_payment_id=pid, razorpay_signature=signature)
        remote = dict(id=pid, order_id=order["order_id"], amount=order["amount"], currency="INR", status="captured")
        with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "test_key", "RAZORPAY_KEY_SECRET": "test_secret"}), \
                patch("server.payments._gateway_request", return_value=remote):
            response = client.post("/sajilo-api/payments/verify", json=data, headers=self.headers)
        return response, pid, data

    def event(self, event):
        raw = json.dumps(event, separators=(",", ":")).encode()
        signature = hmac.new(b"test_webhook", raw, hashlib.sha256).hexdigest()
        with patch.dict(os.environ, {"RAZORPAY_WEBHOOK_SECRET": "test_webhook"}):
            return self.app.test_client().post("/sajilo-api/payments/webhook", data=raw,
                content_type="application/json", headers={"X-Razorpay-Signature": signature})

    def refund(self, pid, amount, rid=None):
        return self.event(dict(event="refund.processed", payload={"refund": {"entity": dict(
            id=rid or "rfnd_" + uuid.uuid4().hex, payment_id=pid, amount=amount, status="processed")}}))

    def reward(self, referrer, online=False):
        code = self.invite(referrer)
        result, friend, _data = self.join(code)
        self.assertEqual(result.status_code, 201, result.json)
        uid = result.json["user"]["id"]
        pid = self.post().json["id"]
        bid = self.add_booking(pid, uid, "Approved")
        if online:
            order = self.order(friend, bid, False).json
            response, payment, _ = self.capture(friend, order)
            self.assertEqual(response.status_code, 200, response.json)
        else:
            order, payment = None, None
            response = self.client.post(f"/sajilo-api/owner/bookings/{bid}/payment",
                json={"status": "Paid", "method": "Cash"}, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.json)
        with patch("server.owner.notify_customer"):
            done = self.client.patch(f"/sajilo-api/owner/bookings/{bid}", json={"status": "Completed"}, headers=self.headers)
        self.assertEqual(done.status_code, 200, done.json)
        return bid, friend, order, payment

    def own_booking(self, uid, price):
        bid = self.add_booking(self.post().json["id"], uid, "Approved")
        with database.connect() as db:
            db.execute("UPDATE bookings SET price=? WHERE id=?", (price, bid))
        return bid

    def test_inactive_initially_configuration_validation_and_private_access(self):
        uid, user = self.account()
        r = user.get("/sajilo-api/referrals")
        self.assertFalse(r.json["enabled"])
        self.assertIsNone(r.json["config"])
        code = self.invite(user)
        self.assertEqual(code, self.invite(user))
        self.assertEqual(self.join(code)[0].status_code, 409)
        self.assertEqual(self.app.test_client().get("/sajilo-api/referrals").status_code, 401)
        self.assertEqual(user.get("/sajilo-api/owner/referrals").status_code, 403)
        for changes in (dict(reward_paise=True), dict(expiry_days=0), dict(redemption_percent=101),
                        dict(earning_cap_paise=1), dict(terms="short"), dict(policy_ack=False)):
            r = self.client.put("/sajilo-api/owner/referrals", json={**self.RULES, **changes}, headers=self.headers)
            self.assertEqual(r.status_code, 400, r.json)
        self.assertFalse(user.get("/sajilo-api/referrals").json["enabled"])

    def test_signup_wall_consent_version_and_repeated_identity_after_anonymization(self):
        self.config()
        uid, user = self.account()
        code = self.invite(user)
        visitor = self.app.test_client()
        self.assertEqual(visitor.get("/r/" + code).headers["Location"], "/signup")
        info = visitor.get("/sajilo-api/referrals/signup").json
        self.assertEqual(info["code"], code)
        self.assertNotIn("name", info)
        self.assertEqual(visitor.get("/services").headers["Location"], "/login")
        self.assertEqual(self.join(code, referral_consent=False)[0].status_code, 400)
        self.assertEqual(self.join(code, referral_program_id="old")[0].status_code, 409)
        self.assertIn(self.join(code, mobile=user.get("/sajilo-api/session").json["user"]["mobile"])[0].status_code, (400, 409))
        r, friend, data = self.join(code)
        self.assertEqual(r.status_code, 201, r.json)
        fid = r.json["user"]["id"]
        self.assertEqual(len(user.get("/sajilo-api/referrals").json["invitations"]), 1)
        self.assertEqual(friend.get("/sajilo-api/referrals").json["invitations"], [])
        self.assertEqual(self.client.delete(f"/sajilo-api/owner/customers/{fid}", headers=self.headers).status_code, 200)
        self.assertEqual(self.join(code, mobile=data["mobile"], email=data["email"])[0].status_code, 409)

    def test_reward_once_at_milestone_private_ledger_and_append_only(self):
        self.config()
        uid, user = self.account()
        bid, friend, _o, _p = self.reward(user)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 10000)
        with database.connect() as db:
            from server.referrals import process_event
            db.execute("BEGIN IMMEDIATE")
            process_event(db, bid)
            process_event(db, bid)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM credit_grants").fetchone()[0], 1)
        info = user.get("/sajilo-api/referrals").json
        self.assertEqual(len(info["ledger"]), 1)
        self.assertIsNotNone(info["ledger"][0]["expires_at"])
        self.assertEqual(info["ledger"][0]["booking_reference"], "")
        cursor = info["ledger"][0]["id"]
        self.assertEqual(friend.get("/sajilo-api/referrals/ledger?before=" + cursor).status_code, 404)
        with self.assertRaises(Exception):
            with database.connect() as db:
                db.execute("UPDATE credit_entries SET amount_paise=999")
        with self.assertRaises(Exception):
            with database.connect() as db:
                db.execute("DELETE FROM credit_grants")
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 10000)

    def test_snapshotted_pending_terms_survive_pause_and_changes_no_historical_awards(self):
        self.config(milestone="completed")
        uid, user = self.account()
        code = self.invite(user)
        r, friend, _ = self.join(code)
        fid = r.json["user"]["id"]
        bid = self.add_booking(self.post().json["id"], fid, "Approved")
        self.config(reward_paise=50000)
        self.client.put("/sajilo-api/owner/referrals", json={"enabled": False}, headers=self.headers)
        with patch("server.owner.notify_customer"):
            r = self.client.patch(f"/sajilo-api/owner/bookings/{bid}", json={"status": "Completed"}, headers=self.headers)
        self.assertEqual(r.status_code, 200, r.json)
        info = user.get("/sajilo-api/referrals").json
        self.assertFalse(info["enabled"])
        self.assertEqual(info["balance_paise"], 10000)
        self.assertEqual(info["invitations"][0]["reward_paise"], 10000)
        self.assertEqual(self.join(code)[0].status_code, 409)
        other, _ = self.account()
        historical = self.add_booking(None, other, "Completed")
        with database.connect() as db:
            from server.referrals import process_event
            db.execute("BEGIN IMMEDIATE")
            process_event(db, historical)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM credit_grants").fetchone()[0], 1)

    def test_rounding_mixed_payment_reuse_signed_verification_and_owner_records(self):
        self.config()
        uid, user = self.account()
        self.reward(user)
        self.assertEqual(paise("10.005"), 1001)
        bid = self.own_booking(uid, 150.005)
        quote = user.get(f"/sajilo-api/payments/bookings/{bid}/quote?use_credits=true").json
        self.assertEqual((quote["gross_paise"], quote["credit_paise"], quote["cash_paise"]), (15001, 10000, 5001))
        order = self.order(user, bid).json
        self.assertEqual((order["gross_paise"], order["credit_paise"], order["amount"]), (15001, 10000, 5001))
        with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "test_key", "RAZORPAY_KEY_SECRET": "test_secret"}), \
                patch("server.payments._gateway_request", side_effect=AssertionError("Retry must reuse order")):
            reused = user.post(f"/sajilo-api/payments/bookings/{bid}/order", json={"use_credits": True}, headers=self.headers)
        self.assertEqual(reused.json["order_id"], order["order_id"])
        self.assertEqual(self.client.patch(f"/sajilo-api/owner/bookings/{bid}", json={"price": 90}, headers=self.headers).status_code, 409)
        bad = dict(payment_ref=order["payment_ref"], razorpay_order_id=order["order_id"],
                   razorpay_payment_id="pay_bad", razorpay_signature="0" * 64)
        with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "test_key", "RAZORPAY_KEY_SECRET": "test_secret"}):
            self.assertEqual(user.post("/sajilo-api/payments/verify", json=bad, headers=self.headers).status_code, 400)
        r, payment, data = self.capture(user, order)
        self.assertEqual(r.status_code, 200, r.json)
        self.assertEqual(self.capture(user, order, payment)[0].status_code, 200)
        booking = next(b for b in user.get("/sajilo-api/bookings").json if b["id"] == bid)
        self.assertEqual((booking["cash_paid_paise"], booking["credit_paid_paise"], booking["payment_method"]), (5001, 10000, "Razorpay"))
        owner = next(p for p in self.client.get("/sajilo-api/owner/payments").json if p["id"] == order["payment_ref"])
        self.assertEqual((owner["gross_paise"], owner["credit_paise"], owner["amount_paise"]), (15001, 10000, 5001))

    def test_zero_cash_no_gateway_restore_original_expiry_and_no_reopen(self):
        self.config()
        uid, user = self.account()
        self.reward(user)
        bid = self.own_booking(uid, 100)
        with patch("server.payments._credentials", side_effect=AssertionError("No credentials for zero cash")), \
                patch("server.payments._gateway_request", side_effect=AssertionError("No zero gateway order")):
            r = user.post(f"/sajilo-api/payments/bookings/{bid}/order", json={"use_credits": True}, headers=self.headers)
        self.assertTrue(r.json["zero_cash"])
        # Schema applications must preserve existing Credits-settled rows and audit facts.
        with database.connect() as db:
            db._conn.execute(database.SCHEMA_FILE.read_text())
        self.assertEqual(self.order(user, bid).status_code, 409)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 0)
        self.assertEqual(self.client.post(f"/sajilo-api/owner/bookings/{bid}/payment",
            json={"status": "Unpaid"}, headers=self.headers).status_code, 409)
        self.assertEqual(user.post(f"/sajilo-api/bookings/{bid}/cancel", json={}, headers=self.headers).status_code, 200)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 10000)
        self.assertEqual(self.client.patch(f"/sajilo-api/owner/bookings/{bid}", json={"status": "Pending"}, headers=self.headers).status_code, 409)
        with patch("server.credits.time.time", return_value=time.time() + 31 * 86400):
            with database.connect() as db:
                self.assertEqual(credits.balance(db, uid)[0], 0)

    def test_concurrent_spending_never_exceeds_balance(self):
        self.config()
        uid, user = self.account()
        self.reward(user)
        bookings = [self.own_booking(uid, 80), self.own_booking(uid, 80)]
        barrier = Barrier(2)
        def spend(bid):
            client = self.session(uid)
            barrier.wait()
            return client.post(f"/sajilo-api/payments/bookings/{bid}/order", json={"use_credits": True}, headers=self.headers)
        with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "test_key", "RAZORPAY_KEY_SECRET": "test_secret"}), \
                patch("server.payments._gateway_request", side_effect=self.gateway), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(spend, bookings))
        self.assertTrue(all(r.status_code == 200 for r in results), [r.json for r in results])
        self.assertEqual(sum(r.json["credit_paise"] for r in results), 10000)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 0)

    def test_failed_gateway_expired_hold_and_late_capture_do_not_double_spend(self):
        self.config()
        uid, user = self.account()
        self.reward(user)
        bid = self.own_booking(uid, 200)
        from server.security import APIError
        with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "test_key", "RAZORPAY_KEY_SECRET": "test_secret"}), \
                patch("server.payments._gateway_request", side_effect=APIError("Mock unavailable", 502)):
            r = user.post(f"/sajilo-api/payments/bookings/{bid}/order", json={"use_credits": True}, headers=self.headers)
        self.assertEqual(r.status_code, 502)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 10000)
        old = self.order(user, bid).json
        with database.connect() as db:
            db.execute("UPDATE payment_orders SET created_at=? WHERE id=?", (int(time.time()) - 901, old["payment_ref"]))
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 10000)
        fresh = self.order(user, bid).json
        self.assertNotEqual(old["order_id"], fresh["order_id"])
        late, _payment, _data = self.capture(user, old)
        self.assertEqual(late.status_code, 409, late.json)
        self.assertEqual(late.json["status"], "paid_conflict")
        self.assertEqual(self.capture(user, fresh)[0].status_code, 200)

    def test_cancel_releases_hold_and_captured_cash_needs_review(self):
        self.config()
        uid, user = self.account()
        self.reward(user)
        bid = self.own_booking(uid, 200)
        order = self.order(user, bid).json
        user.post(f"/sajilo-api/bookings/{bid}/cancel", json={}, headers=self.headers)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 10000)
        response = self.capture(user, order)[0]
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json["status"], "paid_conflict")
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 10000)

    def test_signed_refund_dedup_reverses_reward_and_recovers_spent_debt(self):
        self.config()
        uid, user = self.account()
        _qualifying, _friend, order, payment = self.reward(user, online=True)
        own = self.own_booking(uid, 100)
        self.assertTrue(self.order(user, own).json["zero_cash"])
        self.assertEqual(self.refund(payment, 500, "rfnd_same").status_code, 200)
        self.assertEqual(self.refund(payment, 500, "rfnd_same").status_code, 200)
        info = user.get("/sajilo-api/referrals").json
        self.assertEqual((info["balance_paise"], info["debt_paise"]), (0, 10000))
        self.assertEqual(sum(1 for row in info["ledger"] if row["kind"] == "revoke"), 1)
        self.reward(user)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 0)
        self.assertEqual(self.refund(payment, order["amount"], "rfnd_over").status_code, 409)

    def test_partial_refund_does_not_restore_redemption_full_refund_does(self):
        self.config()
        uid, user = self.account()
        self.reward(user)
        bid = self.own_booking(uid, 150)
        order = self.order(user, bid).json
        _r, payment, _d = self.capture(user, order)
        self.assertEqual(self.refund(payment, 2500).status_code, 200)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 0)
        self.assertEqual(self.refund(payment, 2500).status_code, 200)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 10000)
        user.post(f"/sajilo-api/bookings/{bid}/cancel", json={}, headers=self.headers)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 10000)

    def test_localized_policy_uses_published_structured_rules_without_private_identity(self):
        configured = self.config()["config"]
        uid, user = self.account()
        code = self.invite(user)
        guest = self.app.test_client()
        info = guest.get("/sajilo-api/referrals/signup?code=" + code).json
        self.assertEqual(info["config"], configured)
        self.assertEqual(info["program_id"], configured["version"])
        for field in ("referrer", "email", "mobile", "phone_key", "customer_id"):
            self.assertNotIn(field, info)
        invalid = guest.get("/sajilo-api/referrals/signup?code=not-valid").json
        self.assertIsNone(invalid["config"])
        bid = self.own_booking(uid, 100)
        preview = user.get(f"/sajilo-api/payments/bookings/{bid}/quote?use_credits=false")
        self.assertEqual(preview.status_code, 200, preview.json)
        self.assertEqual(preview.json["config"], configured)
        self.assertEqual(preview.json["gross_paise"], 10000)
        self.assertEqual(preview.json["cash_paise"], 10000)
        self.assertIs(type(preview.json["cash_paise"]), int)

    def test_repaid_reversal_debt_stays_closed_after_replacement_credit_expires(self):
        self.config()
        uid, user = self.account()
        _bid, _friend, _order, payment = self.reward(user, online=True)
        spent = self.own_booking(uid, 100)
        self.assertTrue(self.order(user, spent).json["zero_cash"])
        self.assertEqual(self.refund(payment, 100).status_code, 200)
        self.assertEqual(user.get("/sajilo-api/referrals").json["debt_paise"], 10000)
        self.config(expiry_days=1)
        self.reward(user)
        info = user.get("/sajilo-api/referrals").json
        self.assertEqual((info["balance_paise"], info["debt_paise"]), (0, 0))
        with patch("server.credits.time.time", return_value=time.time() + 2 * 86400):
            with database.connect() as db:
                self.assertEqual(credits.balance(db, uid), (0, 0))
        # A later earning is not charged for that same historical reversal again.
        self.config(reward_paise=7000)
        self.reward(user)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 7000)
        with database.connect() as db:
            settlements = db.execute("SELECT * FROM credit_debt_settlements WHERE customer_id=?", (uid,)).fetchall()
            self.assertEqual(len(settlements), 1)
            sid = settlements[0]["id"]
            pair = db.execute("SELECT kind,amount_paise FROM credit_entries WHERE settlement_id=?", (sid,)).fetchall()
            self.assertEqual({(r["kind"], r["amount_paise"]) for r in pair}, {("settle_in", 10000), ("settle_out", -10000)})
        with self.assertRaises(Exception):
            with database.connect() as db:
                db.execute("DELETE FROM credit_debt_settlements WHERE id=?", (sid,))

    def test_partial_debt_repayment_expiry_and_spend_restore_preserve_principal(self):
        self.config()
        uid, user = self.account()
        _bid, _friend, _order, payment = self.reward(user, online=True)
        self.assertTrue(self.order(user, self.own_booking(uid, 100)).json["zero_cash"])
        self.assertEqual(self.refund(payment, 100).status_code, 200)
        self.config(reward_paise=4000, expiry_days=1)
        self.reward(user)
        with patch("server.credits.time.time", return_value=time.time() + 2 * 86400):
            with database.connect() as db:
                self.assertEqual(credits.balance(db, uid), (0, 6000))
        self.config(reward_paise=9000, expiry_days=30)
        self.reward(user)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 3000)
        spend = self.own_booking(uid, 20)
        self.assertTrue(self.order(user, spend).json["zero_cash"])
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 1000)
        self.assertEqual(user.post(f"/sajilo-api/bookings/{spend}/cancel", json={}, headers=self.headers).status_code, 200)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 3000)
        # Returned, genuinely unspent remainder keeps its original expiry.
        with patch("server.credits.time.time", return_value=time.time() + 31 * 86400):
            with database.connect() as db:
                self.assertEqual(credits.balance(db, uid), (0, 0))
                db.execute("BEGIN IMMEDIATE")
                credits.restore_booking(db, spend)  # duplicate restore must not mint money
                credits.settle_debt(db, uid)  # repeated normalization must remain idempotent
                self.assertEqual(credits.balance(db, uid), (0, 0))
        with database.connect() as db:
            self.assertEqual(db.execute("SELECT SUM(amount_paise) FROM credit_debt_settlements WHERE customer_id=?", (uid,)).fetchone()[0], 10000)

    def test_refund_before_capture_is_retained_and_prevents_reward_issuance(self):
        self.config()
        uid, user = self.account()
        code = self.invite(user)
        result, friend, _ = self.join(code)
        fid = result.json["user"]["id"]
        bid = self.add_booking(self.post().json["id"], fid, "Approved")
        order = self.order(friend, bid, False).json
        payment = "pay_early"
        self.assertEqual(self.refund(payment, order["amount"]).status_code, 200)
        self.assertEqual(self.capture(friend, order, payment)[0].status_code, 200)
        with patch("server.owner.notify_customer"):
            self.client.patch(f"/sajilo-api/owner/bookings/{bid}", json={"status": "Completed"}, headers=self.headers)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 0)
        with database.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM credit_grants").fetchone()[0], 0)

    def test_caps_and_minimum_cash_are_enforced_and_manual_reversal_revokes(self):
        self.config(max_referrals=1)
        uid, user = self.account()
        first, _f, _o, _p = self.reward(user)
        self.reward(user)
        info = user.get("/sajilo-api/referrals").json
        self.assertEqual(info["balance_paise"], 10000)
        self.assertEqual({i["status"] for i in info["invitations"]}, {"credited", "ineligible"})
        self.client.post(f"/sajilo-api/owner/bookings/{first}/payment", json={"status": "Unpaid"}, headers=self.headers)
        self.assertEqual(user.get("/sajilo-api/referrals").json["balance_paise"], 0)
        code = self.invite(user)
        result, friend, _ = self.join(code)
        bid = self.add_booking(self.post().json["id"], result.json["user"]["id"], "Completed")
        with database.connect() as db:
            from server.referrals import process_event
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE bookings SET cash_paid_paise=0,payment_method='Credits',payment_status='Paid' WHERE id=?", (bid,))
            process_event(db, bid)
            self.assertEqual(db.execute("SELECT status FROM referrals WHERE invitee_id=?", (result.json["user"]["id"],)).fetchone()[0], "pending")

    def test_gateway_minimum_and_cross_customer_payment_authorization(self):
        self.config()
        uid, user = self.account()
        self.reward(user)
        other, stranger = self.account()
        bid = self.own_booking(uid, 100.50)
        quote = user.get(f"/sajilo-api/payments/bookings/{bid}/quote?use_credits=true").json
        self.assertEqual((quote["credit_paise"], quote["cash_paise"]), (9950, 100))
        self.assertEqual(stranger.get(f"/sajilo-api/payments/bookings/{bid}/quote").status_code, 404)
        self.assertEqual(self.order(stranger, bid).status_code, 404)
        self.assertEqual(self.order(user, bid).json["amount"], 100)


if __name__ == "__main__":
    unittest.main()
