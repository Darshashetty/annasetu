# Recorded Weight and Private Cache

Use explicit nullable recorded weights for impact estimates and restrict service-worker storage to public static assets.

## What Happened
For AhaarBonton (`django-conservative-modernization`), `FoodPost.quantity` represented a separate existing count, so weight was added as optional `weight_kg`; `Sum` naturally excludes `NULL` historical weights. The previous service worker was located below `/static/`, which limited its default scope; serving the worker at `/service-worker.js` with an allowed root scope made static asset caching effective while the fetch allowlist excluded navigations and private responses. Django's default test runner also skipped `core/tests.py` while `core` was a namespace package; adding `core/__init__.py` made the standard command discover it.

## Takeaway
Do not infer missing measurements or reinterpret count fields. Keep estimates tied to recorded data and a documented rate. For a root-scoped worker, serve the public worker script from the root with an explicit scope header; cache only same-origin static paths and honor private/no-store response directives. Keep app test modules under importable packages so the project's default test command runs them.

## History
- 2026-12-04 (annasetu/django-conservative-modernization): initial
