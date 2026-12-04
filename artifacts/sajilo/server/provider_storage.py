"""Private storage and short-retention cleanup for provider identity documents.

Documents are uploaded through short-lived signed URLs, validated by file signature,
and never served from a public object path. PostgreSQL stores opaque paths only.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from .security import APIError

MAX_DOCUMENT_BYTES = 5 * 1024 * 1024
CONTENT_TYPES = {"application/pdf", "image/jpeg", "image/png"}
RETENTION_AFTER_REVIEW = 90 * 24 * 60 * 60
CONSENT_VERSION = "provider-id-review-2026-12-04"


def object_path(name):
    root = os.environ.get("PRIVATE_OBJECT_DIR", "").strip("/")
    if not root or "/" not in root:
        raise APIError("Private provider-document storage is not configured.", 503)
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", name) or ".." in name.split("/"):
        raise APIError("Invalid private document path.", 400)
    return "/" + root + "/provider-identity/" + name


def signed_url(path, method, seconds=120):
    try:
        bucket, name = path.lstrip("/").split("/", 1)
        payload = {
            "bucket_name": bucket, "object_name": name, "method": method,
            "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(),
        }
        request = urllib.request.Request(
            "http://127.0.0.1:1106/object-storage/signed-object-url",
            data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.load(response)["signed_url"]
    except (OSError, ValueError, KeyError, IndexError):
        raise APIError("Private document storage is unavailable. Please try again.", 503)


def download(path):
    try:
        request = urllib.request.Request(
            signed_url(path, "GET"),
            headers={"Range": f"bytes=0-{MAX_DOCUMENT_BYTES}"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            content_range = response.headers.get("Content-Range", "")
            match = re.search(r"/(\d+)$", content_range)
            if match and int(match.group(1)) > MAX_DOCUMENT_BYTES:
                raise APIError("This document exceeds the 5 MB limit.")
            data = response.read(MAX_DOCUMENT_BYTES + 1)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise APIError("The private document is no longer available.", 404)
        raise APIError("Could not read the private document.", 503)
    except OSError:
        raise APIError("Could not read the private document.", 503)
    if not data or len(data) > MAX_DOCUMENT_BYTES:
        raise APIError("This document exceeds the 5 MB limit.")
    return data


def detect_type(data):
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return None


def upload(path, data, content_type):
    try:
        request = urllib.request.Request(
            signed_url(path, "PUT"), data=data, method="PUT",
            headers={"Content-Type": content_type},
        )
        with urllib.request.urlopen(request, timeout=30):
            pass
    except OSError:
        raise APIError("Could not save the private document. Please try again.", 503)


def delete(path):
    try:
        request = urllib.request.Request(signed_url(path, "DELETE"), method="DELETE")
        with urllib.request.urlopen(request, timeout=15):
            pass
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise APIError("Could not remove a private document.", 503)
    except OSError:
        raise APIError("Could not remove a private document.", 503)


def queue_delete(db, path, not_before=0):
    if path:
        db.execute("""INSERT INTO storage_deletions(object_path,not_before) VALUES (?,?)
                      ON CONFLICT(object_path) DO UPDATE
                      SET not_before=GREATEST(storage_deletions.not_before,EXCLUDED.not_before)""",
                   (path, not_before))


def cleanup(db, limit=2):
    """Delete expired drafts, uploads and reviewed IDs; retry object deletion durably."""
    now = int(time.time())
    uploads = db.execute(
        "SELECT object_path,expires_at FROM provider_application_uploads WHERE expires_at<=? FOR UPDATE SKIP LOCKED",
        (now,),
    ).fetchall()
    for row in uploads:
        queue_delete(db, row["object_path"], row["expires_at"])
    db.execute("DELETE FROM provider_application_uploads WHERE expires_at<=?", (now,))

    expired_docs = db.execute(
        "SELECT id,application_id,object_path FROM provider_identity_documents WHERE delete_after<=? FOR UPDATE SKIP LOCKED",
        (now,),
    ).fetchall()
    for row in expired_docs:
        queue_delete(db, row["object_path"])
        db.execute("""INSERT INTO provider_document_access_log(application_id,actor_id,action,created_at)
                      VALUES (?,NULL,'expired',?)""", (row["application_id"], now))
        db.execute("DELETE FROM provider_identity_documents WHERE id=?", (row["id"],))

    drafts = db.execute("""SELECT id,user_id FROM provider_applications
                           WHERE status='draft' AND draft_expires_at<=? FOR UPDATE SKIP LOCKED""",
                        (now,)).fetchall()
    for app in drafts:
        paths = db.execute("""SELECT object_path,expires_at FROM provider_application_uploads
                              WHERE application_id=?""", (app["id"],)).fetchall()
        for row in paths:
            queue_delete(db, row["object_path"], row["expires_at"])
        db.execute("""INSERT INTO provider_document_access_log(application_id,actor_id,action,created_at)
                      VALUES (?,NULL,'expired',?)""", (app["id"], now))
        db.execute("DELETE FROM provider_profiles WHERE user_id=?", (app["user_id"],))
        db.execute("DELETE FROM users WHERE id=? AND role='provider' AND status='pending'", (app["user_id"],))
    db.commit()

    pending = db.execute("""SELECT object_path FROM storage_deletions
                            WHERE not_before<=? AND object_path LIKE '%/provider-identity/%'
                            ORDER BY not_before,object_path LIMIT ?""", (now, limit)).fetchall()
    for row in pending:
        try:
            delete(row["object_path"])
        except APIError:
            continue
        db.execute("DELETE FROM storage_deletions WHERE object_path=?", (row["object_path"],))
        db.commit()
