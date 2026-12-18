# StudyForge Support

User-facing help and a staff ticket queue for StudyForge. Users ask how the product works, report bugs, or ask billing questions. RAG answers how-it-works questions from **Help articles** only.

Maintained via `/grill-with-docs`. ADRs live in `docs/adr/` (created lazily). Full product spec: [docs/architecture.md](docs/architecture.md).

## Tickets

**Ticket**:
An open or closed request from a StudyForge user. Categories: how it works, bug, billing. Not a StudyForge workspace-agent thread.
_Avoid_: issue (alone), case, Zendesk ticket

**How-it-works question**:
A product question answered from Help articles first. A **Ticket** is created only if the user chooses Still need help.
_Avoid_: FAQ query, deflection (in user-facing copy)

**Bug ticket**:
A **Ticket** that something is broken. Always created. No auto-answer as a resolution.
_Avoid_: incident, defect (in user-facing copy)

**Billing ticket**:
A **Ticket** about charges, credits, or plans. Always created. Do not invent credit amounts.
_Avoid_: invoice dispute (unless that is the user's wording)

**Still need help**:
The user action that turns a how-it-works RAG turn into a **Ticket**.
_Avoid_: escalate, file anyway

**Ticket thread**:
Messages on one **Ticket** from user, staff, or system (RAG draft). In-app only in v1.
_Avoid_: email thread, chat

**Account snapshot**:
The latest known subscription status, included allowance, and included credits used for a StudyForge user. Each snapshot identifies the UTC month its spent credits belong to.
_Avoid_: billing record, Stripe customer, live account lookup

**Billing evidence**:
StudyForge's record of the confirmed plan upgrade, included and pay-as-you-go usage, and overage collection status when a **Ticket** was filed. Attached to bug and billing tickets alike, so a ticket filed under the wrong category still has it. It covers the current and preceding UTC usage months and is visible to **Staff**.
_Avoid_: Stripe receipt, live account status

**Ticket triage**:
One model call on a new **Ticket** that suggests its category (bug or billing), a confidence, a short title and a reason for **Staff**. The suggested title replaces the user's text as the ticket title. The user's category is kept; a disagreement is shown to **Staff** only. Triage picks the draft path only when the `ticket_triage_switches_draft` setting is on and confidence is high.
_Avoid_: auto-categorization, routing (nothing is routed to a person)

**Ticket evaluation**:
raven-1's answers to a fixed, versioned set of questions about one closed **Ticket** (was it resolved, did the **Suggested reply** fit and get used, did **Staff** ask for facts they had, do quoted amounts match the **Billing evidence**), each with a confidence and quotes from the ticket. It is for measuring the support flow over many tickets, not for grading one staff member; trust a question only after its answers agree with staff labels.
_Avoid_: score, rating, CSAT (the user is never asked)

**Staff context**:
The evidence attached to a bug or billing **Ticket** for staff review, including available **Account snapshot** or **Billing evidence**, Help references, and facts staff need to check.
_Avoid_: internal note shown to the user, system message

**Suggested reply**:
A draft for **Staff** to review and send as a staff message. Billing drafts cite Help for policy and use **Billing evidence** for the user's account facts. Bug drafts never contain account data; the **Account snapshot** stays in **Staff context**. When there is nothing to draft, the reply is empty, not a list of account fields. The draft is visible to **Staff** until they post it.
_Avoid_: auto-reply, resolution, RAG answer to the user

## Knowledge

**Help article**:
Published guidance that learners can read and that staff can use when answering tickets. The curated collection is owned by StudyForge Support.
_Avoid_: knowledge base (alone), RAG doc, platform agent knowledge (that term belongs to StudyForge)

**Support command**:
A create-only Firestore inbox doc (`supportCommands/{id}`) from the StudyForge web app. `supportCommandCdc` publishes `command.submitted` with the full payload. sf-support consumes that event and does not read Firestore.
_Avoid_: ticket create API, webhook from web

**Support event contract**:
The JSON Schema for every event on the `support-events` topic. The canonical copy is in `sf-workspace/contracts/support-events`; this repo vendors it at `app/contracts/` and checks it on publish and on receipt.
_Avoid_: event spec, payload format, editing the vendored copy

**Ticket SoT row**:
Postgres `tickets` and `messages` in Cloud SQL (local Compose for dev). The command worker persists only. Datastream CDC publishes `ticket.updated` after row changes.
_Avoid_: lean ticket, Firestore master ticket

**Lean ticket**:
Read-model docs (`supportTickets`, `supportAskResults`) the chat window listens to. Written by StudyForge Pub/Sub functions (`supportTicketLeanProject`, `supportLeanProject`) or a local `write_id` poller.
_Avoid_: system of record

**Ticket CDC trigger leg**:
Datastream to GCS JSON, Eventarc to sfs `/__eventarc/publish`, re-read Postgres, publish `ticket.updated`. Only path for ticket domain events in production.
_Avoid_: worker publish, Firestore SoT for tickets

**Help chunk**:
Embedded slice of a published **Help article**, plus a `tsvector` for keyword search.
_Avoid_: RAG chunk (alone)

**Hybrid search**:
Vector similarity plus Postgres full-text, fused with RRF, over **Help chunks**.
_Avoid_: semantic search (alone), BM25 (alone)

## People

**Support user**:
A signed-in StudyForge account (Firebase UID) using this app.
_Avoid_: customer (prefer user)

**Staff**:
A Support user with Firebase custom claim `role: admin`. Closes tickets and edits **Help articles**.
_Avoid_: agent (when meaning a human), admin (when meaning this app's staff UI)

## Relationships

- A **Support user** may have many **Tickets**
- A **Support user** has at most one **Account snapshot**
- A **Ticket** has one category and many thread messages
- A bug or billing **Ticket** has **Staff context** and an optional **Suggested reply**
- A **Billing ticket** can have **Billing evidence** captured at filing
- A **Suggested reply** becomes a thread message only after **Staff** post it
- A published **Help article** has many **Help chunks**
- How-it-works RAG reads **Help chunks** only, never raw **Ticket** text
- A **Suggested reply** uses **Help articles** for product facts
- The ticket copilot grades **Help chunks** only. The **Account snapshot** is not retrieval context
