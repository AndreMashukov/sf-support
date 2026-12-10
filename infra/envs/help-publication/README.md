# SFS Help publisher setup

The publisher is a Cloud Run job in `study-forge-202604`, `asia-east1`.
This Terraform root has its own state and reuses the SFS Cloud SQL instance,
embedding model and Secret Manager references. It creates the job, its two
identities, a dedicated image repository and the GitHub workload identity pool.
The GitHub identity is limited to the SFS Help workflow on `main`. The job
identity reads the two runtime secrets. The GitHub runner does not receive them.

## First release

From the `sf-support` checkout root, use the serving image as the job's initial
image. The workflow replaces it with a publisher image before executing the job.

```bash
export TF_VAR_bootstrap_image="$(gcloud run services describe study-forge-support \
  --project study-forge-202604 --region asia-east1 \
  --format='value(spec.template.spec.containers[0].image)')"
terraform -chdir=infra/envs/help-publication init
terraform -chdir=infra/envs/help-publication plan -out=sfs-help.tfplan
```

Review the plan and apply the saved plan. Set the repository variables using the
outputs. Keep production service startup seeding disabled so this job owns
production Help publishing.

```bash
terraform -chdir=infra/envs/help-publication apply sfs-help.tfplan
gh variable set SFS_HELP_WIF_PROVIDER --repo AndreMashukov/sf-support \
  --body "$(terraform -chdir=infra/envs/help-publication output -raw github_workload_identity_provider)"
gh variable set SFS_HELP_PUBLISHER_SA --repo AndreMashukov/sf-support \
  --body "$(terraform -chdir=infra/envs/help-publication output -raw github_publisher_service_account)"
```

Merge the reviewed workflow and articles to `main`. If the workflow was already
merged before setup, dispatch it from `main`. The first successful run logs the
three active articles and their chunk counts. Ask **Can I still read a closed
support ticket?** in How it works and confirm the answer cites **Support tickets
and replies**. Check a labelled staff ticket on the same topic for a grounded
draft and an uncovered topic for the existing fallback.

## Recovery

Check the workflow run and the `sfs-publish-help` execution log for the Git SHA,
article counts or error. Missing input, embedding or verification errors roll
back the publication. Dispatch the workflow from `main` after addressing the
error. For an editorial rollback, revert the Help change on `main` so the prior
collection is republished with the same article IDs.
