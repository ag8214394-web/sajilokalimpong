# WhatsApp Cloud API setup and delivery tracking

## Credentials and IDs

1. Store `WHATSAPP_APP_SECRET` as a Replit Secret. Use the **App Secret** from the Meta app that owns the webhook, not its access token.
2. Store a long random `WHATSAPP_WEBHOOK_VERIFY_TOKEN` as a Replit Secret. Enter that same value in Meta's webhook verification form. Never put either value in code or chat.
3. Set `WHATSAPP_BUSINESS_ACCOUNT_ID` and `WHATSAPP_PHONE_NUMBER_ID` as shared environment variables for the intended sender.
4. Set `WHATSAPP_UPDATE_TEMPLATE` and `WHATSAPP_UPDATE_LANGUAGE` to the exact approved booking-template name and language. `WHATSAPP_UPDATE_TEMPLATE_ID` is used to check the configured template's approval in Meta.
5. The WhatsApp Business Replit integration manages the Graph API access token for application sends; do not copy a long-lived access token into app code or ordinary environment variables. If the connector returns 401, reconnect or update it under Replit Integrations.
6. Apply the development schema update, then publish through Replit's Publish flow to carry it to production. Do not run startup DDL against production.

## Meta configuration

Use the app's verified **public production URL**, followed by
`/sajilo-api/whatsapp/webhook`. Never use a development preview URL for a permanent callback.

In the correct Meta app's WhatsApp webhook configuration:

- Set that callback URL and your verification token, then verify and save.
- Subscribe the `messages` webhook field. It carries incoming messages and outgoing delivery statuses.
- Ensure that app is subscribed to the WhatsApp Business Account used by the sender.
- Do not replace another active callback without checking what depends on it.

The callback answers Meta's GET challenge only for the matching token. POST requests
require a valid `X-Hub-Signature-256` HMAC over the raw request body using the app secret.
No session or CSRF token is needed for this exact route; other API routes retain CSRF checks.
Incoming message events and sent/delivered/read/failed statuses are recorded only for the configured sender and WABA. Incoming message bodies are deliberately not stored; only message ID/type/time and the sender's last four digits are retained. Sajilo does not automatically reply to incoming messages.
Missing credentials fail closed with HTTP 503. Invalid signatures return 403.

## Booking message triggers

Customers must opt in to WhatsApp updates on the booking form. The app sends the configured approved template when it receives a booking request and when booking status updates are made. A send is asynchronous: Meta acceptance is not proof of delivery. The template must be approved in the exact configured language and match the app's one-body-variable payload.

## Owner Desk

Open **Settings → WhatsApp delivery tracking**, then **Refresh statuses**.
The list contains up to 50 recent app booking notifications, inbound message metadata, and
authenticated Meta status updates, including message IDs, booking references, message types,
masked sender/recipient suffixes, and error details. No message bodies, secrets, or full phone
numbers are stored in this audit table.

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
- `POST /sajilo-api/whatsapp/webhook`: signature-authenticated inbound message and status callbacks.
- `GET /sajilo-api/owner/whatsapp-delivery`: admin-only JSON report with
  `webhook_credentials_configured`, `last_webhook_received_at` (Unix seconds or null),
  and `messages`. This reports whether required secrets and IDs are present, never
  their values; it does not prove Meta subscription or connector authorization.

No test messages are sent during automated checks.
