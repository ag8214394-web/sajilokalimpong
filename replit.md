# Sajilo

A local service marketplace with customer bookings, owner-approved providers, and a private owner management portal.

## User requirements

- Use Python Flask, plain HTML/CSS/JS, and SQLite (not the workspace's PostgreSQL).
- Display service prices in Indian rupees (INR, ₹), using Indian number formatting.
- Primary service area: Kalimpong, West Bengal, India. Show the full Indian location in location inputs and centre the booking map on Kalimpong. Customer helpline: 9641272924.
- Present a trustworthy local service app using real approval, tracking, pricing and support information, not fabricated reviews or guarantees.
- Customers register with name, email, mobile, password; only authenticated customers may book.
- Providers apply separately and may sign in only after owner approval.
- Owner portal is `/owner-admin`, never linked from public navigation.
- Initial owner username is `admin`; the user requested the default password `ChangeMe123`. It must be replaced at first login before any management access.
- Leaflet/OpenStreetMap for interactive pins, Google Maps links for live provider navigation; no API key required.

## Run and operate

- Managed workflow: `artifacts/sajilo: web`.
- `pnpm --filter @workspace/sajilo run dev` runs Flask using the workflow-provided `PORT`.
- Production command: `pnpm --filter @workspace/sajilo run serve` (Gunicorn).
- Python dependencies are tracked in root `pyproject.toml`/`uv.lock` and `artifacts/sajilo/requirements.txt`.
- `SESSION_SECRET` must be configured; startup fails explicitly if absent. Never print it.
- SQLite lives at `artifacts/sajilo/.data/sajilo.sqlite3`, override with `SAJILO_DB_PATH`.
- SQLite, WAL and SHM files are local runtime data and must not be committed. Back up with SQLite's backup API, not a plain copy of the database while active.
- This follows the requested **local SQLite** architecture. Before publishing for real customers, discuss deployment filesystem persistence; do not silently migrate to PostgreSQL.

## Code

- `artifacts/sajilo/app.py` — Flask app factory and HTML routes.
- `artifacts/sajilo/server/` — SQLite schema, session/CSRF checks, authentication, marketplace and owner endpoints.
- `artifacts/sajilo/templates/index.html` — page shell.
- `artifacts/sajilo/static/` — frontend JavaScript and CSS.
- `artifacts/sajilo/FRONTEND_CONTRACT.md` — API and UI contract.
- `lib/api-spec/openapi.yaml` — API specification; generated hooks exist but are not used by the plain JavaScript frontend.

## Security and workflow

- Passwords are hashed with Werkzeug scrypt; cookies are signed, HttpOnly and SameSite=Lax, Secure in production.
- All mutations require the per-session CSRF token.
- Provider rejection and password changes invalidate prior sessions through auth versions.
- Owner must replace default credentials before management endpoints are accessible.
- Only the assigned approved provider can read approved jobs or move Approved → Accepted → Completed.
- Booking approval requires an approved provider of the matching category.
- Used categories cannot be deleted; completed bookings are locked.
- No demo customer accounts, providers, bookings, ratings or testimonials are seeded.
- Local self-service authentication is intentional because the user requested Flask/SQLite with password registration and a separate password-protected owner portal.