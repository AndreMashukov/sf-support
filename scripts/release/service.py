"""Prepare and smoke-test a Cloud Run candidate, then promote or restore traffic."""

import argparse
import json
import os
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen

SERVICE = "study-forge-support"
TAG = "sfs-release"
SNAPSHOT_SUBSCRIPTION = "support-events-account-snapshot-push"


def gcloud(*args: str) -> str:
    return subprocess.check_output(
        [
            "gcloud",
            "run",
            *args,
            "--region",
            os.environ["REGION"],
            "--project",
            os.environ["PROJECT"],
            "--quiet",
        ],
        text=True,
    )


def service_status() -> dict:
    return json.loads(gcloud("services", "describe", SERVICE, "--format=json"))[
        "status"
    ]


def snapshot_push_audience() -> str:
    project = os.environ["PROJECT"]
    subscription = json.loads(
        subprocess.check_output(
            [
                "gcloud",
                "pubsub",
                "subscriptions",
                "describe",
                SNAPSHOT_SUBSCRIPTION,
                "--project",
                project,
                "--format=json",
            ],
            text=True,
        )
    )
    push = subscription.get("pushConfig") or {}
    endpoint = (push.get("pushEndpoint") or "").strip()
    oidc = push.get("oidcToken") or {}
    audience = (oidc.get("audience") or endpoint).strip()
    push_identity = f"sfs-bus-push@{project}.iam.gserviceaccount.com"
    if not endpoint or not audience or oidc.get("serviceAccountEmail") != push_identity:
        raise RuntimeError(
            "The snapshot subscription needs an authenticated push endpoint"
        )
    return audience


def allocations(status: dict) -> dict[str, int]:
    traffic = {}
    for target in status["traffic"]:
        percent = target.get("percent", 0)
        if percent:
            revision = target["revisionName"]
            traffic[revision] = traffic.get(revision, 0) + percent
    if sum(traffic.values()) != 100:
        raise RuntimeError(
            "Could not determine the current production traffic allocation"
        )
    return traffic


def set_traffic(traffic: dict[str, int]) -> None:
    targets = ",".join(f"{revision}={percent}" for revision, percent in traffic.items())
    gcloud("services", "update-traffic", SERVICE, "--to-revisions", targets)
    if allocations(service_status()) != traffic:
        raise RuntimeError("Cloud Run did not report the expected traffic allocation")


def smoke(url: str) -> None:
    for attempt in range(6):
        try:
            with urlopen(f"{url}/ready", timeout=20) as response:
                if json.load(response) != {"ok": True}:
                    raise RuntimeError("Unexpected readiness response")
            with urlopen(f"{url}/staff", timeout=20) as response:
                if b"StudyForge Support" not in response.read():
                    raise RuntimeError("Staff page did not render")
            return
        except (OSError, ValueError, RuntimeError):
            if attempt == 5:
                raise
            time.sleep(5)


def prepare(state_path: Path, image: str, suffix: str) -> None:
    audience = snapshot_push_audience()
    previous = allocations(service_status())
    revision = f"{SERVICE}-{suffix}"
    state_path.write_text(json.dumps({"previous": previous, "revision": revision}))
    gcloud(
        "deploy",
        SERVICE,
        "--image",
        image,
        "--revision-suffix",
        suffix,
        "--no-traffic",
        "--tag",
        TAG,
        "--update-env-vars",
        f"SUPPORT_PUSH_AUDIENCE={audience}",
    )
    status = service_status()
    if allocations(status) != previous:
        raise RuntimeError("Traffic changed while creating the no-traffic candidate")
    candidate = next(
        (
            target
            for target in status["traffic"]
            if target.get("tag") == TAG and target.get("revisionName") == revision
        ),
        None,
    )
    if not candidate or not candidate.get("url"):
        raise RuntimeError("Cloud Run did not report the candidate's tagged URL")
    smoke(candidate["url"])
    print(f"Verified no-traffic candidate {revision}")


def promote(state_path: Path) -> None:
    state = json.loads(state_path.read_text())
    previous = state["previous"]
    revision = state["revision"]
    status = service_status()
    if allocations(status) != previous:
        raise RuntimeError(
            "Production traffic changed after the candidate was prepared"
        )
    try:
        set_traffic({revision: 100})
        smoke(status["url"])
    except Exception:
        set_traffic(previous)
        print("Restored the previous traffic allocation after failed promotion")
        raise
    print(f"Verified production traffic on {revision}")


def cleanup(state_path: Path) -> None:
    if not state_path.is_file():
        return
    revision = json.loads(state_path.read_text())["revision"]
    if any(
        item.get("tag") == TAG and item.get("revisionName") == revision
        for item in service_status()["traffic"]
    ):
        gcloud("services", "update-traffic", SERVICE, "--remove-tags", TAG)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "promote", "cleanup"))
    parser.add_argument("state", type=Path)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.state, os.environ["IMAGE"], os.environ["REVISION_SUFFIX"])
    elif args.action == "promote":
        promote(args.state)
    else:
        cleanup(args.state)


if __name__ == "__main__":
    main()
