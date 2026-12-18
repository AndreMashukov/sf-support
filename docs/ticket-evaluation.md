# Ticket evaluation with raven-1

Closed tickets are judged end to end by **raven-1**, a trajectory evaluator served through OpenRouter's Decisions API. This is separate from the offline copilot eval in `copilot-llm-judge.md`: that one replays six fixed stories when prompts change, while this one reads real closed tickets in production.

Code: `app/support_eval/`. Questions: `questions.py`. Ticket record: `trajectory.py`. API call: `raven.py`. Storage and triggers: `store.py`. Calibration: `agreement.py`.

## What gets sent

One closed ticket becomes a Chat Completions message list (`state`):

1. A system line with the category the user picked and the page path.
2. The user's first message, after any Help assistant messages from Ask.
3. The pipeline steps as tool calls with results: `triage_ticket`, `account_snapshot`, `billing_evidence` (when present), `search_help`, `draft_reply` (suggested reply, articles, no-draft reason). `search_help` is a fresh search of the published Help articles for the user's first message, run at evaluation time (top 5 excerpts), so coverage is judged against the knowledge base as it is now, billing tickets included. If the search fails, the excerpts the copilot retrieved at ticket creation are used.
4. Later messages in order. Staff replies start with `Staff reply:`.
5. `close_ticket` with who closed it (user or staff) and when.

Before sending, emails, card-like numbers and URL query strings are masked. Ids are dropped: user, ticket, LangSmith run, usage-limits setup and chunk ids. The user's email is never sent. raven-1 is zero data retention on OpenRouter.

## Questions (`ticket-v2`)

| Id | Options |
| --- | --- |
| `correct_category` | bug, billing, how_it_works, other |
| `title_quality` | accurate, inaccurate, not_neutral, no_title |
| `draft_addresses_problem` | yes, partly, no, no_draft |
| `draft_usage` | sent_as_is, edited, own_reply, no_staff_reply, no_draft |
| `draft_problem` | none, wrong_fact, promise, account_data, off_topic, no_draft |
| `resolved` | resolved, not_resolved, unclear |
| `user_frustration` | yes, no |
| `redundant_request` | yes, no, no_staff_reply |
| `billing_amounts_match` | match, mismatch, no_amounts, no_staff_reply |
| `help_coverage` | covered, partly, not_covered, no_excerpts |
| `help_could_answer` | yes, no |

Every question is a `choice` question with at most 500 tokens. raven-1 allows ten questions per request, so the eleven are sent as two requests and the answers merged. `help_coverage` with `help_could_answer` shows Help gaps: a general question the knowledge base does not cover. Changing the wording or the options requires a new `QUESTION_SET_VERSION`; results are stored per version.

Each answer keeps its choice, confidence, probabilities and up to three evidence quotes. Each quote is labelled with the message it came from, such as `staff reply 1` or `suggested reply`. Quotes that point outside the ticket are dropped.

## Staff pages

- **Evaluations** (`/staff/evaluations`, in the sidebar): rates across evaluated tickets (resolved, Help covers the subject, Help gaps, asked for known info, user frustrated), the answer distribution for every question, and the evaluated tickets with how many answers need a look. **Evaluate closed tickets** runs the backfill.
- **Ticket evaluation** (`/staff/evaluations/{ticket id}`): every question with its wording, the chosen answer and confidence, the probability of each option, and the quotes with the message they came from. **Evaluate again** re-runs it.
- The ticket page keeps a short summary in its details panel, with **Open evaluation**.

## When it runs

- **On close**: the Datastream CDC request (`/__eventarc/publish`) publishes the tickets first, then judges any of them that are closed and have no done result. A failure is stored as `failed` and never fails the CDC request. Turn it off with `TICKET_EVALUATION_ON_CLOSE=false`.
- **Staff, one ticket**: `POST /api/tickets/{id}/evaluate` (the **Evaluate** button on a closed ticket) re-runs and replaces the stored result.
- **Staff, backfill**: `POST /api/evaluations/backfill?limit=10` judges closed tickets with no done result, newest first.
- **Export**: `GET /api/evaluations` returns choices and confidence (no quotes) for metrics.

Results are stored in `ticket_evaluations`, with one row per ticket and question set version. A done result is not sent again unless staff force it, and a failed one is retried on the next trigger.

## Trusting the answers

Treat the answers as uncalibrated until staff labels agree with them:

1. Pick 30 to 50 closed tickets. Mix them: billing and bug, resolved and not, with and without a draft.
2. A staff member reads each one without looking at raven's answers and writes `labels.json`, for example `{"<ticket id>": {"resolved": "resolved", "draft_usage": "edited"}}`.
3. Save the export to a file: `GET /api/evaluations` → `evaluations.json`.
4. Run `python -m app.support_eval.agreement labels.json evaluations.json`.

The report gives the agreement and Cohen's kappa for each question, plus the disagreements. Use a question in dashboards only once its kappa is about 0.6 or higher on enough tickets, and reword the rest under a new version. Report rates across many tickets (resolved rate, draft used as is, redundant requests), not single verdicts.

## Cost

raven-1 is free until 2027-01-01. After that the price is $0.00075 per request plus $0.0025 per million input tokens. With two requests a ticket, one ticket costs well under a fifth of a cent. `input_tokens` is stored with every result.
