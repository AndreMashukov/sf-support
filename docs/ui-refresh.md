# SFS support workspace UI refresh

Implemented on `feat/chatgpt-style-support-ui/am`. The deployment candidate
includes the snapshot freshness backend already running in production.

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

The targeted Python suite covers page rendering, local assets, message ordering,
the additive staff response, and staff/non-staff authorization. Existing health
and auth tests are included: 14 tests pass. The touched Python files pass ruff
lint and formatting. JavaScript passes Node syntax checks.

A local headless-browser smoke run checks desktop and 390px phone layouts,
search, status tabs and their keyboard navigation, failed refresh/retry, literal
rendering of an HTML-shaped ticket title, conversation history, drafts, failed
send/retry, stale spend, sign-out cleanup, sign-in recovery and non-staff rejection.
Screenshots are saved in `/tmp/sfs-ui-preview/`. Browser verification uses isolated
Firebase/API fixtures and synthetic example.test accounts; it does not create
production messages or prove a new production deployment.

Integrating the already-deployed snapshot commit also brings in its existing lint
and test fixes. The app-wide lint and formatting checks now pass. The full suite
is run with the isolated local Postgres checks enabled before deployment. The
existing ticket-page rendering test checks the new accessible “Send reply” control
instead of the previous “Post” label. FastAPI lifecycle and dependency deprecation
warnings remain unrelated to the UI.

## Release boundary

The release candidate combines main, the UI work, and the previously deployed
snapshot freshness backend commit `20c6af8`. The template conflict was resolved in
favor of the new layout; its separate `ticket.js` renderer retains the period and
freshness behavior. Database models, schema upgrade and snapshot prompt handling
match the already-deployed backend. Both legacy and freshness-aware snapshots
remain supported.

Ticket closing, automatic notifications, article editing, backend model prompts
and the support event infrastructure are outside this UI refresh.
