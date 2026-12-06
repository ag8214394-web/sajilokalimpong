# Sajilo frontend contract

Implement **plain HTML, CSS and JavaScript**, served by Flask. Do not use React. Write `templates/index.html`, `static/style.css`, and `static/app.js` (split JS into focused modules if useful). The parent owns all Python/backend code. Flask serves the same index for frontend routes. Use absolute `/static/...` asset paths and `/sajilo-api` fetch paths. Use browser history with route rendering or ordinary anchor navigation. All requests use same-origin cookies.

## Pages
- `/` — send signed-out visitors to `/login`; after sign-in, open the user's role dashboard.
- `/services` — authenticated categories and approved providers, searchable/filterable.
- `/book` — authenticated customer-only booking form with Leaflet draggable/clickable pin.
- `/login`, `/signup` — customer login and registration.
- `/dashboard` — customer's real bookings and status.
- `/provider/login`, `/provider/register` — dedicated provider authentication/application.
- `/provider/dashboard` — approved assigned bookings, accept/complete actions and customer map/directions.
- `/owner-admin` — private owner login followed by booking, provider and category management. No public header/footer link to owner portal. First owner login must change password before management is available.

Signed-out visitors cannot browse the marketplace or its prices, provider profiles, or photos. Login/signup, password recovery, privacy policy, and the provider application remain reachable.

## API
All responses are JSON. Errors are `{error: "human message"}` with non-2xx status; display them. Fetch credentials same-origin. GET `/sajilo-api/session` returns `{user: null|User, csrf: string}`. Obtain it on boot. EVERY mutating request sends `X-CSRF-Token` with current token. After login/register/logout, get session again to refresh token. While an authenticated page is open, refresh its session periodically and on focus; if a same-account token is stale, refresh and retry one time without discarding the form. Keep CSRF validation enabled. Disable duplicate submission. Re-render lists after writes; authenticated dashboards refresh on focus and every 30s.

User: `{id, name, email, mobile, role:"customer"|"provider"|"admin", status:"approved"|"pending"|"rejected", must_change_password:boolean}`.
Category: `{id, name, description, icon, base_price:number, provider_count:number}`; icon values `wrench`, `hammer`, `car`, `zap`, `snowflake`, `paintbrush`, `sparkles`, `settings`. Do not show category base prices on customer service cards, buttons or booking forms. A new booking begins unpriced and can be paid only after the owner approves a final quote.
Provider: `{id, name, city, category_id, category_name, experience:number, bio, status, mobile?, email?}`. Contact info only for admin. No fake providers or fake ratings/testimonials. Public provider list starts empty until owner approves real registrations; make useful, polished empty state.
Booking: `{id, reference, customer_name, phone, category_id, category_name, address, city, scheduled_at, latitude, longitude, notes, status:"Pending Quote"|"Pending"|"Approved"|"Accepted"|"Completed"|"Cancelled", price:null|number, payment_link_url?:string|null, payment_link_status?:string|null, provider_id:null|number, provider_name:null|string, created_at}`. New requests use `Pending Quote` and `price:null`. All customer fields are visible to admin and assigned approved provider.

