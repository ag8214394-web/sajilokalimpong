# WhatsApp delivery tracking

## Before connecting Meta

1. Securely configure `WHATSAPP_APP_SECRET` with the **App Secret** of the Meta app that sends these WhatsApp messages (not its access token).
2. Securely configure `WHATSAPP_WEBHOOK_VERIFY_TOKEN` with a long random value you choose. Enter that same value in Meta's webhook verification form. Do not put either value in code or chat.
3. Set `WHATSAPP_BUSINESS_ACCOUNT_ID` and `WHATSAPP_PHONE_NUMBER_ID` to the intended sender's IDs.
4. Publish the tested code and the development schema addition. Production schema changes use Replit Publish, not startup DDL.

## Meta configuration

Use the app's verified **public production URL**, followed by
`/sajilo-api/whatsapp/webhook`. Never use a development preview URL for a permanent callback.

In the correct Meta app's WhatsApp webhook configuration:

- Set that callback URL and your verification token, then verify and save.
- Subscribe the `messages` webhook field. It carries delivery statuses as well as incoming messages.
- Ensure that app is subscribed to the WhatsApp Business Account used by the sender.
- Do not replace another active callback without checking what depends on it.

The callback answers Meta's GET challenge only for the matching token. POST requests
require a valid `X-Hub-Signature-256` HMAC over the raw request body using the app secret.
No session or CSRF token is needed for this exact route; other API routes retain CSRF checks.
Only statuses for the configured sender (and configured account, when set) are recorded.
Missing credentials fail closed with HTTP 503. Invalid signatures return 403.

## Owner Desk

Open **Settings → WhatsApp delivery tracking**, then **Refresh statuses**.
The list contains up to 50 recent app booking notifications and authenticated Meta status
updates, including message IDs, booking references, masked recipient suffixes, and error details.
No message bodies, secrets, or full recipient phone numbers are stored in this audit table.

- **accepted**: Meta accepted the send request; receipt is not confirmed.
- **sent**: Meta reported the message sent; receipt is not confirmed.
- **delivered / read**: Meta reported delivery / reading.
- **failed**: Meta rejected the send or reported a later failure; inspect the code and reason.
- **unknown**: the send/check result could not be confirmed, for example after a timeout.
- **skipped**: the selected automatic template was not approved in the configured language.

Duplicate callbacks update one record. Older/lower delivery states do not overwrite
delivered/read. A callback arriving before the send response is merged with its message ID.
Delivery tracking is diagnostic; it does not itself remove account, billing, verification,
or recipient restrictions, and it cannot fetch historical failures from the send-only API.

## API

- `GET /sajilo-api/whatsapp/webhook`: Meta verification challenge.
- `POST /sajilo-api/whatsapp/webhook`: signature-authenticated status callbacks.
- `GET /sajilo-api/owner/whatsapp-delivery`: admin-only JSON report with
  `webhook_credentials_configured`, `last_status_received_at` (Unix seconds or null),
  and `messages`. This reports configured secrets, not proof of Meta subscription.

No test messages are sent during automated checks.
