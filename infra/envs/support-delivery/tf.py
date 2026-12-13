"""Run delivery Terraform with the active gcloud identity, without storing tokens."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ALLOWED_ADDRESSES = {
    "google_service_account.push",
    "google_service_account_iam_member.legacy_token_creator",
    "google_service_account_iam_member.push_token_creator",
    "google_cloud_run_v2_service_iam_member.push_invoker",
    "google_pubsub_topic_iam_member.dlq_publisher",
    "google_pubsub_subscription.dlq",
    'google_pubsub_subscription.push["commands"]',
    'google_pubsub_subscription.push["snapshots"]',
    'google_pubsub_subscription_iam_member.dead_letter_consumer["commands"]',
    'google_pubsub_subscription_iam_member.dead_letter_consumer["snapshots"]',
    "google_pubsub_subscription_iam_member.release_audience_reader",
    "google_monitoring_notification_channel.email",
    'google_monitoring_alert_policy.metrics["dlq"]',
    'google_monitoring_alert_policy.metrics["stalled"]',
    "google_monitoring_alert_policy.subscription_removed",
}


def check_plan(plan: dict) -> list[dict]:
    """Reject destructive or unrelated changes before a saved plan can be applied."""
    summary = []
    for change in plan.get("resource_changes", []):
        address = change["address"]
        actions = change["change"]["actions"]
        if address not in ALLOWED_ADDRESSES:
            raise ValueError(f"Unrelated resource in delivery plan: {address}")
        if any(action not in {"no-op", "create", "update"} for action in actions):
            raise ValueError(f"Unsafe actions for {address}: {actions}")
        if change["change"].get("importing") or actions != ["no-op"]:
            summary.append({"address": address, "actions": actions})
    return summary


def main() -> int:
    if len(sys.argv) < 2:
        print(
            "Usage: python3 infra/envs/support-delivery/tf.py "
            "TERRAFORM_ARGS | review PLAN"
        )
        return 2
    environment = dict(os.environ)
    environment["GOOGLE_OAUTH_ACCESS_TOKEN"] = subprocess.check_output(
        ["gcloud", "auth", "print-access-token"], text=True
    ).strip()
    command = ["terraform", f"-chdir={ROOT}"]
    if sys.argv[1] == "review":
        if len(sys.argv) != 3:
            return 2
        result = subprocess.check_output(
            [*command, "show", "-json", sys.argv[2]], env=environment, text=True
        )
        try:
            print(json.dumps(check_plan(json.loads(result)), indent=2))
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return 1
        return 0
    return subprocess.call([*command, *sys.argv[1:]], env=environment)


if __name__ == "__main__":
    raise SystemExit(main())
