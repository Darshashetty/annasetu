## [django-conservative-modernization] Conservative Django maintenance
- Codebase/domain discoveries: `FoodPost`, `FoodRequest`, and `Delivery` live in `core.models`; donation forms and matching live in capitalized `Food/`; the transparency dashboard's prior “Delivered Meals” value was actually a delivered-post count.
- Wrong assumptions and corrections: the prescribed rearchitecture context/board/decisions/team files were absent; the task-specific modernization plan, task list, working-tree diff, and current source supplied the available context. The service worker was registered under `/static/js/`, so it could not control the site root without a root-served endpoint and `Service-Worker-Allowed`.
- Test-discovery correction: Django's default test command initially found zero tests because `core` was a namespace package; adding `core/__init__.py` made `core/tests.py` discoverable by `manage.py test`.
- Reusable pattern: retain missing historical weights as nullable values, aggregate only non-null recorded values, and keep estimates explicitly labeled; limit service-worker writes to same-origin public static assets and mark authenticated Django responses private/no-store.
- Learnings consumed: none.

## [django-conservative-modernization] Role-safe workflow and OTP expiry
- Codebase/domain discoveries: approval already creates the delivery record; the pickup clock therefore needs a separate volunteer-assignment anchor, while the delivery clock can use `picked_up_at` only after successful OTP verification.
- Wrong assumptions and corrections: an OTP generated at approval must not be shared with the NGO until pickup succeeds; older assigned deliveries without a recorded assignment timestamp must be treated as expired/invalid, not granted a fresh 24-hour window.
- Reusable pattern: use nullable lifecycle timestamps with no historical default/backfill; compare `now >= anchor + duration` so the exact boundary is rejected; bind state-changing routes to role/ownership and POST-only actions.
- Verification: full Django test discovery found 42 tests; all passed using Django's in-memory disposable SQLite test DB. `check`, migration dry-run, template compilation, JS syntax, and whitespace checks passed.
- Learnings consumed: [backend/recorded-weight-and-private-cache]
