"""Meta webhook: verify the challenge and authenticate raw POST bytes with the app secret."""
import hashlib
import hmac
import json
import os
import time
from flask import Blueprint, Response, jsonify, request
from .database import get_db
from .security import APIError
from .whatsapp_tracking import record_message

whatsapp_webhook = Blueprint("whatsapp_webhook", __name__, url_prefix="/sajilo-api/whatsapp")


@whatsapp_webhook.get("/webhook")
def verify():
    token = os.environ.get("WHATSAPP_WEBHOOK_VERIFY_TOKEN")
    if not token or not 32 <= len(token) <= 256:
        raise APIError("WhatsApp webhook verification is not configured.", 503)
    supplied = request.args.get("hub.verify_token", "")
    if (request.args.get("hub.mode") != "subscribe" or len(supplied) > 256
            or not hmac.compare_digest(supplied.encode(), token.encode())):
        raise APIError("Webhook verification failed.", 403)
    challenge = request.args.get("hub.challenge", "")
    if not challenge.isascii() or not challenge.isdigit() or len(challenge) > 200:
        raise APIError("Invalid verification challenge.")
    return Response(challenge, mimetype="text/plain")


@whatsapp_webhook.post("/webhook")
def receive():
    secret = os.environ.get("WHATSAPP_APP_SECRET")
    verify_token = os.environ.get("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "")
    sender = os.environ.get("WHATSAPP_PHONE_NUMBER_ID")
    account = os.environ.get("WHATSAPP_BUSINESS_ACCOUNT_ID")
    if not secret or not 32 <= len(verify_token) <= 256 or not sender or not account:
        raise APIError("WhatsApp webhook authentication is not configured.", 503)
    request.max_content_length = 256 * 1024
    raw = request.get_data()
    expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    supplied = request.headers.get("X-Hub-Signature-256", "")
    if not hmac.compare_digest(expected.encode(), supplied.encode()):
        raise APIError("Invalid webhook signature.", 403)
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise APIError("Invalid webhook JSON.")
    if not isinstance(data, dict) or data.get("object") != "whatsapp_business_account":
        raise APIError("Invalid WhatsApp webhook object.")
    entries = data.get("entry", [])
    if not isinstance(entries, list):
        raise APIError("Invalid webhook entries.")
    processed = 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("id")) != account:
            continue
        changes = entry.get("changes", [])
        if not isinstance(changes, list):
            continue
        for change in changes:
            if not isinstance(change, dict) or change.get("field") != "messages":
                continue
            value = change.get("value")
            if not isinstance(value, dict):
                continue
            metadata = value.get("metadata", {})
            if not isinstance(metadata, dict) or str(metadata.get("phone_number_id")) != sender:
                continue
            incoming = value.get("messages", [])
            if isinstance(incoming, list):
                for event in incoming:
                    if not isinstance(event, dict):
                        continue
                    mid, origin = event.get("id"), event.get("from")
                    if (not isinstance(mid, str) or not mid.startswith("wamid.") or len(mid) > 512
                            or not isinstance(origin, str) or not origin.isascii()
                            or not origin.isdigit() or not 7 <= len(origin) <= 20):
                        continue
                    try:
                        timestamp = int(event["timestamp"])
                        if not 0 <= timestamp < 2**63:
                            continue
                    except (KeyError, TypeError, ValueError, OverflowError):
                        continue
                    kind = event.get("type")
                    if not isinstance(kind, str) or not kind.isascii():
                        kind = "other"
                    kind = kind.lower()[:30]
                    record_message(
                        message_id=mid, status="received", recipient=origin, timestamp=timestamp,
                        source="webhook", direction="inbound", message_type=kind,
                    )
                    processed += 1
            statuses = value.get("statuses", [])
            if not isinstance(statuses, list):
                continue
            for event in statuses:
                if not isinstance(event, dict):
                    continue
                status, mid = event.get("status"), event.get("id")
                if status not in ("sent", "delivered", "read", "failed"):
                    continue
                if not isinstance(mid, str) or not mid.startswith("wamid.") or len(mid) > 512:
                    continue
                try:
                    timestamp = int(event["timestamp"])
                    if not 0 <= timestamp < 2**63:
                        continue
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
                errors = event.get("errors") or []
                error = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
                details = error.get("error_data")
                details = details.get("details") if isinstance(details, dict) else None
                record_message(
                    message_id=mid, status=status, recipient=event.get("recipient_id") or "",
                    timestamp=timestamp, source="webhook",
                    error_code=error.get("code") if status == "failed" else None,
                    error_message=(details or error.get("message") or error.get("title")) if status == "failed" else None,
                )
                processed += 1
    if processed:
        with get_db() as db:
            db.execute("""INSERT INTO settings(key,value) VALUES ('whatsapp_last_webhook_at',?)
                          ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value""", (str(int(time.time())),))
    return jsonify(received=True)
