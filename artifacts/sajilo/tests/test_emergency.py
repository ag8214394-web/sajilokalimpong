"""Public, direct-dial emergency help: no calls, credentials or dispatch."""
import re
import unittest
from unittest.mock import patch

from test_owner_provider import OwnerProviderTests
from server.emergency import EMERGENCY_CONTACTS, VERIFIED_ON


class EmergencyTests(unittest.TestCase):
    setUp = OwnerProviderTests.setUp
    drop_schema = staticmethod(OwnerProviderTests.drop_schema)

    def test_official_contacts_are_public_visible_and_safe_direct_dials(self):
        guest = self.app.test_client()
        r = guest.get("/emergency")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn(VERIFIED_ON, html)
        self.assertEqual({c["id"] for c in EMERGENCY_CONTACTS}, {"police", "fire", "ambulance"})
        for contact in EMERGENCY_CONTACTS:
            self.assertTrue(contact["source_url"].startswith("https://kalimpong.gov.in/"))
            self.assertIn(contact["source_url"], html)
            for phone in [contact, *contact["alternatives"]]:
                self.assertRegex(phone["number"], r"^(?:[0-9]{3}|\+[1-9][0-9]{7,14})$")
                self.assertIn('href="tel:' + phone["number"] + '"', html)
                self.assertIn(phone["display_number"], html)
        self.assertNotRegex(html, r"(?:location\.href|window\.open)\s*(?:=|\()\s*['\"]tel:")

    def test_directory_does_not_require_session_or_database_and_private_routes_stay_private(self):
        guest = self.app.test_client()
        with guest.session_transaction() as s:
            s.update(uid=9999999, version=1)
        with patch("server.security.get_db", side_effect=AssertionError("No account lookup on public directory")):
            self.assertEqual(guest.get("/emergency").status_code, 200)
            self.assertEqual(guest.head("/emergency").status_code, 200)
        clean = self.app.test_client()
        self.assertEqual(clean.post("/emergency").status_code, 405)
        for path in ("/services", "/book", "/dashboard", "/rewards"):
            self.assertEqual(clean.get(path).status_code, 302)
        self.assertEqual(clean.get("/sajilo-api/categories").status_code, 401)

    def test_emergency_is_listed_and_has_no_marketplace_payment_or_tracking_code(self):
        guest = self.app.test_client()
        self.assertIn(b"/emergency", guest.get("/sitemap.xml").data)
        html = guest.get("/emergency").get_data(as_text=True)
        scripts = re.findall(r"<script\b[^>]*>", html)
        for tag in scripts:
            self.assertNotIn("/static/app.js", tag)
            self.assertNotIn("checkout.razorpay", tag)
        self.assertNotIn("watchPosition(", html)
        self.assertNotIn('action="/sajilo-api/bookings', html)
        self.assertNotIn('href="/owner-admin"', html)

    def test_language_preferences_do_not_change_canonical_security_errors(self):
        # Localized display must not break the JS CSRF-refresh protocol.
        for language in ("hi", "ne", "en"):
            guest = self.app.test_client()
            r = guest.post("/sajilo-api/auth/login", json={},
                           headers={"Accept-Language": language})
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json["error"], "Your session expired. Refresh the page and try again.")


if __name__ == "__main__":
    unittest.main()
