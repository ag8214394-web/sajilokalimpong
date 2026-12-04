"""Minimal notification audit data; never persist message bodies or full phone numbers."""
import time
import uuid
from .database import connect

RANKS = {
    "unknown": 0, "skipped": 0, "received": 1, "accepted": 1,
    "sent": 2, "failed": 3, "delivered": 4, "read": 5,
}


def record_message(*, status, message_id=None, recipient="", template=None,
                   reference=None, error_code=None, error_message=None, timestamp=None,
                   source="app", direction="outbound", message_type=None):
    now = int(time.time())
    event_time = now if timestamp is None else timestamp
    if direction not in ("inbound", "outbound"):
        raise ValueError("Invalid WhatsApp message direction.")
    # Higher delivery states never regress, including when callbacks race with the send response.
    with connect() as db:
        db.execute("""
            INSERT INTO whatsapp_messages
                (id,booking_reference,recipient_suffix,template_name,direction,message_type,status,status_rank,
                 error_code,error_message,created_at,updated_at,source)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT (id) DO UPDATE SET
                booking_reference=COALESCE(EXCLUDED.booking_reference,whatsapp_messages.booking_reference),
                template_name=COALESCE(EXCLUDED.template_name,whatsapp_messages.template_name),
                direction=EXCLUDED.direction,
                message_type=COALESCE(EXCLUDED.message_type,whatsapp_messages.message_type),
                recipient_suffix=CASE WHEN EXCLUDED.recipient_suffix<>'' THEN EXCLUDED.recipient_suffix
                                      ELSE whatsapp_messages.recipient_suffix END,
                status=CASE WHEN EXCLUDED.status_rank>=whatsapp_messages.status_rank
                            THEN EXCLUDED.status ELSE whatsapp_messages.status END,
                error_code=CASE WHEN EXCLUDED.status_rank>=whatsapp_messages.status_rank
                               THEN EXCLUDED.error_code ELSE whatsapp_messages.error_code END,
                error_message=CASE WHEN EXCLUDED.status_rank>=whatsapp_messages.status_rank
                                  THEN EXCLUDED.error_message ELSE whatsapp_messages.error_message END,
                updated_at=CASE WHEN EXCLUDED.status_rank>whatsapp_messages.status_rank THEN EXCLUDED.updated_at
                                WHEN EXCLUDED.status_rank=whatsapp_messages.status_rank
                                THEN GREATEST(EXCLUDED.updated_at,whatsapp_messages.updated_at)
                                ELSE whatsapp_messages.updated_at END,
                status_rank=GREATEST(EXCLUDED.status_rank,whatsapp_messages.status_rank),
                source=CASE WHEN EXCLUDED.source='webhook' THEN 'webhook' ELSE whatsapp_messages.source END
        """, (message_id or f"local:{uuid.uuid4().hex}", reference, str(recipient)[-4:],
              template, direction, message_type, status, RANKS[status], str(error_code)[:40] if error_code is not None else None,
              str(error_message)[:1000] if error_message else None, now, event_time, source))


def recent_messages(db):
    rows = db.execute("""
        SELECT id,booking_reference,recipient_suffix,template_name,direction,message_type,status,error_code,error_message,
               created_at,updated_at,source
        FROM whatsapp_messages ORDER BY created_at DESC,id DESC LIMIT 50
    """).fetchall()
    return [dict(row) for row in rows]
