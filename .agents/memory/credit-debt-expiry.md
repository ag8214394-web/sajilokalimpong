---
name: Credit debt and expiry
description: Why reversing rewards needs permanent debt repayment rather than balance-only netting.
---

Repayment of a reversed reward must be a permanent, balanced transfer between credit lots. Expiry applies only to genuinely unspent remainder and must never reopen repaid principal.

**Why:** Temporarily netting a perpetual negative lot against an unexpired positive lot makes debt reappear when the replacement credit expires. That can deduct the same reversal repeatedly.

**How to apply:** Preserve append-only repayment allocations when credits are issued, returned or released, and when rewards reverse. Test full and partial repayment through replacement-credit expiry, later spending and restoration; a correct immediate balance alone is insufficient.
