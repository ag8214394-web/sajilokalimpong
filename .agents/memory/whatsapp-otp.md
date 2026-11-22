---
name: WhatsApp OTP and notifications
description: How Sajilo sends WhatsApp codes/updates and what Meta setup is still missing
---
Sending goes through Replit's whatsapp-business connector proxy using raw HTTP (server/whatsapp.py); the Python SDK package is not installable.
The owner reports that Sajilo's registered sender and approved booking template are ready. The configured Meta Graph API requests currently return 401 for the sender/WABA.
**Why:** the Replit WhatsApp connection may still be authorized for a different Meta account or lack access to this sender; do not assume messages can be delivered until verified.
**How to apply:** after reconnecting the WhatsApp Business integration with the Meta account that owns the sender, verify read access to the phone number and that the exact template name/language is APPROVED before claiming delivery works. Failures are logged and never block bookings.
