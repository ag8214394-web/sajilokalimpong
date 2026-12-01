"""Send WhatsApp OTP template messages through the Replit WhatsApp Business connector (Meta Cloud API)."""
import json
import logging
import os
import re
import subprocess
import urllib.error
import urllib.request
from .whatsapp_tracking import record_message

log = logging.getLogger("sajilo.whatsapp")
TEMPLATE = os.environ.get("WHATSAPP_OTP_TEMPLATE", "sajilo_login_code")
GRAPH = "v23.0"


def configured():
    return bool(os.environ.get("WHATSAPP_PHONE_NUMBER_ID"))


def _audience():
    host = os.environ.get("REPLIT_CONNECTORS_HOSTNAME", "connectors.replit.com")
    return host if host.startswith("http") else f"https://{host}"


def _identity_headers():
    deployed = any(os.environ.get(k) for k in ("REPLIT_DEPLOYMENT_ID", "REPLIT_DEPLOYMENT_ENVIRONMENT", "WEB_REPL_RENEWAL"))
    token = None
    try:
        token = subprocess.run([os.environ.get("REPLIT_CLI", "replit"), "identity", "create", "--audience", _audience()],
                               capture_output=True, text=True, timeout=5, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        if deployed:
            req = urllib.request.Request("http://127.0.0.1:1105/getIdentityToken", method="POST",
                                         data=json.dumps({"audience": _audience()}).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as r:
                token = json.load(r)["identityToken"].strip()
    if deployed and token:
        return {"X-Replit-Token": f"depl {token}"}
    if token:
        return {"Replit-Authentication": f"Bearer {token}"}
    if os.environ.get("REPL_IDENTITY"):
        return {"X-Replit-Token": f"repl {os.environ['REPL_IDENTITY']}"}
    raise RuntimeError("No Replit identity available")


def send_otp(phone_digits, code):
    """phone_digits like 917407100175. Returns True when Meta accepted the message."""
    payload = {
        "messaging_product": "whatsapp", "to": phone_digits, "type": "template",
        "template": {"name": TEMPLATE, "language": {"code": "en"}, "components": [
            {"type": "body", "parameters": [{"type": "text", "text": code}]},
            {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": code}]},
        ]},
    }
    url = f"{_audience()}/api/v2/proxy/{GRAPH}/{os.environ['WHATSAPP_PHONE_NUMBER_ID']}/messages"
    try:
        req = urllib.request.Request(url, method="POST", data=json.dumps(payload).encode(), headers={
            "Content-Type": "application/json", "Accept": "application/json",
            "Connector-Name": "whatsapp-business", **_identity_headers()})
        with urllib.request.urlopen(req, timeout=15):
            return True
    except urllib.error.HTTPError as e:
        log.error("WhatsApp OTP rejected: %s %s", e.code, e.read()[:300])
    except Exception as e:  # network/identity problems must not break the request
        log.error("WhatsApp OTP failed: %s", e)
    return False


UPDATE_TEMPLATE = os.environ.get("WHATSAPP_UPDATE_TEMPLATE", "sajilo_booking_update")
UPDATE_LANGUAGE = os.environ.get("WHATSAPP_UPDATE_LANGUAGE", "en")


def update_template_ready(template, headers):
    """Check the auto-activation target on each send, never guess approval."""
    template_id = os.environ.get("WHATSAPP_UPDATE_TEMPLATE_ID")
    if not template_id or template["template_name"] != UPDATE_TEMPLATE:
        # Keep manually configured admin templates independent of this target.
        return True
    url = f"{_audience()}/api/v2/proxy/{GRAPH}/{template_id}?fields=name,status,language"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as response:
        approved = json.load(response)
    ready = (
        approved.get("status") == "APPROVED"
        and approved.get("name") == template["template_name"]
        and approved.get("language") == template["language"]
    )
    if not ready:
        log.warning("WhatsApp booking update skipped: selected template is not approved "
                    "with the configured name and language (status=%s)", approved.get("status", "unknown"))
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
            headers = {
                "Content-Type": "application/json", "Accept": "application/json",
                "Connector-Name": "whatsapp-business", **_identity_headers(),
            }
            if not update_template_ready(template, headers):
                audit(status="skipped", error_message="Template not approved with the configured name and language.")
                return
            payload = {"messaging_product": "whatsapp", "to": phone_digits, "type": "template",
                       "template": {"name": template["template_name"], "language": {"code": template["language"]}, "components": [
                           {"type": "body", "parameters": [{"type": "text", "text": message[:500]}]}]}}
            url = f"{_audience()}/api/v2/proxy/{GRAPH}/{os.environ['WHATSAPP_PHONE_NUMBER_ID']}/messages"
            req = urllib.request.Request(url, method="POST", data=json.dumps(payload).encode(), headers=headers)
            with urllib.request.urlopen(req, timeout=15) as response:
                result = json.load(response)
            messages = result.get("messages", [])
            mid = messages[0].get("id") if messages and isinstance(messages[0], dict) else None
            if not isinstance(mid, str) or not mid.startswith("wamid."):
                audit(status="unknown", error_message="Meta returned no usable message ID; delivery is unknown.")
                return
            audit(status="accepted", message_id=mid)
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                error = json.loads(raw).get("error", {})
                details = error.get("error_data") or {}
                reason = details.get("details") or error.get("message")
                code = error.get("code", e.code)
            except (ValueError, AttributeError, TypeError):
                reason, code = "Meta rejected the request.", e.code
            audit(status="failed", error_code=code, error_message=reason)
            log.error("WhatsApp update rejected: HTTP %s, Meta code %s", e.code, code)
        except Exception as e:
            audit(status="unknown", error_message="Send or approval check failed; delivery is unconfirmed. Check server logs.")
            log.error("WhatsApp update failed: %s", e)
    threading.Thread(target=run, daemon=True).start()