Endpoints:
- Authenticated GET `/categories` → Category[].
- Public GET `/provider/application-categories` → minimal `{id,name}` choices for provider registration only; never expose prices/descriptions here.
- Authenticated GET `/providers?city=&category_id=&q=` → approved Provider[].
- Authenticated GET `/locations` → string[] (`Kalimpong, West Bengal, India`); show this full Indian location in search, booking and provider registration defaults. Permit custom city input too. Searching this default also matches existing providers whose city was saved as just `Kalimpong`.
- POST `/auth/register` `{name,email,mobile,password,role:"customer"}` → `{user,message}`. Customer logged in automatically. Public provider signup through this endpoint is rejected; provider applicants use the private-ID application flow below and remain logged out until approved.
- POST `/provider-applications` `{name,email,mobile,password,category_id,city,experience,bio,identity_consent:true}` → `{application_token,status:"draft"}`. Required explicit consent; draft details are deleted after 24 hours if not submitted.
- POST `/provider-applications/upload-url` `{application_token,size,content_type,document_type,identity_consent:true}` → short-lived signed `upload_url` and `upload_id`. PDF/JPEG/PNG, max 5 MB; applicant uploads directly to private storage.
- POST `/provider-applications/submit` `{application_token,upload_id}` → submitted status after server-side size/signature validation. POST `/provider-applications/status` returns only that applicant's status/review note and safe document metadata; POST `/provider-applications/withdraw` withdraws an undecided application and queues private-file deletion.
- GET `/customer/bookings/{id}/reschedule-slots?date=YYYY-MM-DD` → real available future slots in Asia/Kolkata, scoped to the existing service/provider and excluding the booking's own reservation.
- POST `/customer/bookings/{id}/reschedule` `{slot_id}` → updates the existing booking atomically and records schedule history. Only the owning customer may change a future Pending Quote/Pending/Approved job. A successful change returns to owner review; reference, quote, payment and credits stay intact. Accepted/dispatched, completed and cancelled bookings are not self-reschedulable.
- GET `/bookings/{id}/schedule-history` → authorized customer, assigned provider, or admin schedule changes.
- POST `/auth/login` `{email,password,role:"customer"|"provider"}` → `{user}`. Pending/rejected providers receive 403 with explicit reason.
- POST `/auth/logout` `{}` → `{message}`.
- GET `/bookings` → role-scoped Booking[].
- POST `/bookings` `{category_id:number,address,city,phone,scheduled_at:ISO string,latitude:number,longitude:number,notes?:string,provider_id?:number}` → Booking. Customer only. Provider selection optional; admin still must approve. Require deliberate pin selection (no silently default coordinates). Datetime-local converted to ISO. Disable past dates, server validates too.
- PATCH `/bookings/{id}` `{status:"Accepted"|"Completed"}` → Booking. Assigned provider only; Approved→Accepted→Completed.
- POST `/owner/login` `{username,password}` → `{user}`. Default admin/ChangeMe123 triggers must_change_password.
- POST `/owner/password` `{current_password,new_password}` → `{user,message}` (new password minimum 12 chars).
- GET `/owner/summary` → `{total_bookings,pending_bookings,completed_bookings,pending_providers,approved_providers,total_customers}`.
- GET `/owner/customers` → customer account summaries and booking counts (admin only; anonymized accounts are excluded).
- POST `/owner/customers` `{name,mobile,email?}` → `{id,name,reset_code,expires_in_minutes,message}`. Creates an approved customer with an unusable random initial password and a one-time reset code for the admin to share privately.
- DELETE `/owner/customers/{id}` → `{message}`. Admin only. Disables the customer's login, removes account contact data and personal details from bookings, and retains anonymized booking/payment amounts and statuses. Returns 409 until Pending, Approved or Accepted bookings and active Razorpay checkouts are resolved.
- GET `/owner/providers` → Provider[] (all statuses with email/mobile).
- GET `/owner/providers/{id}/identity-document` → private no-store attachment, admin only; each view is logged.
- POST `/owner/providers/{id}/identity-review` `{decision:"verified"|"needs_resubmission"|"rejected",reason}` → owner-only manual evidence review. “verified” means only reviewed by Sajilo, not government or background verification; reason is required and must not contain ID numbers.
- GET `/owner/payments` → latest 100 Razorpay order and Payment Link records (admin only), including kind, booking or membership reference, rupee amount, status, and Razorpay IDs.
- GET `/owner/whatsapp-delivery` (admin only) → `{webhook_credentials_configured:boolean,last_webhook_received_at:number|null,messages:Array<{id,booking_reference,recipient_suffix,template_name,direction,message_type,status,error_code,error_message,created_at,updated_at,source}>}`. Shows recent inbound metadata and outbound delivery events in Owner Desk Settings. Incoming message bodies and full numbers are never stored. “Accepted” is not proof of delivery.
- GET `/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=...&hub.challenge=...` → the challenge as plain text, only when the secure verification token matches.
- POST `/whatsapp/webhook` → `{received:true}` only after `X-Hub-Signature-256` validates against the Meta app secret. Records inbound message metadata (ID, type, timestamp and sender suffix) plus sent/delivered/read/failed callbacks only for the configured WABA and sender. Does not store incoming message bodies or auto-reply.
- PATCH `/owner/providers/{id}` `{status:"approved"|"rejected"}` → Provider.
- DELETE `/owner/providers/{id}` → `{message}`. Admin only. Permanently removes the provider login, profile, photos, membership and ID review records; private ID files are queued for deletion. Booking history and the provider's historical name are retained. Returns 409 while Approved or Accepted bookings remain assigned; reassign or cancel them first.
- POST `/owner/bookings/{id}/quote` `{price,provider_id}` → admin-only. Creates a hosted Razorpay Payment Link for the exact INR amount, assigns an approved matching provider, sets the final booking price and changes `Pending Quote` to `Approved` only after Razorpay returns a valid link. Sends the link using the configured approved WhatsApp template only when the customer opted in. An active link is also shown in the customer's booking details.
- POST `/payments/bookings/{id}/order` `{}` → legacy server-priced Razorpay Checkout order. New quote-linked bookings use only their hosted Payment Link; customer payment is unavailable before the owner approves a quote.
- POST `/payments/membership/order` `{plan:"monthly"|"annual"}` → Razorpay Checkout order using the current owner-configured membership fee. Approved provider only.
- POST `/payments/verify` `{payment_ref,razorpay_order_id,razorpay_payment_id,razorpay_signature}` → verifies the signature against the stored order and confirms captured INR payment with Razorpay before marking the booking paid or activating membership.
- POST `/payments/webhook` → signed Razorpay capture, failure, and Payment Link paid/cancelled/expired events; validates the raw-body HMAC using the configured webhook secret and applies captures idempotently. Add `payment_link.paid`, `payment_link.cancelled` and `payment_link.expired` to the existing Razorpay webhook configuration.
- PATCH `/owner/bookings/{id}` `{status?:"Pending Quote"|"Pending"|"Approved"|"Completed"|"Cancelled",provider_id?:number|null}` → Booking. Generic edits cannot approve a new `Pending Quote`; use the quote endpoint. Approval requires an approved matching-category provider. Completed jobs cannot be edited.
- POST `/owner/categories` `{name,description,icon,base_price}` → Category.
- PATCH `/owner/categories/{id}` same fields → Category.
- DELETE `/owner/categories/{id}` → `{message}`. Used categories cannot be deleted (409), show error. Confirm deletion.

