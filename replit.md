# Sajilo

A local service marketplace with customer bookings, owner-approved providers, and a private owner management portal.

## User requirements

- Use Python Flask, plain HTML/CSS/JS, and the existing PostgreSQL database. Do not switch databases unless the user asks.
- Display service prices in Indian rupees (INR, ₹), using Indian number formatting.
- Primary service area: Kalimpong, West Bengal, India. Show the full Indian location in location inputs and centre the booking map on Kalimpong. Customer helpline: 9641272924.
- Present a trustworthy local service app using real approval, tracking, pricing and support information, not fabricated reviews or guarantees.
- Customers register with name, email, mobile, password; only authenticated customers may book.
- Unauthenticated visitors must sign in or create an account before viewing the marketplace, service pricing, provider profiles or photos. Successful customer/provider login opens that role's dashboard.
- Providers apply separately and may sign in only after owner approval.
- Government-ID proof is required only for provider applications. Customers must not be asked to upload identity documents.
- Provider ID uploads accept masked Aadhaar or another government ID only; never collect Aadhaar numbers in a form, Aadhaar OTPs, biometrics, OCR output, or claim government/background verification. Keep files in private App Storage, expose retrieval only to the owner/admin with access logging, and disclose the 90-day review retention and 24-hour incomplete-draft cleanup.
- Live provider GPS is optional and requires per-session consent plus browser/device permission for an assigned, accepted job. Keep it foreground-only, show no route history, and disclose its dispatch/coordination purpose and five-minute point expiry. Customer location permission is optional; a manually selected booking pin is available.
- Disclose account and optional profile fields (date of birth, photo, saved services/providers), their account/booking and saved-choice purposes, and how to clear them. Do not request customer identity documents.
- Owner portal is `/owner-admin`, never linked from public navigation.
- Initial owner username is `admin`; the user requested the default password `ChangeMe123`. It must be replaced at first login before any management access.
- Leaflet/OpenStreetMap for interactive pins, Google Maps links for live provider navigation; no API key required.

## Run and operate

- Managed workflow: `artifacts/sajilo: web`.
- `pnpm --filter @workspace/sajilo run dev` runs Flask using the workflow-provided `PORT`.
- Production command: `pnpm --filter @workspace/sajilo run serve` (Gunicorn).
- Python dependencies are tracked in root `pyproject.toml`/`uv.lock` and `artifacts/sajilo/requirements.txt`.
- `SESSION_SECRET` must be configured; startup fails explicitly if absent. Never print it.
- `DATABASE_URL` connects Sajilo to PostgreSQL. Never print or expose its value.
- `artifacts/sajilo/server/schema.sql` is the schema source: apply schema changes to the development database; Publish carries the schema to production. Do not manually run schema changes against production.

## Code

- `artifacts/sajilo/app.py` — Flask app factory and HTML routes.
- `artifacts/sajilo/server/` — PostgreSQL schema and connection wrapper, session/CSRF checks, authentication, marketplace and owner endpoints.
- `artifacts/sajilo/templates/index.html` — page shell.
- `artifacts/sajilo/static/` — frontend JavaScript and CSS.
- `artifacts/sajilo/FRONTEND_CONTRACT.md` — API and UI contract.
- `lib/api-spec/openapi.yaml` — API specification; generated hooks exist but are not used by the plain JavaScript frontend.

## Security and workflow

- Passwords are hashed with Werkzeug scrypt; cookies are signed, HttpOnly and SameSite=Lax, Secure in production.
- All mutations require the per-session CSRF token.
- Provider rejection and password changes invalidate prior sessions through auth versions.
- Send WhatsApp booking updates only after customer opt-in and with an approved template/language. Validate Meta's raw-body signature and configured WABA/sender; store inbound message metadata only, never message bodies or full numbers. Replit's WhatsApp integration owns the Graph API token; keep the Meta App Secret and webhook verification token in Replit Secrets.
- Owner must replace default credentials before management endpoints are accessible.
- Only the assigned approved provider can read approved jobs or move Approved → Accepted → Completed.
- Booking approval requires an approved provider of the matching category.
- Used categories cannot be deleted; completed bookings are locked.
- No demo customer accounts, providers, bookings, ratings or testimonials are seeded.
- Local self-service authentication is intentional because the user requested Flask with password registration and a separate password-protected owner portal.