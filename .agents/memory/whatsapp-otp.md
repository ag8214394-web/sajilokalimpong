---
name: WhatsApp OTP and notifications
description: How Sajilo sends WhatsApp codes/updates and what Meta setup is still missing
---
Sending goes through Replit's whatsapp-business connector proxy using raw HTTP (server/whatsapp.py); the Python SDK package is not installable.
After reauthorization, the configured phone number was readable and associated with the expected WABA, but the WABA template list contained only `hello_world`; the requested booking template was absent. The integration can later be removed, so recheck its status before using it.
**Why:** the app requires the exact approved template name and language to exist on the same WABA as the sender; a successful phone-number lookup alone does not verify message delivery.
**How to apply:** check that the configured template is listed as `APPROVED` on the sender's WABA before expecting booking updates. Admin can now update the saved booking-template name in Sajilo settings. Failures must not block bookings.
