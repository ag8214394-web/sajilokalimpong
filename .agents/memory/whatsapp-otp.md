---
name: WhatsApp OTP and notifications
description: How Sajilo sends WhatsApp codes/updates and what Meta setup is still missing
---
Sending goes through Replit's whatsapp-business connector proxy using raw HTTP (server/whatsapp.py); the Python SDK package is not installable.
Templates used: sajilo_login_code (AUTHENTICATION, submitted) and sajilo_booking_update (UTILITY, could not be created: Meta restricted the test WABA).
**Why:** the connected number is Meta's test number; it can only message allow-listed recipients (max 5). Real users need the owner's own registered number + new WHATSAPP_PHONE_NUMBER_ID.
**How to apply:** failures are logged, never block requests; admin-issued reset code remains the fallback.
