"""Offline regression tests for approval-gated booking notifications."""
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from server import whatsapp


class InlineThread:
    def __init__(self, target, daemon=False):
        self.target = target

    def start(self):
        self.target()


class WhatsAppActivationTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict("os.environ", {
            "WHATSAPP_PHONE_NUMBER_ID": "test-sender",
            "WHATSAPP_BUSINESS_ACCOUNT_ID": "test-waba",
            "WHATSAPP_UPDATE_TEMPLATE_ID": "test-template",
        }))
        self.stack.enter_context(patch.object(whatsapp, "UPDATE_TEMPLATE", "sajilo_booking_update"))
        self.stack.enter_context(patch.object(whatsapp, "UPDATE_LANGUAGE", "en_US"))
        self.stack.enter_context(patch.object(whatsapp, "update_config", return_value={
            "template_name": "sajilo_booking_update", "language": "en_US",
        }))
        self.stack.enter_context(patch("threading.Thread", InlineThread))
        self.stack.enter_context(patch.object(whatsapp, "record_message"))
        self.connector = self.stack.enter_context(patch.object(whatsapp, "_connector_request"))

    def metadata(self, **changes):
        result = dict(name="sajilo_booking_update", language="en_US", status="APPROVED",
                      components=[{"type": "BODY", "text": "Sajilo update: {{1}}"}])
        result.update(changes)
        return result

    def test_pending_then_approved_activates_on_next_notification(self):
        self.connector.side_effect = [
            self.metadata(status="PENDING"),
            self.metadata(),
            {"messages": [{"id": "wamid.activation-test"}]},
        ]
        whatsapp.send_update("910000000000", "Test pending request.")
        self.assertEqual(self.connector.call_count, 1)
        whatsapp.send_update("910000000000", "Test booking update.")
        self.assertEqual(self.connector.call_count, 3)
        _, kwargs = self.connector.call_args
        self.assertEqual(kwargs["method"], "POST")
        payload = kwargs["body"]
        self.assertEqual(payload["template"]["name"], "sajilo_booking_update")
        self.assertEqual(payload["template"]["language"]["code"], "en_US")

    def test_unapproved_or_mismatched_metadata_never_sends(self):
        for changes in (
            {"status": "REJECTED"}, {"status": "PAUSED"},
            {"language": "en"}, {"name": "different_template"},
        ):
            with self.subTest(changes=changes):
                self.connector.reset_mock()
                self.connector.side_effect = [self.metadata(**changes)]
                whatsapp.send_update("910000000000", "Test.")
                self.assertEqual(self.connector.call_count, 1)

    def test_network_failure_does_not_send_or_escape(self):
        self.connector.side_effect = OSError("Metadata unavailable")
        whatsapp.send_update("910000000000", "Test.")
        self.assertEqual(self.connector.call_count, 1)

    def test_admin_selected_template_is_looked_up_and_payload_must_fit(self):
        self.connector.return_value = {"data": [{
            "name": "custom_booking_notice", "language": "en_US", "status": "APPROVED",
            "components": [{"type": "BODY", "text": "Hello {{1}}. Booking details follow."}],
        }]}
        self.assertTrue(whatsapp.update_template_ready(
            {"template_name": "custom_booking_notice", "language": "en_US"}))
        path = self.connector.call_args.args[0]
        self.assertIn("/test-waba/message_templates?name=custom_booking_notice", path)

        self.connector.return_value = {"data": [{
            "name": "custom_booking_notice", "language": "en_US", "status": "APPROVED",
            "components": [{"type": "BODY", "text": "Hello {{1}}. Booking {{2}}."}],
        }]}
        self.assertFalse(whatsapp.update_template_ready(
            {"template_name": "custom_booking_notice", "language": "en_US"}))


if __name__ == "__main__":
    unittest.main()
