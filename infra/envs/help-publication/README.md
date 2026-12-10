# SFS release runbook

The publisher is a Cloud Run job in `study-forge-202604`, `asia-east1`.
This Terraform root has its own state and reuses the SFS Cloud SQL instance,
embedding model and Secret Manager references. It creates the job, its two
identities, a dedicated image repository and the GitHub workload identity pool.
The GitHub identity is limited to the SFS Help workflow on `main`. The job
identity reads the two runtime secrets. The GitHub runner does not receive them.
The same workflow identity deploys the existing `study-forge-support` Cloud Run
service. Terraform grants access to that service and its current runtime identity.
The release job preserves the runtime identity, service environment and invoker
bindings.

## How the release is planned

- PRs to `main` display a plan in the workflow summary and run the tests.
- Pushes to `main` compare the validated commit against the last successful
  **SFS Release** on `main`. The first run deploys both targets. A failed release
  stays in the next comparison range. An older run stops if `main` has moved on.
- Runtime code and dependencies deploy the service. Help content and its
  publisher inputs publish the Help index. Shared inputs can select both.
  Terraform changes appear in the plan for separate review and application.

The release builds one image by Git SHA and deploys its digest. For a service
change, it starts a tagged candidate with zero production traffic. A smoke test
checks the staff page and database-backed `/ready` endpoint. When the release
also changes Help, the publication job completes before promotion. The workflow
then shifts traffic to the candidate and rechecks the production URL. If the
live check fails, it restores the previous traffic percentages. The temporary
candidate tag is removed at the end of the run.

## Bootstrap or grant service deploy access

From the `sf-support` checkout root, use the serving image as the job's initial
image. The workflow replaces it with a publisher image before executing the job.

```bash
export TF_VAR_bootstrap_image="$(gcloud run services describe study-forge-support \
  --project study-forge-202604 --region asia-east1 \
  --format='value(spec.template.spec.containers[0].image)')"
export TF_VAR_service_runtime_account="$(gcloud run services describe study-forge-support \
  --project study-forge-202604 --region asia-east1 \
  --format='value(spec.template.spec.serviceAccountName)')"
terraform -chdir=infra/envs/help-publication init
terraform -chdir=infra/envs/help-publication plan -out=sfs-help.tfplan
```

Review and apply the saved plan before merging the release workflow. For an
existing publisher, the application pipeline adds two IAM bindings. Set the
repository variables from the outputs when bootstrapping a new publisher.
Keep service startup seeding disabled so the publication job owns production Help.

```bash
terraform -chdir=infra/envs/help-publication apply sfs-help.tfplan
gh variable set SFS_HELP_WIF_PROVIDER --repo AndreMashukov/sf-support \
  --body "$(terraform -chdir=infra/envs/help-publication output -raw github_workload_identity_provider)"
gh variable set SFS_HELP_PUBLISHER_SA --repo AndreMashukov/sf-support \
  --body "$(terraform -chdir=infra/envs/help-publication output -raw github_publisher_service_account)"
```

Merge the reviewed workflow to `main`. If it was already merged before setup,
dispatch **SFS Release** from `main` with `deploy_all` selected. The first run
reports the service revision and Help publication. Ask **Can I still read a
closed support ticket?** in How it works and confirm the answer cites
**Support tickets and replies**. Check a labelled staff ticket on the same topic
for a grounded draft and an uncovered topic for the existing fallback.

## Recovery

Check the workflow run and the `sfs-publish-help` execution log for the Git SHA,
article counts or error. Missing input, embedding or verification errors roll
back the publication. Dispatch the workflow from `main` after addressing the
error. For an editorial rollback, revert the Help change on `main` so the prior
collection is republished with the same article IDs.

Cloud Run retains earlier service revisions. To roll back a service change
after a completed release, revert that commit on `main`. For immediate recovery,
route traffic back to the former serving revision, then revert the source. A
service rollback does not undo a completed Help publication or database changes.
Keep changes to shared storage and event contracts compatible with the previous
service revision during rollout.
