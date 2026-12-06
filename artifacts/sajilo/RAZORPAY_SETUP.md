# Razorpay setup for Sajilo

New service requests are quote-first: the owner assigns an approved provider, enters the final price and creates a hosted Razorpay Payment Link. The customer receives that link through WhatsApp only if they opted in, and can also open it from My bookings. Provider membership checkout remains separate; memberships do not auto-renew.

## Secure credentials

Add these values through Replit Secrets, not a `.env` file or source code:

- `RAZORPAY_KEY_ID`
- `RAZORPAY_KEY_SECRET`
- `RAZORPAY_WEBHOOK_SECRET`

The key ID and key secret must come from the same Razorpay mode (Test or Live). The webhook secret is a separate value created when setting up the webhook in Razorpay. Keep all three private. If a key or secret was included in an uploaded file or message, revoke it and generate a replacement before testing.

## Configure Razorpay webhook

In Razorpay Dashboard, open **Account & Settings → Webhooks** and add:

`https://sajilokalimpong.com/sajilo-api/payments/webhook`

Choose the events `payment.captured`, `payment.failed`, `payment_link.paid`, `payment_link.cancelled` and `payment_link.expired`. Create a new webhook secret and save the exact same value as `RAZORPAY_WEBHOOK_SECRET` in Replit Secrets. This secret is not the API key secret.

The handler validates the signature against the raw request body and ignores unknown orders or links. Duplicate capture events do not activate a booking or membership twice. `payment_link.paid` records a booking as paid only when the signed event matches the approved INR amount; mismatches are held for owner review.

## Payment behavior

- A new booking starts as `Pending Quote`, with no charged category base price. No customer payment is available until the owner approves a final quote and creates a Payment Link.
- Customers pay the approved amount from the hosted Razorpay link. The link appears in My bookings; WhatsApp is sent only when the customer opted in and the approved template is configured.
- Legacy Razorpay order checkout remains available only for previously approved bookings without a quote Payment Link.
- Approved providers can pay the currently configured monthly or annual membership fee. A verified capture activates the selected membership period.
- Razorpay requests use integer INR paise. Sajilo confirms payment-link settlement from a signed webhook before updating the booking.
- Recent online transactions appear in **Owner Desk → Online payments**. A captured payment that cannot safely be applied is marked `paid_conflict` for owner review.
- Refunds are not issued automatically. Review or process refunds in Razorpay Dashboard.

Use Test Mode credentials first. After testing, replace them with a matching Live key pair and finish Razorpay's account activation requirements before accepting live payments.
