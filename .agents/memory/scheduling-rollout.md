---
name: Scheduling rollout
description: Why working hours are not seeded and old-client compatibility ends on first schedule publication
---

Do not invent daily working hours or automatically seed bookable capacity. The owner or an
approved provider must publish real working slots. The new web booking form always uses
those published times. Customer-visible booking and rescheduling hours are 09:00–18:00 IST,
every day and across all services; only published slots that fit the full window are available.

**Why:** Earlier booking clients use a free date/time request. The rollout preserves that
API until real slots have been configured. An unconfigured schedule must not rewrite existing reservations
or imply staffing the owner has not committed to. Once a service's schedule is published,
older clients must also select a real slot; otherwise they could bypass its capacity. The
owner explicitly set the customer booking window to 09:00–18:00 IST for every day and service.

**How to apply:** Preserve this transition when adding booking entry points, referral/reorder
flows or future mobile releases. Never turn the post-publication slot requirement off
implicitly because all slots are full, expired or closed. Existing reservations remain
valid when working availability is paused. Apply the customer-hour boundary to listing,
booking, rescheduling and alert "next available" calculations; never seed working capacity.
