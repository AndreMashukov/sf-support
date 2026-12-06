# SFS support workspace UI refresh

Implemented on `feat/chatgpt-style-support-ui/am` and deployed to production on
6 December 2026. The release includes the snapshot freshness backend that was
already running in production.

## Design and behavior

The landing page, staff inbox, ticket conversation and sign-in share a Jinja shell.
Charcoal surfaces, a compact sidebar, a quiet type hierarchy and a rounded reply
composer take their visual direction from ChatGPT. The app keeps StudyForge
branding and the existing support workflow.

- The inbox searches title, email, category and ID within the latest tickets
  returned by the API. All/Open/Closed tabs show counts for those loaded records,
  not global database counts. Refresh has loading, failure and retry states.
- The sidebar shows recent tickets and account controls. On phones it becomes a
  dismissible drawer with keyboard support and an inactive background.
- Ticket pages show the actual user/staff/system message history. The existing
  staff-only ticket read now also returns ordered messages, user email, creation
  time and the source URL. No new endpoint or database migration is required.
- Copilot drafts are shown separately as private staff material. “Use draft” fills
  the composer; replacing an unsent reply requires an explicit choice. Refresh
  does not overwrite the composer, failed sends retain it, and pending sends
  cannot be submitted twice. A successful send immediately appears in the thread.
- Account facts, source articles and expandable copilot activity live in a details
  panel. Snapshot spend is only shown as recorded period spend when the snapshot
  explicitly has a valid period and `spend_is_current=true`. Legacy, stale and
  missing snapshots receive an explicit unknown/missing presentation. The panel
  labels the snapshot as frozen at ticket creation.
- Sign-in lives in an accessible dialog. Firebase token refresh is requested
  before API calls. A rejected staff claim never triggers ticket reads. Sign-out
  clears displayed conversation data, and responses from an older session cannot
  repopulate the UI.
- Ticket titles, messages, draft text and source labels are rendered as text,
  not inserted as HTML. Source links only allow HTTP or HTTPS.

## Files and runtime

`app/ui/templates/base.html` owns the shell and shared navigation. The page
templates select the relevant content and load their own scripts. Shared styles
and client helpers live in `app/ui/static/`; Firebase authentication, inbox and
conversation behavior have separate JavaScript files.

FastAPI serves these assets under `/static`. Template asset URLs are relative,
so TLS termination in front of ASGI does not turn them into mixed-content HTTP
requests. Styling no longer depends on the Tailwind runtime CDN. Firebase keeps
the existing SDK version, and the app needs no new runtime dependency or frontend
build step.

`get_ticket_for_staff` eagerly loads messages and serializes them in chronological
order, with the message ID as a tie breaker. The API retains its existing Firebase
staff authorization. Posting replies continues through the existing messages
endpoint and normal ticket CDC path.

## Validation

The full Python suite passes: **89 tests**, with the isolated local Postgres
checks enabled. Coverage includes page rendering, local assets, message ordering,
the additive staff response, staff/non-staff authorization, health, and existing
snapshot and support workflows. App-wide ruff lint and formatting checks pass.
JavaScript passes Node syntax checks.

A local headless-browser smoke run checks desktop and 390px phone layouts,
search, status tabs and their keyboard navigation, failed refresh/retry, literal
rendering of an HTML-shaped ticket title, conversation history, drafts, failed
send/retry, stale spend, sign-out cleanup, sign-in recovery and non-staff rejection.
Screenshots are saved in `/tmp/sfs-ui-preview/`. Browser verification uses isolated
Firebase/API fixtures and synthetic example.test accounts; it does not create
production messages. The same browser checks also passed against the preview
revision's real pages and assets before promotion.

Integrating the already-deployed snapshot commit also brings in its existing lint
and test fixes. The existing ticket-page rendering test checks the new accessible
“Send reply” control instead of the previous “Post” label. The test run reports
19 existing deprecation warnings from LangSmith and FastAPI startup lifecycle APIs;
they do not fail validation.

## Initial UI production deployment

| Item | Value |
| --- | --- |
| Service | `study-forge-support` |
| Project / region | `study-forge-202604` / `asia-east1` |
| Live inbox | <https://study-forge-support-7ruwut7k4a-de.a.run.app/staff> |
| Runtime source commit | `dda08a0e8130ad19ae29b1fd50d448f173448784` |
| Cloud Run revision | `study-forge-support-ui-dda08a0e` |
| Cloud Build | `826ff09e-3fee-4011-8b52-aa3d54239c82` |
| Image digest | `sha256:a9092c66a9047bdb2ae6f0be98a13546ddb4ac8fe38e59f1be8dbb9272ee3487` |
| Traffic | 100% to the UI revision |
| Verified | 6 December 2026, 14:06 Hong Kong time |
| Previous revision retained | `study-forge-support-snapshot-20c6af8` |

