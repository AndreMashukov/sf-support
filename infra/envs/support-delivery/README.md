# Support delivery recovery

Run commands from the sf-support repository root. This root owns only support delivery
subscriptions, their service account/IAM, and Monitoring. It does not own topics,
Cloud SQL, Datastream, Cloud Run revisions, or Firebase-managed subscriptions.

## State and ownership

Use the active, authorized gcloud account. `tf.py` passes a short-lived token to the
Terraform subprocess without printing it or storing it in files. Never commit state,
saved plans, credentials, or production evidence containing user content.

Bootstrap the backend once (skip creation if the bucket already exists in this project):

```bash
gcloud storage buckets create gs://study-forge-202604-sf-support-tfstate --project=study-forge-202604 --location=asia-east1 --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update gs://study-forge-202604-sf-support-tfstate --versioning
cp infra/envs/support-delivery/terraform.tfvars.example infra/envs/support-delivery/terraform.tfvars
# Set alert_email to the agreed owner address. Keep command_delivery_enabled=false.
python3 infra/envs/support-delivery/tf.py init -input=false
```

The legacy `dev` root now uses `removed` blocks with `destroy=false` for the old cdc
module and catchall DLQ subscription. If a previous authoritative state is located,
detach these addresses there before importing them here. Do not apply the full legacy
stack as a recovery step or reconstruct its database state. Never manage a resource
concurrently from two active states. Inventory the actual subscriptions first: an old
catchall that exists must be investigated rather than silently discarded.

`imports.tf` declares imports of the existing snapshot subscription, push service
account and three existing IAM members. The first plan shows all five imports for
review; the saved-plan apply imports them and makes the agreed changes. Later plans
leave the declarations as a record and do not import them again. Confirm each member
exists before planning; if infrastructure has changed, reconcile the declarations
with the actual inventory rather than applying a guessed replacement.

## Validate and apply

```bash
terraform -chdir=infra/envs/support-delivery fmt -check
terraform -chdir=infra/envs/support-delivery validate
terraform -chdir=infra/envs/support-delivery test
python3 -m unittest discover -s infra/envs/support-delivery/tests -p 'test_*.py'
python3 infra/envs/support-delivery/tf.py plan -input=false -out=/tmp/support-delivery-hold.tfplan
python3 infra/envs/support-delivery/tf.py review /tmp/support-delivery-hold.tfplan
```

Review the actual plan as well as the allowlist summary. It must contain no deletion
or replacement, no snapshot endpoint/filter change, and no unrelated infrastructure.
Apply that exact saved plan. It creates the DLQ, alerts and IAM, disables snapshot
expiry in place, and creates a command **pull** subscription that holds new commands.
The subscription does not retrieve messages published before it was created.

```bash
python3 infra/envs/support-delivery/tf.py apply -input=false /tmp/support-delivery-hold.tfplan
# Verify both subscriptions' dead-letter IAM and all three enabled alert policies.
# Set command_delivery_enabled=true in the untracked terraform.tfvars.
python3 infra/envs/support-delivery/tf.py plan -input=false -out=/tmp/support-delivery-enable.tfplan
python3 infra/envs/support-delivery/tf.py review /tmp/support-delivery-enable.tfplan
python3 infra/envs/support-delivery/tf.py apply -input=false /tmp/support-delivery-enable.tfplan
```

The second plan should only add push configuration to `support-events-push`.
Record creation and enablement timestamps separately for the outage inventory.

## Cloud Run release handoff

Apply the delivery stack's `release_audience_reader` grant before releasing an SFS
revision that validates push tokens. The release identity reads the snapshot
subscription and sets `SUPPORT_PUSH_AUDIENCE` on the no-traffic candidate. Both
push subscriptions use the same Terraform `push_endpoint`, which is also the
default OIDC audience.

## Verification

1. From the owner's signed-in StudyForge account, create a bug ticket labelled
   `[Delivery verification YYYY-MM-DD]`. Record its command/ticket UUID. Verify
   `supportCommandCdc` publication, the worker's correlated handling log, the Postgres
   row and copilot context, Datastream/GCS processing, and the Firestore projection.
   Post a labelled reply using an existing staff session and observe it in the user's
   thread. The optimistic parent lean document alone is insufficient evidence.
2. Publish **one** harmless failure probe. `[]` is valid JSON but the push handler
   rejects non-object bodies before processing a command. Other lean projectors ignore
   its missing event type. No user ID or ticket data is included:

   ```bash
   gcloud pubsub topics publish support-events --project=study-forge-202604 --attribute=event_type=command.submitted,recovery_probe=DELIVERY_PROBE_ID --message='[]'
   ```

   Use a unique probe ID and record the returned message ID. Observe retries, the DLQ
   message metadata identifying `support-events-push`, a backlog incident, and email dispatch
   in Monitoring's `notification_channel_events` logs (or recipient confirmation).
   The DLQ preserves the `[]` body and `recovery_probe` attribute; match the unique
   attribute and `CloudPubSubDeadLetterSourceSubscription` before acknowledging.
   Counts are approximate, not exactly five deliveries. Allow up to 30 minutes.
3. Pull the DLQ without `--auto-ack`. Acknowledge only the matching probe's ack ID,
   including any duplicate copies of that same probe; leave all other messages
   unacknowledged. Do not purge, seek, bulk acknowledge, or replay the subscription.
4. Confirm all three expiry policies are empty (never expire), the snapshot endpoint
   is unchanged, and the final Terraform plan has no drift. Validate the removal-alert
   filter against the recorded historical expiry log; do not delete live subscriptions
   merely to test that alert.

Alerts use regional Pub/Sub metrics, summed per subscription for DLQ backlog and
maximum age per subscription for stalled push delivery. Missing data is inactive.
DLQ backlog >0 for one minute alerts; age >300 seconds for five minutes alerts.
Subscription deletion/expiry alerts use audit logs and a five-minute notification limit.

## Historical inventory and rollback

Inventory `supportCommands` from `2026-11-19T03:31:12Z` until command push was enabled.
Compare IDs with Postgres `tickets` / `rag_runs` and available worker logs. Report
confirmed processed, confirmed missing, and unresolved separately. Follow-up commands
without a persisted command ID generally remain unresolved unless logs prove handling.
Keep only IDs, command types, timestamps and classifications in a private local report;
commit aggregate counts and evidence limitations, not user bodies or emails. No replay.

If command delivery malfunctions, set `command_delivery_enabled=false`, review and apply
the resulting in-place plan. This removes push delivery while retaining backlog and
the snapshot route. Preserve the DLQ, alerts and state. Do not use `terraform destroy`,
delete subscriptions, restore expiry, or roll back Cloud Run/Firebase as an infra rollback.
