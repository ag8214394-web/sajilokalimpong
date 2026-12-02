---
name: WhatsApp OTP and notifications
description: How Sajilo sends WhatsApp codes/updates and what Meta setup is still missing
---
Sending goes through Replit's whatsapp-business connector proxy using raw HTTP (server/whatsapp.py); the Python SDK package is not installable.
Do not conclude a template does not exist solely from the WABA template listing. A template shown in the user's screenshot was readable by its template ID as APPROVED even when absent from that listing.
**Why:** listing results and direct template lookup disagreed; actual send errors also showed an exact-language mismatch (`en` versus `en_US`). Neither a phone lookup nor an approved template lookup proves delivery.
**How to apply:** verify template ID, exact language and sender, then use a consented test send to distinguish acceptance from delivery. Do not infer the correct language from English display text. Failures must not block bookings. A template saying “confirmed” must not be used as a pending-request receipt.

The owner wants the new booking-notification template activated automatically after Meta approval, without asking them again.
**Why:** the user explicitly requested this.
**How to apply:** retain approval-gated automatic use for booking updates; distinguish this from sending an unsolicited test or replaying historical notifications.

For accepted-but-undelivered WhatsApp messages, inspect the sender and WABA `health_status` before requesting more screenshots or sending another test.
**Why:** a CONNECTED phone, APPROVED account review and APPROVED template coexisted with a BLOCKED messaging health status caused by a payment-method error. Account review approval is not business verification.
**How to apply:** inspect each entity's `can_send_message` and error details. Separate hard blocks (such as WABA payment errors) from LIMITED business verification or display-name status; never claim an unrelated SIP/calling warning blocks template delivery.

The Replit WhatsApp integration can report `ready` while Meta rejects its stored token with code 190/subcode 463; this connection's reauthorization context reported `canReconnect: false`.
**Why:** direct Graph API reads and the app's send logs both showed an expired Meta token despite the integration appearing ready.
**How to apply:** verify with a live Graph API call, then direct the owner to reconnect or update the WhatsApp credential in Replit Integrations when no in-chat reauthorization is available.
