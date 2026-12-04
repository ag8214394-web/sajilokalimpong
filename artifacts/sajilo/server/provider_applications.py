"""Restricted provider application uploads and owner-only identity-document review."""
import hashlib
import re
import secrets
import time
import uuid
from datetime import datetime, timezone

from flask import Blueprint, Response, g, jsonify
from werkzeug.security import generate_password_hash

from . import provider_storage as storage
from .database import IntegrityError, get_db
from .security import (
    APIError, body, check_login_limit, email, integer, password, phone, phone_key,
    require_role, text,
)

provider_applications = Blueprint("provider_applications", __name__, url_prefix="/sajilo-api")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{40,100}$")
MAX_REVIEW_DAYS = 90


def token_row(db, token, lock=False):
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        raise APIError("Provider application not found.", 404)
    row = db.execute("""SELECT a.*,u.status AS user_status
                        FROM provider_applications a JOIN users u ON u.id=a.user_id
                        WHERE a.application_token_hash=?""" + (" FOR UPDATE OF a,u" if lock else ""),
                      (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
    if not row:
        raise APIError("Provider application not found.", 404)
    return row


def status_result(db, app):
    document = db.execute("""SELECT document_type,status,uploaded_at,delete_after
                             FROM provider_identity_documents WHERE application_id=?""",
                          (app["id"],)).fetchone()
    return {
        "status": app["status"],
        "review_reason": app["review_reason"] or "",
        "document": dict(document) if document else None,
    }


@provider_applications.post("/provider-applications")
def start_application():
    data = body()
    allowed = {"name", "email", "mobile", "password", "category_id", "city",
               "experience", "bio", "identity_consent"}
    if set(data) - allowed:
        raise APIError("Send only provider application details and identity consent.")
    if data.get("identity_consent") is not True:
        raise APIError("Consent to private identity-document review is required to apply.")
    name = text(data, "name", 2, 100)
    address = email(data)
    mobile = phone(data, "mobile")
    key = phone_key(mobile)
    category_id = integer(data, "category_id")
    city = text(data, "city", 2, 100)
    experience = integer(data, "experience", 0, 60)
    bio = text(data, "bio", 0, 1500, "")
    raw_password = password(data)
    check_login_limit(key, "provider-application")
    check_login_limit(address, "provider-application")
    hashed_password = generate_password_hash(raw_password)
    db = get_db()
    if not db.execute("SELECT id FROM categories WHERE id=?", (category_id,)).fetchone():
        raise APIError("Choose an available service category.")
    application_id = uuid.uuid4().hex
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute("""INSERT INTO users(name,email,mobile,phone_key,password_hash,role,status)
                                   VALUES (?,?,?,?,?,'provider','pending')""",
                                (name, address, mobile, key, hashed_password))
            user_id = cursor.lastrowid
            db.execute("""INSERT INTO provider_profiles(user_id,category_id,city,experience,bio)
                          VALUES (?,?,?,?,?)""", (user_id, category_id, city, experience, bio))
            db.execute("""INSERT INTO provider_applications
                (id,user_id,status,application_token_hash,draft_expires_at,identity_consent_at,
                 identity_consent_version,created_at)
                VALUES (?,?,'draft',?,?,?,?,?)""",
                       (application_id, user_id, hashlib.sha256(token.encode()).hexdigest(),
                        now + 24 * 60 * 60, now, storage.CONSENT_VERSION, now))
    except IntegrityError:
        raise APIError("An account with this mobile number or email already exists.", 409)
    return jsonify(application_token=token, status="draft",
                   message="Upload your identity document to submit the provider application."), 201


@provider_applications.post("/provider-applications/status")
def application_status():
    data = body()
    app = token_row(get_db(), data.get("application_token"))
    if app["status"] == "draft" and (app["draft_expires_at"] or 0) <= int(time.time()):
        raise APIError("This draft application expired. Start a new application.", 404)
    return jsonify(status_result(get_db(), app))


@provider_applications.post("/provider-applications/upload-url")
def request_upload():
    data = body()
    if set(data) != {"application_token", "size", "content_type", "document_type", "identity_consent"}:
        raise APIError("Provide the document type, file details and consent.")
    if data.get("identity_consent") is not True:
        raise APIError("Confirm the identity-document privacy notice before uploading.")
    size = integer(data, "size", 1, storage.MAX_DOCUMENT_BYTES)
    content_type = data.get("content_type")
    document_type = data.get("document_type")
    if content_type not in storage.CONTENT_TYPES:
        raise APIError("Upload a PDF, JPEG or PNG document under 5 MB.")
    if document_type not in ("masked_aadhaar", "government_id"):
        raise APIError("Choose masked Aadhaar or another government ID.")
    db = get_db()
    app = token_row(db, data.get("application_token"), lock=True)
    now = int(time.time())
    if app["status"] not in ("draft", "needs_resubmission"):
        raise APIError("This application cannot accept a replacement document.", 409)
    if app["status"] == "draft" and (app["draft_expires_at"] or 0) <= now:
        raise APIError("This draft application expired. Please start again.", 409)
    check_login_limit("provider-document:" + app["id"], "upload")
    upload_id = secrets.token_hex(20)
    path = storage.object_path("pending/" + upload_id)
    upload_url = storage.signed_url(path, "PUT")
    with db:
        for old in db.execute("""SELECT object_path,expires_at FROM provider_application_uploads
                                 WHERE application_id=?""", (app["id"],)).fetchall():
            storage.queue_delete(db, old["object_path"], old["expires_at"])
        db.execute("DELETE FROM provider_application_uploads WHERE application_id=?", (app["id"],))
        db.execute("""INSERT INTO provider_application_uploads
            (id,application_id,user_id,object_path,document_type,content_type,size_bytes,expires_at)
            VALUES (?,?,?,?,?,?,?,?)""",
                   (upload_id, app["id"], app["user_id"], path, document_type,
                    content_type, size, now + 180))
        db.execute("""UPDATE provider_applications SET identity_consent_at=?,identity_consent_version=?
                      WHERE id=?""", (now, storage.CONSENT_VERSION, app["id"]))
    return jsonify(upload_id=upload_id, upload_url=upload_url, expires_in_seconds=180), 201


@provider_applications.post("/provider-applications/submit")
def submit_application():
    data = body()
    if set(data) != {"application_token", "upload_id"}:
        raise APIError("Select your uploaded identity document.")
    upload_id = text(data, "upload_id", 40, 40)
    db = get_db()
    final_path = None
    with db:
        db.execute("BEGIN IMMEDIATE")
        app = token_row(db, data.get("application_token"), lock=True)
        now = int(time.time())
        if app["status"] not in ("draft", "needs_resubmission"):
            raise APIError("This application is not waiting for an identity document.", 409)
        if app["status"] == "draft" and (app["draft_expires_at"] or 0) <= now:
            raise APIError("This draft application expired. Please start again.", 409)
        pending = db.execute("""SELECT * FROM provider_application_uploads
            WHERE id=? AND application_id=? AND user_id=? FOR UPDATE""",
                             (upload_id, app["id"], app["user_id"])).fetchone()
        if not pending or pending["expires_at"] <= now:
            raise APIError("The upload expired. Select the document again.", 409)
        raw = storage.download(pending["object_path"])
        if len(raw) != pending["size_bytes"] or storage.detect_type(raw) != pending["content_type"]:
            raise APIError("The file type or size does not match. Choose a valid PDF, JPEG or PNG.")
        suffix = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png"}[pending["content_type"]]
        final_path = storage.object_path("review/" + uuid.uuid4().hex + "." + suffix)
        # A separate durable cleanup entry handles failed storage writes or DB commits.
        from .database import connect
        with connect() as cleanup_db:
            storage.queue_delete(cleanup_db, final_path, now + 3600)
        storage.upload(final_path, raw, pending["content_type"])
        old = db.execute("""SELECT object_path FROM provider_identity_documents
                            WHERE application_id=?""", (app["id"],)).fetchone()
        if old:
            storage.queue_delete(db, old["object_path"])
            db.execute("""UPDATE provider_identity_documents SET object_path=?,document_type=?,
                content_type=?,size_bytes=?,status='pending_review',uploaded_at=?,reviewed_at=NULL,
                reviewer_id=NULL,review_reason='',delete_after=NULL WHERE application_id=?""",
                       (final_path, pending["document_type"], pending["content_type"],
                        pending["size_bytes"], now, app["id"]))
            action = "resubmitted"
        else:
            db.execute("""INSERT INTO provider_identity_documents
                (application_id,user_id,object_path,document_type,content_type,size_bytes,status,uploaded_at)
                VALUES (?,?,?,?,?,?,'pending_review',?)""",
                       (app["id"], app["user_id"], final_path, pending["document_type"],
                        pending["content_type"], pending["size_bytes"], now))
            action = "uploaded"
        db.execute("""UPDATE provider_applications SET status='submitted',draft_expires_at=NULL,
                      reviewed_at=NULL,reviewer_id=NULL,review_reason='' WHERE id=?""", (app["id"],))
        db.execute("""INSERT INTO provider_document_access_log(application_id,actor_id,action,created_at)
                      VALUES (?,?,?,?)""", (app["id"], app["user_id"], action, now))
        storage.queue_delete(db, pending["object_path"], pending["expires_at"])
        db.execute("DELETE FROM provider_application_uploads WHERE id=?", (upload_id,))
        db.execute("DELETE FROM storage_deletions WHERE object_path=?", (final_path,))
    return jsonify(status="submitted", message="Application submitted. The Sajilo owner will review your details.")


@provider_applications.post("/provider-applications/withdraw")
def withdraw_application():
    data = body()
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        app = token_row(db, data.get("application_token"), lock=True)
        if app["status"] not in ("draft", "submitted", "needs_resubmission"):
            raise APIError("This application can no longer be withdrawn here. Contact Sajilo support.", 409)
        if db.execute("SELECT 1 FROM bookings WHERE provider_id=? AND status IN ('Approved','Accepted') LIMIT 1",
                      (app["user_id"],)).fetchone():
            raise APIError("Contact Sajilo support to withdraw an application with assigned jobs.", 409)
        now = int(time.time())
        document = db.execute("SELECT object_path FROM provider_identity_documents WHERE application_id=?",
                              (app["id"],)).fetchone()
        if document:
            storage.queue_delete(db, document["object_path"])
        for upload in db.execute("SELECT object_path,expires_at FROM provider_application_uploads WHERE application_id=?",
                                 (app["id"],)).fetchall():
            storage.queue_delete(db, upload["object_path"], upload["expires_at"])
        db.execute("""INSERT INTO provider_document_access_log(application_id,actor_id,action,created_at)
                      VALUES (?,?,'withdrawn',?)""", (app["id"], app["user_id"], now))
        db.execute("DELETE FROM provider_profiles WHERE user_id=?", (app["user_id"],))
        db.execute("DELETE FROM users WHERE id=? AND role='provider' AND status='pending'", (app["user_id"],))
    storage.cleanup(db)
    return jsonify(message="Application withdrawn. Private document deletion is queued.")


@provider_applications.get("/owner/providers/<int:provider_id>/identity-document")
@require_role("admin")
def download_identity_document(provider_id):
    row = get_db().execute("""SELECT a.id AS application_id,d.object_path,d.content_type
        FROM provider_applications a JOIN provider_identity_documents d ON d.application_id=a.id
        WHERE a.user_id=? AND d.status IN ('pending_review','verified','needs_resubmission','rejected')""",
                           (provider_id,)).fetchone()
    if not row:
        raise APIError("Private identity document not found.", 404)
    with get_db() as db:
        db.execute("""INSERT INTO provider_document_access_log(application_id,actor_id,action,created_at)
                      VALUES (?,?,'viewed',?)""", (row["application_id"], g.user["id"], int(time.time())))
    data = storage.download(row["object_path"])
    suffix = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png"}[row["content_type"]]
    response = Response(data, mimetype=row["content_type"])
    response.headers["Content-Disposition"] = f'attachment; filename="provider-id-document.{suffix}"'
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@provider_applications.post("/owner/providers/<int:provider_id>/identity-review")
@require_role("admin")
def review_identity_document(provider_id):
    data = body()
    if set(data) != {"decision", "reason"}:
        raise APIError("Choose a review decision and enter a short reason.")
    decision = data["decision"]
    if decision not in ("verified", "needs_resubmission", "rejected"):
        raise APIError("Choose verified, needs_resubmission or rejected.")
    reason = text(data, "reason", 5, 500)
    if re.search(r"\d{10,}", reason):
        raise APIError("Do not include identity numbers in review notes.")
    db = get_db()
    now = int(time.time())
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT a.*,u.status AS user_status,d.id AS document_id,d.status AS document_status
            FROM provider_applications a JOIN users u ON u.id=a.user_id
            JOIN provider_identity_documents d ON d.application_id=a.id
            WHERE a.user_id=? FOR UPDATE OF a,u,d""", (provider_id,)).fetchone()
        if not row or row["status"] not in ("submitted", "needs_resubmission") or row["document_status"] not in ("pending_review", "needs_resubmission", "verified"):
            raise APIError("There is no document awaiting owner review.", 409)
        if decision == "verified" and row["document_status"] != "pending_review":
            raise APIError("A replacement document must be submitted before it can be reviewed.", 409)
        # A plain manual "verified" decision is not final approval: keep the private
        # document until the provider account decision. Other review decisions get a
        # 90-day appeal/resubmission window.
        delete_after = None if decision == "verified" else now + MAX_REVIEW_DAYS * 24 * 60 * 60
        db.execute("""UPDATE provider_identity_documents SET status=?,reviewed_at=?,reviewer_id=?,
                      review_reason=?,delete_after=? WHERE id=?""",
                   (decision, now, g.user["id"], reason, delete_after, row["document_id"]))
        app_status = "needs_resubmission" if decision == "needs_resubmission" else (
            "rejected" if decision == "rejected" else "submitted")
        db.execute("""UPDATE provider_applications SET status=?,reviewed_at=?,reviewer_id=?,review_reason=?
                      WHERE id=?""", (app_status, now, g.user["id"], reason, row["id"]))
        if decision == "rejected":
            db.execute("UPDATE users SET status='rejected',auth_version=auth_version+1 WHERE id=?",
                       (provider_id,))
        db.execute("""INSERT INTO provider_document_access_log(application_id,actor_id,action,created_at)
                      VALUES (?,?,?,?)""", (row["id"], g.user["id"], decision, now))
    return jsonify(status=app_status, document_status=decision,
                   message={"verified": "ID evidence reviewed by the Sajilo owner; this is not government or background verification.",
                            "needs_resubmission": "A replacement document has been requested.",
                            "rejected": "Provider application rejected."}[decision])
