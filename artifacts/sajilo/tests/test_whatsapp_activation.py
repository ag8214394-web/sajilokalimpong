"""Offline regression tests for approval-gated booking notifications."""
import io
import json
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
            "WHATSAPP_UPDATE_TEMPLATE_ID": "test-template",
        }))
        self.stack.enter_context(patch.object(whatsapp, "UPDATE_TEMPLATE", "sajilo_booking_update"))
        self.stack.enter_context(patch.object(whatsapp, "update_config", return_value={
            "template_name": "sajilo_booking_update", "language": "en_US",
        }))
        self.stack.enter_context(patch.object(whatsapp, "_identity_headers", return_value={}))
        self.stack.enter_context(patch("threading.Thread", InlineThread))
        self.stack.enter_context(patch.object(whatsapp, "record_message"))
        self.urlopen = self.stack.enter_context(patch.object(whatsapp.urllib.request, "urlopen"))

    def metadata(self, **changes):
        result = dict(name="sajilo_booking_update", language="en_US", status="APPROVED")
        result.update(changes)
        return io.BytesIO(json.dumps(result).encode())

    def test_pending_then_approved_activates_on_next_notification(self):
        self.urlopen.side_effect = [
            self.metadata(status="PENDING"),
            self.metadata(),
            io.BytesIO(b'{"messages":[{"id":"wamid.activation-test"}]}'),
        ]
        whatsapp.send_update("910000000000", "Test pending request.")
        self.assertEqual(self.urlopen.call_count, 1)
        whatsapp.send_update("910000000000", "Test booking update.")
        self.assertEqual(self.urlopen.call_count, 3)
        sent = self.urlopen.call_args.args[0]
        self.assertEqual(sent.get_method(), "POST")
        payload = json.loads(sent.data)
        self.assertEqual(payload["template"]["name"], "sajilo_booking_update")
        self.assertEqual(payload["template"]["language"]["code"], "en_US")

    def test_unapproved_or_mismatched_metadata_never_sends(self):
        for changes in (
            {"status": "REJECTED"}, {"status": "PAUSED"},
            {"language": "en"}, {"name": "different_template"},
        ):
            with self.subTest(changes=changes):
                self.urlopen.reset_mock()
                self.urlopen.side_effect = [self.metadata(**changes)]
                whatsapp.send_update("910000000000", "Test.")
                self.assertEqual(self.urlopen.call_count, 1)

    def test_network_failure_does_not_send_or_escape(self):
        self.urlopen.side_effect = OSError("Metadata unavailable")
        whatsapp.send_update("910000000000", "Test.")
        self.assertEqual(self.urlopen.call_count, 1)


if __name__ == "__main__":
    unittest.main()
