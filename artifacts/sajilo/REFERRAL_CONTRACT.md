# Referral credits contract

Existing Flask/password/PostgreSQL app, root-mounted `/sajilo-api`; no new auth, SDK or gateway.

## Customer UI
- `/rewards` authenticated customer only: own invite link/code, copy and share, program state/terms, pending/credited/reversed/ineligible invitations (anonymous labels), immutable private ledger and credit balance.
- `GET /referrals` returns `{enabled,config,terms,code,invite_path,balance_paise,debt_paise,reserved_paise,invitations,ledger}`. No fabricated rewards. `config:null` initially and enabled false. `invite_path` is `/r/<opaque code>`, build share URL with `location.origin` (current domain, no production URL hardcoding).
- `POST /referrals/code` creates/returns same own code; response same as GET. Link generation allowed inactive, but clearly no new rewards while paused.
- `GET /referrals/signup` public returns `{code,enabled,terms}` for session's pending referral; never a referrer's personal details.
- Referral `/r/<code>` is a real server navigation, storing validated referral in session before redirect to `/signup`; link survives login wall. `GET /referrals/signup?code=<code>` supports SPA handling of a `?ref=` link, validates/stores the code.
- Customer signup sends `referral_code`, `referral_consent:true` and the currently reviewed `referral_program_id`; explicit consent and a matching version are required to attach. Optional code field and current terms shown on signup only, no claiming after registration. Invalid/non-active claim gives clear error, user can remove it and sign up normally.

## Owner
- `/rewards-settings` private admin-only page, linked only to authenticated owner navigation/desk.
- `GET /owner/referrals` => `{enabled,config,terms,summary:{issued_paise,reserved_paise,spent_paise,revoked_paise},recent}`. Recent rows anonymous IDs/references, ledger money in integer paise.
- `PUT /owner/referrals` body `{enabled,policy_ack:true,reward_paise,milestone,expiry_days,max_referrals,earning_cap_paise,qualifying_min_paise,redemption_min_paise,redemption_max_paise,redemption_percent,terms}`.
- Config integer ranges: reward 100..100000000 paise, expiry 1..3650 days, max_referrals 1..10000 lifetime, earning cap at least reward and <=10000000000 paise, minimums 0..100000000, redemption maximum 100..100000000, percent 1..100. Milestone `completed` or `completed_paid`. Terms 20..5000 chars. No invented/pre-enabled defaults; empty inputs until configured.
- `{enabled:false}` alone pauses new attributions; pending accepted invites retain their original version/earned expiry; valid saved redemption limits continue. Full saves create immutable rule versions.
- Published standard terms explain: one new customer per referral, referrer earns only (no signup bonus), no cash withdrawal/transfer, lifetime earning caps, no retroactive awards. Completed-paid milestone uses cash-paid amount minus refunds for minimum; completed milestone uses gross booking price. Any qualifying cancellation/refund invalidates reward; spent invalid reward reduces future available credits. Redeemed credits return at original expiry on booking cancellation or full cash refund (not partial). Cash refunds never automatic. Current published redemption limits apply to future checkouts.

## Payment UI and finance
- `GET /payments/bookings/:id/quote?use_credits=true|false` => `{gross_paise,available_credit_paise,credit_paise,cash_paise,terms}`; own customer only. No gateway call.
- Booking Pay button should open a real reviewed payment choice with gross/credits/cash, explicit Use credits opt-in and terms; recalculate quote on toggle. POST existing `/payments/bookings/:id/order` body `{use_credits:boolean}` (amounts ignored server-side). Quotes may change; returned order is authoritative, show actual breakdown before checkout.
- POST order can return `{status:"paid",zero_cash:true,amount:0,credit_paise,gross_paise}`. Handle BEFORE loading/opening Razorpay; refresh booking and show paid with credits, no gateway order/script.
- Normal checkout response adds `{gross_paise,credit_paise,amount}` (amount = cash). Verify unchanged signed Razorpay flow.
- Booking rows add `credit_paid_paise`, `credit_restored_paise`, `cash_paid_paise` (nullable for historical/offline records), `payment_refunded_paise`. Show honest gross, credits used/returned, cash recorded/refunded. Payment method `Credits` when entirely covered. Payment responses/owner online records add gross_paise/credit_paise.
- Owner cannot edit a paid price or a price while credits reserved; cannot mark Credits/Razorpay unpaid. Cancelled credit-settled/restored bookings cannot be reopened (create new request).
- No live charges, invitations or external WhatsApp sends in tests. In-app ledger only.

## Operational and audit rules
- Credits and allocations, issued grants and rule versions are append-only financial facts. Mutable redemption/referral status is a projection, not a replacement for those facts.
- Reversal debt is repaid permanently using append-only settlement allocations and balanced `settle_in`/`settle_out` ledger entries. Repayment is not temporary netting against an unexpired positive lot: only genuine remaining credit expires, and expiry never reopens repaid principal.
- The owner terms editor reads only `config.terms` (raw additional text); the generated full policy is shown separately, never copied back into the next rule version.
- All quote cleanup, allocation, cancellation, qualification and callback writes serialize through the existing PostgreSQL booking advisory lock.
- PostgreSQL bigint sums are cast back to integer paise before JSON/gateway requests; never pass Decimal money as JSON strings.
- A checkout reserves credits for 15 minutes. Expired/failed reservations are released when that customer next reads Rewards or a quote/starts a payment. Reused live orders preserve their exact original amount. A late capture after release/replacement is flagged for owner review, never charged against a fresh balance.
- Refund facts are signed-webhook only and persisted even if they arrive before the matching capture. They do not initiate a refund. Duplicate refund IDs cannot change amount or payment, and total processed refunds cannot exceed captured cash.
- `/referrals/ledger?before=<own entry ID>` and `/referrals/invitations?before=<own invite ID>` return 50-row pages and `ledger_next`/`invitations_next`; cursors are ownership checked.
- Public signup referral metadata also returns `program_id`; pending referral codes are stored only in the existing signed session. Registering without a code creates no claim.
- Customer deletion revokes invite links, retires pending relationships and releases residual holds, while preserving non-contact financial facts and keyed phone/email replay tombstones. Financial data is never reassigned to a re-registered account.
