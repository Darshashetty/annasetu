# Annasetu Django Conservative Modernization Plan

**Project**: AhaarBonton (`annasetu`)
**Mode**: In-place modernization; retain the current Django application and local SQLite workflow.

## Protected Baseline and Constraints

- Preserve all worktree changes that existed before this task, including map privacy/filter/empty-state behavior from `acce74f`, existing tests, local/Capacitor CSRF origins, and edit-form handling that preserves omitted coordinates.
- SQLite remains the local default and all tests use Django's disposable test database. PostgreSQL support is configuration-only unless an operator explicitly provides a target and credentials.
- Do not inspect or alter `db.sqlite3` as application data. Do not deploy, call provider APIs, provision infrastructure, apply migrations to shared/live databases, add production data, or place credentials in tracked files.
- Food quantity remains the existing item/serving count. `weight_kg` is a separate optional measured value. Unknown historical weights remain `NULL`; no inference, conversion, or backfill is permitted.
- The impact estimate is recorded kilograms / 0.4 kg, retains fractional values, and must be labeled as an estimate rather than actual meals or servings.
- Pickup OTP expires at exactly 24 hours after volunteer assignment. Delivery/handover OTP expires at exactly 12 hours after successful pickup verification. At the expiry instant, reject. Expired codes are never reusable. Recovery/regeneration is not implemented unless a safe, authorized transition is required.

## Ten Modernization Phases

1. **Role and access controls** — enforce role ownership at every role-specific view and state-changing action; prevent unauthorized and repeated transitions. Preserve public map privacy.
2. **Lifecycle and matching** — exclude expired donations from matching and assignment; reject stale, duplicate, or invalid approval/assignment transitions; preserve transaction atomicity.
3. **Delivery OTP lifecycle** — anchor OTP windows to volunteer assignment and pickup verification; enforce exact boundaries, ownership, single use, and rejection of expired codes. Add only the schema fields required for safe anchors.
4. **Impact analytics semantics** — retain quantity semantics; aggregate only nullable, explicitly recorded weight and calculate the fractional 0.4 kg estimate. Keep delivered-post counts separately named.
5. **Notification and credential safety** — do not log OTPs/message bodies or pretend an unconfigured provider delivered a message. Keep provider integrations and credentials operator-configured.
6. **Responsive and accessible workflow UI** — make delivery state, OTP expiry, and form controls understandable on small screens and usable with keyboard/screen-reader labels; retain current visual conventions.
7. **Safe environment configuration** — local SQLite by default; environment-driven PostgreSQL and SMTP configuration; no checked-in secrets and no database connection from config parsing.
8. **CI and Render safety** — repeatable SQLite checks and tests in CI; Render build/start configuration must not run migrations or deploy automatically as a side effect of local verification.
9. **Focused tests and migration integrity** — regression coverage for authorization, workflow lifecycle, OTP anchors/boundaries/reuse, map privacy, analytics, settings, notifications, and migration state. Verify migrations only against disposable/local configuration.
10. **Operational documentation and handoff** — explain local setup, OTP/analytics semantics, provider setup, deployment and live migration decisions; list completed, incomplete, and operator-dependent work with exact evidence.

## Execution Boundaries

### Local-safe and in-scope

- Source, templates, static assets, tests, migration files, README, CI, and Render Blueprint edits in this repository.
- Synthetic data in disposable Django test databases; system checks and migration-state dry runs with an isolated SQLite path.
- Local test coverage of PostgreSQL/SMTP configuration parsing without making network connections.
- Keeping prior changes intact and leaving all work uncommitted.

### Deferred pending explicit operator authorization, credentials, or policy

- Production/shared database connections, data inspection, migration application, backfill, or data repair.
- Live PostgreSQL provisioning/ownership, backups, retention, failover, and migration release/rollback policy.
- Render deployment/service changes and provider API actions.
- Production secret, SMTP, SMS, geocoding, or other provider credentials.
- Enabling a real SMS integration or defining OTP-regeneration/support policy.
- Any change to the agreed 0.4 kg estimate or interpretation of unknown historical weights.

## Verification and Stop Boundary

- Run Django checks, test discovery, focused auth/workflow/map/privacy/analytics/OTP tests, a SQLite test database/model migration dry run, and static/template checks as available.
- Use only temporary/disposable SQLite paths for tests/checks; never run `migrate` against the repository database or any external database.
- Do not claim a phase complete when its acceptance criteria are not implemented or verified. If an operator decision, provider credential, or live-data action becomes necessary, leave that work explicitly incomplete and stop before it.
- Return exact changed paths from `git status`/diff, exact test commands and results, migration status, completed/incomplete phases, and blockers. Do not commit, push, or deploy.
