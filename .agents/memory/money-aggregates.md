---
name: Integer money at boundaries
description: PostgreSQL sums can silently become JSON money strings in Flask.
---

Money crossing an API or Razorpay boundary must be integer paise, including aggregate results.

**Why:** PostgreSQL `SUM(bigint)` returns numeric/Decimal through this connection wrapper. Flask silently serializes Decimal as strings, while the outbound gateway JSON encoder rejects it. Row amounts may be integers even when a sum of those rows is not.

**How to apply:** Cast money aggregates to bigint in SQL or explicitly to integers before response/gateway construction. Keep Decimal for controlled rupee-to-paise rounding, not JSON output. Test response types as well as numerical values.