Leaflet loaded from pinned CDN (1.9.4) in index; OpenStreetMap tiles with attribution. Picker click/drag selects coordinates, button to use geolocation, map can pan/zoom with instructions. Explicit geolocation errors; never silently hide them. Default map view Kalimpong [27.0594,88.4695], but not selected until clicked. Provider map shows actual persisted pin; Get Directions opens `https://www.google.com/maps/dir/?api=1&destination=LAT,LNG&travelmode=driving` (Google handles live navigation). Also full map link. Mobile-responsive, keyboard accessible, label all inputs, no emojis.

## Customer history and profile

All paths below are relative to `/sajilo-api`, use the existing signed session, and require the `customer` role except the provider contact setting. All writes require CSRF.

- `/profile` and `/favorites` are authenticated frontend pages. `/dashboard` retains booking payment/cancel/review controls and adds current/past/status/text filters and details.
- GET/PATCH `/customer/profile` → `{name,mobile,email,date_of_birth,photo_url}`. PATCH accepts only `name` and optional ISO `date_of_birth` (null clears it); sign-in details are read-only.
- POST `/customer/profile/photo-upload` `{size,content_type}` → `{upload_id,upload_url}`. Upload at most 1 MB PNG/JPEG/WebP **directly to the signed URL**, without session headers/cookies. POST `/customer/profile/photo` `{upload_id}` finalizes decoded/re-encoded private storage; DELETE removes it. GET `/customer/profile/photo` serves only the current customer's photo, never a public object path.
- GET `/customer/favorites` → `{services,providers,frequent_services}`. Provider entries are `{favorite_id,available,provider,name}`; unavailable entries have no provider object. Frequent services include booking_count from this customer's non-cancelled bookings.
- PUT/DELETE `/customer/favorites/services/{category_id}` saves/removes a service.
- PUT `/customer/favorites/providers/{provider_id}` saves an approved provider. DELETE `/customer/favorites/providers/{favorite_id}` uses the **favorite record ID**, not the provider ID.
- GET `/customer/bookings/{id}` returns only the customer's own full booking and `{provider_available,provider_business_phone}`. Direct contact is present only for a currently approved matching provider who explicitly shared a business number; no private sign-in contact is exposed.
- GET `/customer/bookings/{id}/reorder` returns current category price and eligible provider preference plus address/pin/contact/notes. Never copy the previous schedule, payment, completion code or WhatsApp consent; require a new future date and explicit submission.
- PATCH `/provider/business-contact` `{business_phone}` lets approved providers explicitly share a separate customer-facing number; `""` revokes sharing. Only private `/provider/me` and authorized customer's booking details include it.
- Account anonymization clears customer profiles, favorites and pending uploads, and durably queues obsolete storage objects for deletion.

Storage cleanup retries run during photo operations and account anonymization. Operators can process expired uploads and retry the durable deletion queue with `flask --app app cleanup-customer-photos` from the Sajilo directory.

## Scheduling, availability and arrival

See [SCHEDULING_CONTRACT.md](SCHEDULING_CONTRACT.md) for slot reservation, availability alerts,
explicit dispatch consent, tracking permissions, foreground limitations and retention.

## Referral credits

See [REFERRAL_CONTRACT.md](REFERRAL_CONTRACT.md) for signup attribution, append-only
credit accounting, owner-published terms and reviewed cash/credit checkout.

## Local support and trust

Public Sajilo helpline: `+91 3552-355627`, tap-to-call `tel:+913552355627`. Display the service area as Kalimpong, West Bengal, India. Use truthful reassurance: owner-approved providers, trackable bookings, indicative INR pricing, and booking contact/location details shared with the owner and assigned approved provider. Do not invent reviews, ratings, background/identity verification, support hours, or guarantees.