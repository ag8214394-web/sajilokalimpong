"""Send WhatsApp OTP template messages through the Replit WhatsApp Business connector (Meta Cloud API)."""
import json
import logging
import os
import subprocess
import urllib.error
import urllib.request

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


def send_update(phone_digits, message):
    """Best-effort booking status message (template with one text variable). Runs in the background."""
    if not configured() or not phone_digits:
        return
    import threading

    def run():
        payload = {"messaging_product": "whatsapp", "to": phone_digits, "type": "template",
                   "template": {"name": UPDATE_TEMPLATE, "language": {"code": UPDATE_LANGUAGE}, "components": [
                       {"type": "body", "parameters": [{"type": "text", "text": message[:500]}]}]}}
        url = f"{_audience()}/api/v2/proxy/{GRAPH}/{os.environ['WHATSAPP_PHONE_NUMBER_ID']}/messages"
        try:
            req = urllib.request.Request(url, method="POST", data=json.dumps(payload).encode(), headers={
                "Content-Type": "application/json", "Accept": "application/json",
                "Connector-Name": "whatsapp-business", **_identity_headers()})
            urllib.request.urlopen(req, timeout=15).close()
        except urllib.error.HTTPError as e:
            log.error("WhatsApp update rejected: %s %s", e.code, e.read()[:300])
        except Exception as e:
            log.error("WhatsApp update failed: %s", e)
    threading.Thread(target=run, daemon=True).start()
