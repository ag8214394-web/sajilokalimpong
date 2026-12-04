"""Customer history/privacy checks against isolated PostgreSQL schemas."""
import io
import unittest
from datetime import date
from unittest.mock import patch
from PIL import Image
import test_owner_provider as fixtures
from server import database
from server import customer_storage as storage


class CustomerFeaturesTests(unittest.TestCase):
    setUp = fixtures.OwnerProviderTests.setUp
    drop_schema = staticmethod(fixtures.OwnerProviderTests.drop_schema)
    add_booking = fixtures.OwnerProviderTests.add_booking
    post = fixtures.OwnerProviderTests.post

    def customer(self, suffix="1"):
        with database.connect() as db:
            uid = db.execute("""INSERT INTO users(name,mobile,phone_key,password_hash,role,status)
                                VALUES (?,?,?,'x','customer','approved')""",
                             ("Test Customer " + suffix, "98765432" + suffix, "9198765432" + suffix)).lastrowid
        client = self.app.test_client()
        with client.session_transaction() as session:
            session.update(uid=uid, version=1, csrf="customer-csrf")
        return uid, client, {"X-CSRF-Token": "customer-csrf"}

    def test_profile_name_dob_persist_and_signin_details_are_read_only(self):
        uid, client, headers = self.customer()
        response = client.patch("/sajilo-api/customer/profile",
                                json={"name": "Changed Name", "date_of_birth": "1998-06-12"}, headers=headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["date_of_birth"], "1998-06-12")
        self.assertEqual(client.get("/sajilo-api/session").json["user"]["name"], "Changed Name")
        self.assertNotIn("date_of_birth", client.get("/sajilo-api/session").json["user"])
        client.patch("/sajilo-api/customer/profile", json={"name": "Another Name"}, headers=headers)
        self.assertEqual(client.get("/sajilo-api/customer/profile").json["date_of_birth"], "1998-06-12")
        for bad in ("2999-01-01", "1899-12-31", "2000-02-30", "20000101", False, []):
            result = client.patch("/sajilo-api/customer/profile",
                                  json={"date_of_birth": bad}, headers=headers)
            self.assertEqual(result.status_code, 400, str(bad))
        for key in ("mobile", "email", "role", "user_id", "photo_path"):
            self.assertEqual(client.patch("/sajilo-api/customer/profile",
                                          json={key: "bad"}, headers=headers).status_code, 400)
        self.assertEqual(client.patch("/sajilo-api/customer/profile", json={"date_of_birth": None},
                                      headers=headers).json["date_of_birth"], None)
        self.assertEqual(client.patch("/sajilo-api/customer/profile", json={"name": "Changed"}).status_code, 403)

    def test_profile_favorites_and_details_require_customer_and_do_not_leak(self):
        uid, client, headers = self.customer()
        other_id, other, _ = self.customer("2")
        booking_id = self.add_booking(None, uid, "Completed")
        self.assertEqual(other.get(f"/sajilo-api/customer/bookings/{booking_id}").status_code, 404)
        self.assertEqual(other.get(f"/sajilo-api/customer/bookings/{booking_id}/reorder").status_code, 404)
        self.assertEqual(other.get("/sajilo-api/customer/profile").json["name"], "Test Customer 2")
        for path in ("/customer/profile", "/customer/favorites", f"/customer/bookings/{booking_id}"):
            self.assertEqual(self.app.test_client().get("/sajilo-api" + path).status_code, 401)
            self.assertEqual(self.client.get("/sajilo-api" + path).status_code, 403)
        for path in ("/profile", "/favorites"):
            self.assertEqual(self.app.test_client().get(path).status_code, 302)
            self.assertEqual(client.get(path).status_code, 200)

    def test_favorites_are_idempotent_private_and_removable(self):
        _, client, headers = self.customer()
        _, other, other_headers = self.customer("2")
        provider = self.post().json
        for _ in range(2):
            self.assertEqual(client.put("/sajilo-api/customer/favorites/services/1", headers=headers).status_code, 200)
            saved = client.put(f"/sajilo-api/customer/favorites/providers/{provider['id']}", headers=headers)
            self.assertEqual(saved.status_code, 200, saved.json)
        favorites = client.get("/sajilo-api/customer/favorites").json
        self.assertEqual(len(favorites["services"]), 1)
        self.assertEqual(len(favorites["providers"]), 1)
        self.assertNotIn("mobile", favorites["providers"][0]["provider"])
        self.assertEqual(other.get("/sajilo-api/customer/favorites").json["providers"], [])
        favorite_id = favorites["providers"][0]["favorite_id"]
        other.delete(f"/sajilo-api/customer/favorites/providers/{favorite_id}", headers=other_headers)
        self.assertEqual(len(client.get("/sajilo-api/customer/favorites").json["providers"]), 1)
        client.delete(f"/sajilo-api/customer/favorites/providers/{favorite_id}", headers=headers)
        client.delete("/sajilo-api/customer/favorites/services/1", headers=headers)
        self.assertEqual(client.get("/sajilo-api/customer/favorites").json["services"], [])
        self.assertEqual(client.get("/sajilo-api/customer/favorites").json["providers"], [])

    def test_unavailable_provider_favorites_and_history_survive_deletion(self):
        uid, client, headers = self.customer()
        provider = self.post().json
        booking_id = self.add_booking(provider["id"], uid, "Completed")
        client.put(f"/sajilo-api/customer/favorites/providers/{provider['id']}", headers=headers)
        with database.connect() as db:
            db.execute("UPDATE users SET status='rejected' WHERE id=?", (provider["id"],))
        favorite = client.get("/sajilo-api/customer/favorites").json["providers"][0]
        self.assertFalse(favorite["available"])
        self.assertIsNone(favorite["provider"])
        self.assertEqual(client.put(f"/sajilo-api/customer/favorites/providers/{provider['id']}",
                                    headers=headers).status_code, 409)
        deleted = self.client.delete(f"/sajilo-api/owner/providers/{provider['id']}", headers=self.headers)
        self.assertEqual(deleted.status_code, 200, deleted.json)
        self.assertFalse(client.get("/sajilo-api/customer/favorites").json["providers"][0]["available"])
        detail = client.get(f"/sajilo-api/customer/bookings/{booking_id}").json
        self.assertEqual(detail["provider_name"], provider["name"])
        self.assertFalse(detail["provider_available"])
        self.assertIsNone(detail["provider_business_phone"])

    def test_reorder_uses_current_price_and_only_available_provider(self):
        uid, client, headers = self.customer()
        provider = self.post().json
        booking_id = self.add_booking(provider["id"], uid, "Completed")
        with database.connect() as db:
            db.execute("UPDATE categories SET base_price=725 WHERE id=1")
            db.execute("UPDATE bookings SET price=150,payment_status='Paid',payment_method='Cash' WHERE id=?", (booking_id,))
        result = client.get(f"/sajilo-api/customer/bookings/{booking_id}/reorder").json
        self.assertEqual(result["current_price"], 725)
        self.assertEqual(result["provider_id"], provider["id"])
        self.assertTrue(result["had_provider"])
        for key in ("scheduled_at", "payment_status", "completion_code", "whatsapp_opt_in", "price"):
            self.assertNotIn(key, result)
        with database.connect() as db:
            db.execute("UPDATE users SET status='rejected' WHERE id=?", (provider["id"],))
        self.assertIsNone(client.get(f"/sajilo-api/customer/bookings/{booking_id}/reorder").json["provider_id"])
        unassigned = self.add_booking(None, uid, "Completed")
        self.assertFalse(client.get(f"/sajilo-api/customer/bookings/{unassigned}/reorder").json["had_provider"])

    def test_only_explicit_business_contact_is_shared_and_can_be_revoked(self):
        uid, client, _ = self.customer()
        provider = self.post().json
        bid = self.add_booking(provider["id"], uid, "Completed")
        path = f"/sajilo-api/customer/bookings/{bid}"
        self.assertIsNone(client.get(path).json["provider_business_phone"])
        worker = self.app.test_client()
        with worker.session_transaction() as session:
            session.update(uid=provider["id"], version=1, csrf="worker")
        headers = {"X-CSRF-Token": "worker"}
        contact_url = "/sajilo-api/provider/business-contact"
        result = worker.patch(contact_url, json={"business_phone": "9123456789"}, headers=headers)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertEqual(client.get(path).json["provider_business_phone"], "919123456789")
        directory = client.get("/sajilo-api/providers").json
        self.assertTrue(directory)
        self.assertNotIn("business_phone", directory[0])
        worker.patch(contact_url, json={"business_phone": ""}, headers=headers)
        self.assertIsNone(client.get(path).json["provider_business_phone"])

    def test_frequent_services_are_derived_from_own_noncancelled_history(self):
        uid, client, _ = self.customer()
        other_id, _, _ = self.customer("2")
        self.add_booking(None, uid, "Completed")
        self.add_booking(None, uid, "Pending")
        self.add_booking(None, uid, "Cancelled")
        self.add_booking(None, other_id, "Completed")
        result = client.get("/sajilo-api/customer/favorites").json["frequent_services"]
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["booking_count"], 2)

    @patch("server.customer_storage.cleanup")
    @patch("server.customer_storage.signed_url", return_value="https://storage.example.test/upload")
    def test_photo_direct_upload_validates_and_separates_final_image(self, _sign, _cleanup):
        uid, client, headers = self.customer()
        output = io.BytesIO()
        Image.new("RGB", (64, 64), "red").save(output, "PNG")
        png = output.getvalue()
        request = client.post("/sajilo-api/customer/profile/photo-upload",
                              json={"size": len(png), "content_type": "image/png"}, headers=headers)
        self.assertEqual(request.status_code, 201, request.json)
        self.assertIn("upload_url", request.json)
        token = request.json["upload_id"]
        _, other, other_headers = self.customer("2")
        self.assertEqual(other.post("/sajilo-api/customer/profile/photo",
                                    json={"upload_id": token}, headers=other_headers).status_code, 409)
        with patch("server.customer_storage.download", return_value=png), \
                patch("server.customer_storage.upload_validated") as upload:
            result = client.post("/sajilo-api/customer/profile/photo",
                                 json={"upload_id": token}, headers=headers)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertIn("/customer/profile/photo?v=", result.json["photo_url"])
        final_path, image = upload.call_args.args
        self.assertNotIn("/pending/", final_path)
        self.assertTrue(image.startswith(b"\xff\xd8\xff"))
        self.assertEqual(other.get("/sajilo-api/customer/profile/photo").status_code, 404)
        with patch("server.customer_storage.download", return_value=image):
            response = client.get("/sajilo-api/customer/profile/photo")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        self.assertEqual(client.delete("/sajilo-api/customer/profile/photo", headers=headers).json["photo_url"], None)
        self.assertEqual(client.get("/sajilo-api/customer/profile/photo").status_code, 404)
        self.assertEqual(client.post("/sajilo-api/customer/profile/photo", json={"upload_id": token}, headers=headers).status_code, 409)
        with database.connect() as db:
            self.assertIsNone(db.execute("SELECT photo_path FROM customer_profiles WHERE user_id=?", (uid,)).fetchone()[0])
            self.assertTrue(db.execute("SELECT 1 FROM storage_deletions WHERE object_path=?", (final_path,)).fetchone())

    def test_image_decoder_rejects_invalid_and_oversized_images(self):
        with self.assertRaises(Exception):
            storage.sanitized_image(b"\x89PNG\r\n\x1a\nnot-a-real-image")
        uid, client, headers = self.customer()
        for data in ({"size": 2_000_000, "content_type": "image/png"},
                     {"size": 100, "content_type": "image/svg+xml"}):
            self.assertEqual(client.post("/sajilo-api/customer/profile/photo-upload", json=data, headers=headers).status_code, 400)

    @patch("server.customer_storage.cleanup")
    @patch("server.customer_storage.signed_url", return_value="https://storage.example.test/upload")
    def test_bad_photo_keeps_existing_profile_and_replacement_queues_old_image(self, _sign, _cleanup):
        uid, client, headers = self.customer()
        with database.connect() as db:
            db.execute("""INSERT INTO customer_profiles(user_id,photo_path,photo_version)
                          VALUES (?,'/private/old-photo','old')""", (uid,))
        invalid = b"not a photo"
        request = client.post("/sajilo-api/customer/profile/photo-upload",
                              json={"size": len(invalid), "content_type": "image/png"}, headers=headers).json
        with patch("server.customer_storage.download", return_value=invalid):
            result = client.post("/sajilo-api/customer/profile/photo",
                                 json={"upload_id": request["upload_id"]}, headers=headers)
        self.assertEqual(result.status_code, 400, result.json)
        self.assertIn("v=old", client.get("/sajilo-api/customer/profile").json["photo_url"])
        output = io.BytesIO()
        Image.new("RGB", (32, 32), "blue").save(output, "PNG")
        png = output.getvalue()
        request = client.post("/sajilo-api/customer/profile/photo-upload",
                              json={"size": len(png), "content_type": "image/png"}, headers=headers).json
        with patch("server.customer_storage.download", return_value=png), \
                patch("server.customer_storage.upload_validated"):
            result = client.post("/sajilo-api/customer/profile/photo",
                                 json={"upload_id": request["upload_id"]}, headers=headers)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertNotIn("v=old", result.json["photo_url"])
        with database.connect() as db:
            self.assertTrue(db.execute("SELECT 1 FROM storage_deletions WHERE object_path='/private/old-photo'").fetchone())

    @patch("server.customer_storage.delete_object")
    def test_cleanup_preserves_signed_upload_window_and_retries_failures(self, delete):
        uid, _, _ = self.customer()
        with database.connect() as db:
            db.execute("""INSERT INTO customer_photo_uploads(id,customer_id,object_path,content_type,size_bytes,expires_at)
                          VALUES ('expired',?,'/private/expired','image/png',20,1)""", (uid,))
            storage.queue_delete(db, "/private/pending-url", 9999999999)
        from server.security import APIError
        delete.side_effect = APIError("Storage unavailable.", 503)
        with self.app.app_context():
            storage.cleanup(database.get_db())
        delete.assert_called_once_with("/private/expired")
        with database.connect() as db:
            self.assertTrue(db.execute("SELECT 1 FROM storage_deletions WHERE object_path='/private/expired'").fetchone())
        delete.side_effect = None
        with self.app.app_context():
            db = database.get_db()
            storage.cleanup(db)
            self.assertFalse(db.execute("SELECT 1 FROM storage_deletions WHERE object_path='/private/expired'").fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM storage_deletions WHERE object_path='/private/pending-url'").fetchone())

    @patch("server.customer_storage.cleanup")
    def test_anonymization_removes_profile_favorites_and_queues_images(self, _cleanup):
        uid, client, headers = self.customer()
        provider = self.post().json
        client.put("/sajilo-api/customer/favorites/services/1", headers=headers)
        client.put(f"/sajilo-api/customer/favorites/providers/{provider['id']}", headers=headers)
        with database.connect() as db:
            db.execute("""INSERT INTO customer_profiles(user_id,date_of_birth,photo_path,photo_version)
                          VALUES (?,'1990-01-01','/bucket/private/photo.jpg','v1')""", (uid,))
            db.execute("""INSERT INTO customer_photo_uploads(id,customer_id,object_path,content_type,size_bytes,expires_at)
                          VALUES ('pending',?,'/bucket/private/pending','image/png',100,9999999999)""", (uid,))
        result = self.client.delete(f"/sajilo-api/owner/customers/{uid}", headers=self.headers)
        self.assertEqual(result.status_code, 200, result.json)
        with database.connect() as db:
            for table, key in (("customer_profiles", "user_id"), ("customer_favorite_services", "customer_id"),
                               ("customer_favorite_providers", "customer_id"), ("customer_photo_uploads", "customer_id")):
                self.assertFalse(db.execute(f"SELECT 1 FROM {table} WHERE {key}=?", (uid,)).fetchone())
            self.assertEqual(db.execute("SELECT COUNT(*) FROM storage_deletions").fetchone()[0], 2)
        self.assertEqual(client.get("/sajilo-api/customer/profile").status_code, 401)
