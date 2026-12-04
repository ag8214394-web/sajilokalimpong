"""Signed webhook and audit tests. Synthetic events only; no external requests."""
import hashlib
import hmac
import json
import os
import unittest
from unittest.mock import patch

import test_owner_provider as fixtures
from test_whatsapp_activation import InlineThread
from server import database, whatsapp
from server.whatsapp_tracking import record_message


class WhatsAppWebhookTests(unittest.TestCase):
    drop_schema = staticmethod(fixtures.OwnerProviderTests.drop_schema)

    def setUp(self):
        fixtures.OwnerProviderTests.setUp(self)
        env = patch.dict(os.environ, {
            "WHATSAPP_APP_SECRET": "synthetic-test-secret",
            "WHATSAPP_WEBHOOK_VERIFY_TOKEN": "synthetic-verify-token-0123456789-abcd",
            "WHATSAPP_PHONE_NUMBER_ID": "test-sender",
            "WHATSAPP_BUSINESS_ACCOUNT_ID": "test-waba",
        })
        env.start()
        self.addCleanup(env.stop)

    def payload(self, status="delivered", **event_changes):
        event = dict(id="wamid.synthetic-test", status=status, timestamp="1796000000",
                     recipient_id="910000123456")
        event.update(event_changes)
        return {"object": "whatsapp_business_account", "entry": [{
            "id": "test-waba", "changes": [{"field": "messages", "value": {
                "metadata": {"phone_number_id": "test-sender"}, "statuses": [event],
            }}],
        }]}

    def signed(self, payload):
        raw = json.dumps(payload).encode()
        signature = "sha256=" + hmac.new(b"synthetic-test-secret", raw, hashlib.sha256).hexdigest()
        return self.app.test_client().post("/sajilo-api/whatsapp/webhook", data=raw,
            content_type="application/json", headers={"X-Hub-Signature-256": signature})

    def messages(self):
        result = self.client.get("/sajilo-api/owner/whatsapp-delivery")
        self.assertEqual(result.status_code, 200)
        return result.json

    def test_verification_and_missing_secrets_fail_closed(self):
        guest = self.app.test_client()
        path = "/sajilo-api/whatsapp/webhook"
        args = {"hub.mode": "subscribe", "hub.verify_token": "synthetic-verify-token-0123456789-abcd",
                "hub.challenge": "12345"}
        self.assertEqual(guest.get(path, query_string=args).text, "12345")
        self.assertEqual(guest.get(path, query_string={**args, "hub.verify_token": "wrong"}).status_code, 403)
        self.assertEqual(guest.get(path, query_string={**args, "hub.challenge": "<script>"}).status_code, 400)
        with patch.dict(os.environ, {"WHATSAPP_WEBHOOK_VERIFY_TOKEN": "too-short"}):
            self.assertEqual(guest.get(path, query_string=args).status_code, 503)
        with patch.dict(os.environ, {"WHATSAPP_WEBHOOK_VERIFY_TOKEN": "", "WHATSAPP_APP_SECRET": ""}):
            self.assertEqual(guest.get(path, query_string=args).status_code, 503)
            self.assertEqual(guest.post(path, json=self.payload()).status_code, 503)

    def test_forged_or_modified_payload_is_rejected(self):
        guest = self.app.test_client()
        response = guest.post("/sajilo-api/whatsapp/webhook", json=self.payload())
        self.assertEqual(response.status_code, 403)
        raw = json.dumps(self.payload()).encode()
        signature = "sha256=" + hmac.new(b"synthetic-test-secret", raw, hashlib.sha256).hexdigest()
        response = guest.post("/sajilo-api/whatsapp/webhook", data=raw + b" ",
                              headers={"X-Hub-Signature-256": signature},
                              content_type="application/json")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.messages()["messages"], [])
        # Other endpoints are not exempted from CSRF by the new route.
        self.assertEqual(guest.put("/sajilo-api/owner/whatsapp-template",
                                  json={"template_name": "other"}).status_code, 403)

    def test_invalid_json_and_oversized_callback_are_rejected(self):
        raw = b"not-json"
        signature = "sha256=" + hmac.new(b"synthetic-test-secret", raw, hashlib.sha256).hexdigest()
        guest = self.app.test_client()
        self.assertEqual(guest.post("/sajilo-api/whatsapp/webhook", data=raw,
            headers={"X-Hub-Signature-256": signature}).status_code, 400)
        self.assertEqual(guest.post("/sajilo-api/whatsapp/webhook",
            data=b" " * (256 * 1024 + 1)).status_code, 413)

    def test_failure_details_are_saved_without_message_body_or_full_recipient(self):
        response = self.signed(self.payload("failed", errors=[{
            "code": 131026, "title": "Message undeliverable",
            "error_data": {"details": "Synthetic delivery failure"},
        }]))
        self.assertEqual(response.status_code, 200)
        data = self.messages()
        self.assertTrue(data["last_webhook_received_at"])
        row = data["messages"][0]
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["error_code"], "131026")
        self.assertEqual(row["error_message"], "Synthetic delivery failure")
        self.assertEqual(row["recipient_suffix"], "3456")
        self.assertNotIn("910000123456", json.dumps(data))

    def test_incoming_messages_are_acknowledged_and_store_only_minimal_metadata(self):
        payload = {
            "object": "whatsapp_business_account",
            "entry": [{"id": "test-waba", "changes": [{"field": "messages", "value": {
                "metadata": {"phone_number_id": "test-sender"},
                "messages": [{
                    "id": "wamid.incoming-test", "from": "910000123456",
                    "timestamp": "1796000001", "type": "text",
                    "text": {"body": "Private customer message"},
                }],
            }}]}],
        }
        response = self.signed(payload)
        self.assertEqual(response.status_code, 200)
        data = self.messages()
        self.assertTrue(data["last_webhook_received_at"])
        row = next(message for message in data["messages"] if message["id"] == "wamid.incoming-test")
        self.assertEqual((row["direction"], row["status"], row["message_type"]), ("inbound", "received", "text"))
        self.assertEqual(row["recipient_suffix"], "3456")
        self.assertNotIn("Private customer message", json.dumps(data))
        self.assertNotIn("910000123456", json.dumps(data))

    def test_webhook_requires_the_configured_waba_and_sender(self):
        guest = self.app.test_client()
        raw = json.dumps(self.payload()).encode()
        signature = "sha256=" + hmac.new(b"synthetic-test-secret", raw, hashlib.sha256).hexdigest()
        with patch.dict(os.environ, {"WHATSAPP_BUSINESS_ACCOUNT_ID": ""}):
            response = guest.post("/sajilo-api/whatsapp/webhook", data=raw,
                content_type="application/json", headers={"X-Hub-Signature-256": signature})
        self.assertEqual(response.status_code, 503)

    def test_duplicate_and_out_of_order_statuses_do_not_regress(self):
        for status in ("read", "delivered", "failed", "sent", "read"):
            self.assertEqual(self.signed(self.payload(status)).status_code, 200)
        record_message(message_id="wamid.synthetic-test", status="accepted", template="booking_update",
                       reference="SJL-00001")
        rows = self.messages()["messages"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "read")
        self.assertEqual(rows[0]["template_name"], "booking_update")
        self.assertEqual(rows[0]["booking_reference"], "SJL-00001")
        self.assertIsNone(rows[0]["error_code"])

    def test_unrelated_sender_and_account_are_ignored(self):
        data = self.payload()
        data["entry"][0]["changes"][0]["value"]["metadata"]["phone_number_id"] = "other"
        self.assertEqual(self.signed(data).status_code, 200)
        data = self.payload()
        data["entry"][0]["id"] = "other-waba"
        self.assertEqual(self.signed(data).status_code, 200)
        self.assertEqual(self.messages()["messages"], [])

    def test_malformed_event_does_not_crash_receiver(self):
        for changes in ({"timestamp": "not-a-time"}, {"timestamp": 2**100},
                        {"id": {}}, {"status": {"not": "a status"}}):
            with self.subTest(changes=changes):
                self.assertEqual(self.signed(self.payload(**changes)).status_code, 200)
        self.assertEqual(self.signed([]).status_code, 400)
        self.assertEqual(self.messages()["messages"], [])

    def test_delivery_report_is_admin_only(self):
        report = self.messages()
        self.assertTrue(report["webhook_credentials_configured"])
        self.assertIsNone(report["last_webhook_received_at"])
        self.assertNotIn("synthetic-test-secret", json.dumps(report))
        self.assertNotIn("synthetic-verify-token-0123456789-abcd", json.dumps(report))
        guest = self.app.test_client()
        self.assertEqual(guest.get("/sajilo-api/owner/whatsapp-delivery").status_code, 401)
        with database.connect() as db:
            uid = db.execute("""INSERT INTO users(name,email,mobile,password_hash,role,status)
                                VALUES ('Test','viewer@example.test','0000000000','x','customer','approved')""").lastrowid
        with guest.session_transaction() as session:
            session.update(uid=uid, version=1)
        self.assertEqual(guest.get("/sajilo-api/owner/whatsapp-delivery").status_code, 403)

    def test_send_results_are_audited_and_failures_do_not_escape(self):
        with patch.object(whatsapp, "update_config", return_value={"template_name": "test", "language": "en_US"}), \
                patch.object(whatsapp, "update_template_ready", return_value=True), \
                patch("threading.Thread", InlineThread), \
                patch.object(whatsapp, "_connector_request") as connector:
            connector.return_value = {"messages": [{"id": "wamid.send-test"}]}
            whatsapp.send_update("910000123456", "SJL-00007: test only.")
            row = self.messages()["messages"][0]
            self.assertEqual(row["status"], "accepted")
            self.assertEqual(row["booking_reference"], "SJL-00007")
            self.assertEqual(row["id"], "wamid.send-test")
            connector.side_effect = whatsapp.WhatsAppAPIError(400, {
                "error": {"code": 132001, "message": "Template not found"},
            })
            whatsapp.send_update("910000123456", "Test only.")
            rows = self.messages()["messages"]
            self.assertTrue(any(r["status"] == "failed" and r["error_code"] == "132001" for r in rows))
            connector.side_effect = TimeoutError("Test timeout")
            whatsapp.send_update("910000123456", "Test only.")
            self.assertTrue(any(r["status"] == "unknown" for r in self.messages()["messages"]))


if __name__ == "__main__":
    unittest.main()
