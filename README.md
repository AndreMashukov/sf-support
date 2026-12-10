# StudyForge Support

Separate Python app for StudyForge tickets and hybrid RAG help. Spec: [docs/architecture.md](docs/architecture.md). Remaining v1 work: [docs/implementation-plan.md](docs/implementation-plan.md). Domain terms: [CONTEXT.md](CONTEXT.md). Agent conventions: [AGENTS.md](AGENTS.md).

Sibling of `../study-forge`. Do not import `@study-forge` packages.

## Run

```bash
cp .env.example .env
docker compose up --build
```

- App: http://127.0.0.1:8000
- Health: http://127.0.0.1:8000/health
- Postgres: `127.0.0.1:5433` (user/password/db `support`)
- Set `STUDYFORGE_WEB_URL=http://localhost:4200` so the UI can link back to StudyForge web.

Local without Docker (Postgres must already be up):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8000
```

## Check

```bash
ruff check app
ruff format --check app
```

## Seed

`seed/user-help.md` covers how to use StudyForge. `seed/faq.md` covers common support questions. `seed/support-tickets.md` covers staff replies and ticket history. The ingest allowlist lives in `app/ingest.py`. Workspace agent policy in `docs/reference/` is developer reference material.

Help ingest loads the allowlisted files as published articles (`source: seed`), chunks at 800/120 characters, embeds with OpenRouter e5, and writes `tsvector` from title plus chunk text. Both How it works and the ticket copilot retrieve from this index.

```bash
# Compose API runs this on startup when OPENROUTER_API_KEY is set
docker compose up --build

# Host uvicorn (Postgres on :5433)
python -m app.ingest
```

Staff can reindex one article with `POST /api/articles/{id}/reindex`. User tickets are filed on StudyForge `/support`. Commands arrive as Pub/Sub `command.submitted` on `/pubsub/push`. Ticket CDC is Datastream to `/__eventarc/publish`. Local ticket poll: `LOCAL_CDC_SHORTCUT=true`. sf-support does not read Firestore.

If you already had a local volume from before Help-chunk columns existed: `docker compose down -v` then bring the stack up again.

## Release app and Help

Edit or add public-facing Help Markdown in `seed/` and update `SEED_HELP_FILES`
when adding or retiring an article. Open a pull request in `sf-support`.
**SFS Release** runs the tests and shows a release plan in the workflow summary.
On `main`, it builds one immutable image when the plan calls for a service
deployment or Help publication. The planner compares against the last successful
release. A content-only change updates the index without shifting service traffic.
The serving application reads the new index as soon as the publication commits.

Removing an entry from the allowlist retires that article and removes its search
chunks. To restore an earlier revision, revert the content change on `main`. A
failed publish rolls back the transaction. Run **SFS Release** manually from
`main` to retry. Select `deploy_all` to rebuild the service and republish Help
even when the diff is empty. See the [release runbook](infra/envs/help-publication/README.md).

## Auth

Firebase ID tokens from the same project as StudyForge. Sign in on `/` and `/staff` with email and password. The API expects `Authorization: Bearer <idToken>` and verifies it with Firebase Admin. Staff is custom claim `role: admin`. Anonymous accounts are rejected.

Local with StudyForge Firebase emulators: set `FIREBASE_AUTH_EMULATOR_HOST` for the API and `FIREBASE_WEB_AUTH_EMULATOR_URL=http://127.0.0.1:9099` for the browser. Seed user `test@example.com` / `Test123456!` has `role: admin`.
