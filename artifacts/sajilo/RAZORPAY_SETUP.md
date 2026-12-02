# Razorpay setup for Sajilo

Sajilo supports one-time online payments for approved booking prices and the owner-configured monthly or annual provider membership fees. Membership periods do not auto-renew.

## Secure credentials

Add these values through Replit Secrets, not a `.env` file or source code:

- `RAZORPAY_KEY_ID`
- `RAZORPAY_KEY_SECRET`
- `RAZORPAY_WEBHOOK_SECRET`

The key ID and key secret must come from the same Razorpay mode (Test or Live). The webhook secret is a separate value created when setting up the webhook in Razorpay. Keep all three private. If a key or secret was included in an uploaded file or message, revoke it and generate a replacement before testing.

## Configure Razorpay webhook

In Razorpay Dashboard, open **Account & Settings → Webhooks** and add:

`https://sajilokalimpong.com/sajilo-api/payments/webhook`

Choose the events `payment.captured` and `payment.failed`. Create a new webhook secret and save the exact same value as `RAZORPAY_WEBHOOK_SECRET` in Replit Secrets. This secret is not the API key secret.

The handler validates the signature against the raw request body and ignores unknown orders. Duplicate capture events do not activate a booking or membership twice.

## Payment behavior

- Customers can pay only for their own Approved, Accepted or Completed booking after the owner has set a final price. The indicative category price cannot be charged as a substitute.
- Approved providers can pay the currently configured monthly or annual membership fee. A verified capture activates the selected membership period.
- Razorpay's server creates every order in INR paise. Sajilo verifies the checkout HMAC and confirms the payment is captured before updating booking or membership records.
- Recent online transactions appear in **Owner Desk → Online payments**. A captured payment that cannot safely be applied is marked `paid_conflict` for owner review.
- Refunds are not issued automatically. Review or process refunds in Razorpay Dashboard.

Use Test Mode credentials first. After testing, replace them with a matching Live key pair and finish Razorpay's account activation requirements before accepting live payments.
