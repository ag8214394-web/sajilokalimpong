# Scheduling, availability and arrival

All displayed scheduling times use `Asia/Kolkata`; writes accept timezone-aware ISO instants.
There is no seeded working schedule or invented capacity. Owners/providers publish explicit
working slots (15 minutes–8 hours, within 365 days). Provider capacity is one; owner-managed
service capacity is explicitly 1–20. Overlapping slots of the same scope cannot be published
or reopened, including closed slots with retained reservations. Times/ownership are immutable.
Closing/pausing does not cancel existing reservations. Busy periods with assigned active
jobs require cancellation/reassignment first.

## Slots and alerts

- `GET /scheduling/slots?category_id=&date=YYYY-MM-DD&provider_id=`: IST day, actual remaining
  capacity, public unavailability reasons and next genuine opening date.
- `GET /scheduling/manage`: approved provider's own schedule or owner's full management data.
- `POST /scheduling/slots`: `{category_id,provider_id|null,start_at,end_at,capacity}`.
- `PATCH /scheduling/slots/:id`: only `enabled,capacity,reason`. Closing needs a public reason.
- `POST /scheduling/busy`: `{provider_id,start_at,end_at,reason}`; `DELETE /scheduling/busy/:id`.
- `PUT /scheduling/provider-availability/:id`: own provider or owner; `{available,reason}`.
- `PUT /scheduling/service-availability/:category_id`: owner only; `{available,reason}`.
- New booking UI always requires `slot_id` and sends its exact start as `scheduled_at`.
  Old clients without a slot work only until that category's first schedule is published;
  the `slots_required` flag never silently resets. Such clients must then refresh.
- The booking page defaults its date chooser to today and displays real published times
  for the selected date. It does not offer availability-alert signup; existing alerts remain
  visible and manageable at `/alerts`.
- Customer-visible booking and rescheduling slots must fit within 09:00–18:00 IST every
  day for every service. Only published provider/owner slots inside that window are bookable;
  do not create automatic capacity.
- Booking, capacity edits, cancellation/reopening and assignment share the PostgreSQL
  advisory transaction lock. Pending/Approved/Accepted consume capacity; Completed stays
  used; Cancelled releases capacity. Assignment also rejects provider interval conflicts,
  including legacy bookings (default one-hour duration).
- `POST /availability-alerts`: `{category_id,provider_id|null,consent:true}` only when no
  future opening exists in that scope. `GET /availability-alerts` returns own subscriptions
  and latest 50 notifications. `DELETE /availability-alerts/:id` unsubscribes;
  `PATCH /availability-notifications/:id` marks read. No external messages.
- Real mutations re-baseline expired slots, then emit one in-app notification per
  unavailable→available edge; repeated edits don't duplicate it. Alerts never reserve slots.
- Customers may reschedule only their own future Pending or Approved booking by selecting
  a real currently available slot for the same service and compatible provider. The old
  reservation remains held until the new slot passes the same atomic capacity/provider
  checks and the booking update commits. A successful change preserves reference and
  payment/credit facts, clears any old arrival-sharing point, records the old/new schedule,
  and sets status to Pending for owner review (including a previously Approved booking).
  Accepted/dispatched and ended bookings require provider/Sajilo coordination or a new request.

## Explicit dispatch and location consent

Approved → Accepted does **not** mean dispatched and never starts GPS sharing.
Only the assigned approved provider on an Accepted job can explicitly choose
“On my way · Share location” with checked consent.

- `POST /bookings/:id/tracking/start`: `{consent:true}`; maximum two-hour sharing session.
- `PATCH /bookings/:id/tracking`: `{latitude,longitude,accuracy}`; finite bounds and at most
  one update per ten seconds even across restarts. Server timestamps are authoritative.
- `DELETE /bookings/:id/tracking`: manual stop. `POST .../tracking/state`: `paused|denied`.
- `GET /bookings/:id/tracking`: assigned provider, assigned customer or authorized owner only.
  State: `not_started|waiting|live|stale|offline|paused|denied|stopped|completed`.
- Last update becomes stale at 60 seconds, offline at 180 seconds; coordinates stop being
  returned at 300 seconds. Only the latest point is stored, never a route history.
  `expires_at` is the point visibility deadline, not necessarily the two-hour session end.
- Manual stop, denial/pause, provider logout, cancellation, completion, reassignment or
  a non-Accepted status clears coordinates. Browser watches stop on navigation, hidden tab,
  offline, logout, the two-hour timer or terminal server response. They never silently resume.
- Maintenance scrubs expired points every minute while the process is awake and on startup;
  reads also expire points. `flask --app app cleanup-provider-locations` is available for
  operations. A sleeping/stopped server may delay physical cleanup; expired points remain
  inaccessible. The thread skips isolated test schemas and uses an advisory try-lock to
  avoid simultaneous sweeps across workers.
- No continuous background/native GPS, route or arrival-time guarantee is promised.

UI: `static/scheduling.js`; customer slot picker and `/alerts`; team `/schedule`;
provider sharing controls; customer booking-details viewer; a single selected-job owner
viewer. Owner controls are never linked publicly.