The container was built from an archive of committed runtime files only:
`Dockerfile`, `pyproject.toml`, `README.md`, `app/`, and `seed/`. Local environment
files, credentials, Terraform state, caches and development dependencies were not
uploaded. Cloud Run first deployed the candidate with no production traffic and
a temporary preview tag, then promoted the tested revision to 100%. The preview
tag was removed after production verification.

Checks against both the preview and canonical production host confirmed:

- `/health` returns HTTP 200 and `{"ok": true}`.
- The landing page, inbox and ticket page return the new shell.
- All five CSS/JavaScript assets return HTTP 200 and match the committed bytes.
- Unauthenticated account, queue and ticket API reads return HTTP 401.
- The existing service account, environment and secret references, Cloud SQL
  attachment, scaling limits, port, resource settings, startup probe, timeout and
  concurrency are preserved.
- Revision startup succeeds, with no ERROR or HTTP 5xx entries observed during
  deployment and verification.

In the existing signed-in Chrome session, the canonical production ticket page
loaded the real conversation and prior staff acknowledgement, private draft,
source articles and legacy snapshot spend warning. This read-only check also
confirmed that the existing Firebase staff session continued to work. No new
production reply was sent as part of the UI deployment.

For rollback, route 100% of service traffic back to
`study-forge-support-snapshot-20c6af8`. The UI release adds no schema migration.

## Release boundary

The release candidate combines main, the UI work, and the previously deployed
snapshot freshness backend commit `20c6af8`. The template conflict was resolved in
favor of the new layout; its separate `ticket.js` renderer retains the period and
freshness behavior. Database models, schema upgrade and snapshot prompt handling
match the already-deployed backend. Both legacy and freshness-aware snapshots
remain supported.

Ticket closing, automatic notifications, article editing, backend model prompts
and the support event infrastructure are outside this UI refresh.

## Follow-up: snapshots backfilled after ticket creation

When the original staff context has no snapshot, the staff ticket read also
returns `latest_account_snapshot` from the ticket owner's account row. The UI
labels this fallback “Latest account data” and explains that the original copilot
did not have it. An original ticket snapshot always takes precedence over the
latest row. The ticket's saved context, draft, trace and messages are preserved.

This supports targeted backfills through the existing `account.snapshot.updated`
Pub/Sub path without re-running paid generation or rewriting ticket history. It
does not initialize all accounts or change the StudyForge snapshot triggers.
The full Python suite now passes 93 tests, including four fallback/context
regressions. The browser smoke checks also cover late snapshots, a still-missing
snapshot, and preservation of the original snapshot when a later row exists.

This follow-up was deployed on 6 December 2026 with runtime source commit
`8cd25adfad1c04332ebc19c13042d7677f314b6a`, Cloud Build
`107aea55-620c-4daa-8943-d739f7411fc6`, and Cloud Run revision
`study-forge-support-backfill-8cd25adf` (100% production traffic). The image digest
is `sha256:fdca116b7cc67e1a2837ac7ffe15784793e27a38b1c9bbc8ac13d3136ecd04b6`.
The preceding UI revision `study-forge-support-ui-dda08a0e` remains available for
rollback. Service configuration and secrets were preserved; no schema change or
Firebase Functions deployment was needed.

The requested single-user backfill was published through the existing filtered
snapshot subscription and acknowledged with HTTP 204. A read-only database check
confirmed every copied field matched the source and that the original ticket
context, draft, citations, trace, write ID, and message count were unchanged.
An initialized usage period without `spentCredits` is treated as zero, matching
StudyForge's usage-limits service and snapshot publisher. Source subscription
dates are copied as recorded, rather than inferred or advanced.

The preview passed the desktop/mobile browser checks, asset comparisons, health
checks, and unauthenticated API rejection checks before promotion. The canonical
production page was then verified in the existing signed-in staff browser: the
previously missing account panel showed the backfilled data and the explicit
post-creation notice. No new production message or paid copilot generation was
triggered. The 19 existing dependency/lifecycle deprecation warnings remain.
