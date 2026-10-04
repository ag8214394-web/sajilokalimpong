"""Regression checks using an isolated temporary database, never live records."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import database
from werkzeug.security import check_password_hash


class OwnerProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_patch = patch.object(database, "DB_PATH", Path(self.tmp.name) / "test.sqlite3")
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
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

    def post(self, **changes):
        return self.client.post("/sajilo-api/owner/providers",
                                json={**self.data, **changes}, headers=self.headers)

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


if __name__ == "__main__":
    unittest.main()