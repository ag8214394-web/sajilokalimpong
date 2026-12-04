"""Send WhatsApp messages through the Replit WhatsApp Business connectors SDK."""
import json
import logging
import os
import re
import subprocess
import urllib.parse
from pathlib import Path
from .whatsapp_tracking import record_message

log = logging.getLogger("sajilo.whatsapp")
TEMPLATE = os.environ.get("WHATSAPP_OTP_TEMPLATE", "sajilo_login_code")
GRAPH = "v23.0"


def configured():
    return bool(os.environ.get("WHATSAPP_PHONE_NUMBER_ID"))


class WhatsAppAPIError(RuntimeError):
    def __init__(self, status, payload):
        error = payload.get("error", {}) if isinstance(payload, dict) else {}
        details = error.get("error_data") if isinstance(error, dict) else None
        self.status = status
        self.code = error.get("code", status) if isinstance(error, dict) else status
        self.reason = (
            (details.get("details") if isinstance(details, dict) else None)
            or (error.get("message") if isinstance(error, dict) else None)
            or "WhatsApp Business API rejected the request."
        )
        super().__init__(f"WhatsApp Business API request failed (HTTP {status}).")


def _connector_request(path, *, method="GET", body=None, headers=None):
    """Use the managed SDK so identity and connector authorization stay platform-managed."""
    request = {"path": path, "method": method, "headers": headers or {}}
    if body is not None:
        request["body"] = body
    result = subprocess.run(
        ["node", str(Path(__file__).with_name("whatsapp_connector.mjs"))],
        input=json.dumps(request), text=True, capture_output=True, timeout=25, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("Replit WhatsApp connector request failed.")
    try:
        response = json.loads(result.stdout)
        payload = json.loads(response.get("body") or "{}")
        status = int(response["status"])
    except (ValueError, TypeError, KeyError, AttributeError):
        raise RuntimeError("Replit WhatsApp connector returned an invalid response.")
    if not 200 <= status < 300:
        raise WhatsAppAPIError(status, payload)
    return payload


def send_otp(phone_digits, code):
    """phone_digits like 917407100175. Returns True when Meta accepted the message."""
    payload = {
        "messaging_product": "whatsapp", "to": phone_digits, "type": "template",
        "template": {"name": TEMPLATE, "language": {"code": "en"}, "components": [
            {"type": "body", "parameters": [{"type": "text", "text": code}]},
            {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": code}]},
        ]},
    }
    try:
        _connector_request(f"/{GRAPH}/{os.environ['WHATSAPP_PHONE_NUMBER_ID']}/messages",
                           method="POST", body=payload)
        return True
    except WhatsAppAPIError as e:
        log.error("WhatsApp OTP rejected: HTTP %s, Meta code %s", e.status, e.code)
    except Exception as e:  # network/identity problems must not break the request
        log.error("WhatsApp OTP failed: %s", e)
    return False


UPDATE_TEMPLATE = os.environ.get("WHATSAPP_UPDATE_TEMPLATE", "sajilo_booking_update")
UPDATE_LANGUAGE = os.environ.get("WHATSAPP_UPDATE_LANGUAGE", "en")


def update_template_ready(template):
    """Check that the exact selected WABA template is approved and fits our payload."""
    template_id = os.environ.get("WHATSAPP_UPDATE_TEMPLATE_ID")
    account = os.environ.get("WHATSAPP_BUSINESS_ACCOUNT_ID")
    if not account:
        log.warning("WhatsApp booking update skipped: business account ID is not configured.")
        return False
    use_id = bool(template_id and template["template_name"] == UPDATE_TEMPLATE
                  and template["language"] == UPDATE_LANGUAGE)
    if use_id:
        path = f"{urllib.parse.quote(template_id, safe='')}?fields=name,status,language,components"
    else:
        query = urllib.parse.urlencode({
            "name": template["template_name"],
            "fields": "name,status,language,components",
            "limit": "20",
        })
        path = f"{urllib.parse.quote(account, safe='')}/message_templates?{query}"
    result = _connector_request(f"/{GRAPH}/{path}")
    if use_id:
        candidates = [result] if isinstance(result, dict) else []
    else:
        candidates = result.get("data", []) if isinstance(result, dict) else []
    approved = next((item for item in candidates if isinstance(item, dict)
                     and item.get("status") == "APPROVED"
                     and item.get("name") == template["template_name"]
                     and item.get("language") == template["language"]), None)
    components = approved.get("components", []) if approved else []
    body_text = next((item.get("text") for item in components
                      if isinstance(item, dict) and item.get("type") == "BODY"
                      and isinstance(item.get("text"), str)), "")
    body_variables = set(re.findall(r"\{\{\s*([1-9][0-9]*)\s*\}\}", body_text))
    ready = approved is not None and len(body_variables) == 1
    if not ready:
        status = next((item.get("status") for item in candidates if isinstance(item, dict)
                       and item.get("name") == template["template_name"]
                       and item.get("language") == template["language"]), "unknown")
        reason = "not approved in the configured language" if approved is None else "does not have exactly one body variable"
        log.warning("WhatsApp booking update skipped: selected template %s (status=%s)", reason, status)
    return ready


def update_config(db=None):
    """Return the admin-selected update template, falling back to environment defaults."""
    if db is None:
        from .database import connect
        with connect() as connection:
            rows = connection.execute(
                "SELECT key,value FROM settings WHERE key IN ('whatsapp_update_template','whatsapp_update_language')"
            ).fetchall()
    else:
        rows = db.execute(
            "SELECT key,value FROM settings WHERE key IN ('whatsapp_update_template','whatsapp_update_language')"
        ).fetchall()
    settings = {row["key"]: row["value"] for row in rows}
    return {
        "template_name": settings.get("whatsapp_update_template") or UPDATE_TEMPLATE,
        "language": settings.get("whatsapp_update_language") or UPDATE_LANGUAGE,
    }


def send_update(phone_digits, message):
    """Best-effort booking status message (template with one text variable). Runs in the background."""
    if not configured() or not phone_digits:
        return
    import threading

    def run():
        template = None
        reference_match = re.search(r"\bSJL-\d+\b", message)
        reference = reference_match.group(0) if reference_match else None

        def audit(**kwargs):
            try:
                record_message(recipient=phone_digits, reference=reference,
                               template=template["template_name"] if template else None, **kwargs)
            except Exception:
                # An audit outage must not prevent a notification or break a booking.
                log.exception("Could not record WhatsApp notification status")

        try:
            template = update_config()
            if not update_template_ready(template):
                audit(status="skipped", error_message="Template not approved with the configured name and language.")
                return
            payload = {"messaging_product": "whatsapp", "to": phone_digits, "type": "template",
                       "template": {"name": template["template_name"], "language": {"code": template["language"]}, "components": [
                           {"type": "body", "parameters": [{"type": "text", "text": message[:500]}]}]}}
            result = _connector_request(
                f"/{GRAPH}/{os.environ['WHATSAPP_PHONE_NUMBER_ID']}/messages",
                method="POST", body=payload,
            )
            messages = result.get("messages", [])
            mid = messages[0].get("id") if messages and isinstance(messages[0], dict) else None
            if not isinstance(mid, str) or not mid.startswith("wamid."):
                audit(status="unknown", error_message="Meta returned no usable message ID; delivery is unknown.")
                return
            audit(status="accepted", message_id=mid)
        except WhatsAppAPIError as e:
            audit(status="failed", error_code=e.code, error_message=e.reason)
            log.error("WhatsApp update rejected: HTTP %s, Meta code %s", e.status, e.code)
        except Exception as e:
            audit(status="unknown", error_message="Send or approval check failed; delivery is unconfirmed. Check server logs.")
            log.error("WhatsApp update failed: %s", e)
    threading.Thread(target=run, daemon=True).start()
