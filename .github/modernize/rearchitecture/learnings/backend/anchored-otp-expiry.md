# Anchored OTP Expiry

Persist OTP validity anchors at the workflow event; do not grant legacy records an implicit fresh validity window.

## What Happened
For Annasetu (`django-conservative-modernization`), pickup OTP validity was tied to volunteer assignment and delivery OTP validity to successful pickup verification. A nullable assignment timestamp avoids inventing historical timing data. Expiry is rejected at `now >= anchor + duration`; model transitions also reject repeat use, while role/ownership checks remain at the Django view boundary.

## Takeaway
For expiring workflow credentials, persist the event anchor, derive the expiry consistently, reject missing anchors and exact-boundary/post-boundary attempts, and avoid regeneration unless an explicit authorized recovery transition is designed. Tests should exercise just-before, exact, after-expiry, unauthorized, and repeat-use paths.

## History
- 2026-12-04 (annasetu/django-conservative-modernization): initial
