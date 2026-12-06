# Support event bus and ticket CDC (Terraform)

**Support delivery has its own state and rollout:** see
[support-delivery/README.md](envs/support-delivery/README.md). Use that root for
command/snapshot subscriptions, DLQ, delivery IAM and alerts. The legacy `dev` root
has non-destructive ownership-removal blocks; do not apply its database stack to
repair delivery. The two push routes have separate event filters.

```bash
cd infra/envs/dev
cp terraform.tfvars.example terraform.tfvars
terraform init
terraform apply
# After Cloud SQL has tickets/messages, run terraform output -raw datastream_bootstrap_sql
# (or infra/sql/bootstrap-datastream.sql). Then start the stream:
# terraform apply -var='datastream_stream_desired_state=RUNNING'
```

This creates:

- Pub/Sub `support-events` plus DLQ
- Cloud SQL Postgres 16 (pgvector) for tickets and Help index
- Datastream stream: `tickets` and `messages` to GCS JSON
- Eventarc on GCS object finalized to Cloud Run `/__eventarc/publish`
- IAM for Cloud Run runtime (Pub/Sub publish, GCS read)

The isolated delivery root creates command push and DLQ subscriptions and imports
the existing snapshot subscription. All three are configured never to expire.

First apply leaves the Datastream stream `NOT_STARTED`. After Cloud SQL has `tickets` and `messages`, run `terraform output -raw datastream_bootstrap_sql` (or `infra/sql/bootstrap-datastream.sql`): GRANTs, `REPLICATION`, publication `support_cdc`, and slot `support_cdc_slot` (create the slot as user `datastream`). Then `terraform apply -var='datastream_stream_desired_state=RUNNING'`.

Cloud SQL instance name is `study-forge-support` (`cloud_sql_instance_name`). Import that instance before any apply. Do not apply this module in a way that creates a second database.

Cloud SQL `authorized_networks` is filled from Datastream regional static IPs (`google_datastream_static_ips`) so the public source profile can connect. Public connections require TLS (`ssl_mode = ENCRYPTED_ONLY`). The Datastream source profile uses `ssl_config.server_verification` with the instance server CA. Direct app URLs need `sslmode=require`. Cloud SQL Auth Proxy already encrypts the path to Cloud SQL.

StudyForge Firebase Functions:

- `supportCommandCdc` publishes `command.submitted`
- `supportLeanProject` writes `supportAskResults` from `ask.completed`
- `supportTicketLeanProject` writes `supportTickets` from `ticket.updated`

Local emulator uses `LOCAL_CDC_SHORTCUT=true` (polls `tickets.write_id` only). Commands arrive on Pub/Sub. Production Cloud Run should use `SUPPORT_EVENTS_BACKEND=pubsub`, `LOCAL_CDC_SHORTCUT=false`, and `SUPPORT_CDC_GCS_BUCKET` set to the Terraform output bucket. sf-support does not read Firestore.

Review notes for the Datastream Terraform Critical comments: [docs/pr-1-critical-comments.md](../docs/pr-1-critical-comments.md).
