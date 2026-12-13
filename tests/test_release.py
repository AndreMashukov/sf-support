import json

import pytest

from scripts.release import plan, service


@pytest.mark.parametrize(
    ("paths", "app", "help_articles"),
    [
        ({"README.md", "infra/envs/help-publication/main.tf"}, False, False),
        ({"seed/support-tickets.md"}, False, True),
        ({"app/publish_help.py"}, False, True),
        ({"app/ui/static/ticket.js"}, True, False),
        ({"app/db.py", "app/main.py"}, True, True),
        ({"Dockerfile"}, True, True),
    ],
)
def test_plan_selects_release_targets(paths, app, help_articles):
    result = plan.make_plan(paths)
    assert result["app"]["deploy"] == app
    assert result["help"]["publish"] == help_articles
    assert result["infra"] == sorted(
        path for path in paths if path.startswith("infra/")
    )


@pytest.mark.parametrize("options", [{"bootstrap": True}, {"deploy_all": True}])
def test_first_or_forced_release_selects_both_targets(options):
    result = plan.make_plan(set(), **options)
    assert result["app"]["deploy"] is True
    assert result["help"]["publish"] is True


def test_prepare_verifies_a_candidate_without_changing_traffic(monkeypatch, tmp_path):
    revision = f"{service.SERVICE}-candidate"
    allocation = {"revisionName": "old", "percent": 100}
    candidate = {"tag": service.TAG, "revisionName": revision, "url": "https://preview"}
    reports = iter([{"traffic": [allocation]}, {"traffic": [allocation, candidate]}])
    cloud_calls = []
    smoked = []
    monkeypatch.setattr(service, "service_status", lambda: next(reports))
    monkeypatch.setattr(
        service, "snapshot_push_audience", lambda: "https://live/pubsub/push"
    )
    monkeypatch.setattr(service, "gcloud", lambda *args: cloud_calls.append(args))
    monkeypatch.setattr(service, "smoke", smoked.append)

    state = tmp_path / "traffic.json"
    service.prepare(state, "app@sha256:abc", "candidate")

    assert json.loads(state.read_text()) == {
        "previous": {"old": 100},
        "revision": revision,
    }
    assert len(cloud_calls) == 1
    assert cloud_calls[0][:2] == ("deploy", service.SERVICE)
    assert "--no-traffic" in cloud_calls[0]
    assert "SUPPORT_PUSH_AUDIENCE=https://live/pubsub/push" in cloud_calls[0]
    assert smoked == ["https://preview"]


@pytest.mark.parametrize("audience", ["", "explicit-audience"])
def test_release_resolves_terraform_managed_push_audience(monkeypatch, audience):
    project = "fixture-project"
    monkeypatch.setenv("PROJECT", project)
    push_identity = f"sfs-bus-push@{project}.iam.gserviceaccount.com"

    def describe(args, *, text):
        assert args[:5] == [
            "gcloud",
            "pubsub",
            "subscriptions",
            "describe",
            service.SNAPSHOT_SUBSCRIPTION,
        ]
        return json.dumps(
            {
                "pushConfig": {
                    "pushEndpoint": "https://live/pubsub/push",
                    "oidcToken": {
                        "audience": audience,
                        "serviceAccountEmail": push_identity,
                    },
                },
            }
        )

    monkeypatch.setattr(service.subprocess, "check_output", describe)
    assert service.snapshot_push_audience() == (audience or "https://live/pubsub/push")


def test_missing_push_auth_aborts_before_creating_candidate(monkeypatch, tmp_path):
    monkeypatch.setenv("PROJECT", "fixture-project")
    monkeypatch.setattr(
        service.subprocess, "check_output", lambda *args, **kwargs: "{}"
    )
    state = tmp_path / "traffic.json"
    with pytest.raises(RuntimeError, match="authenticated push endpoint"):
        service.prepare(state, "app@sha256:abc", "candidate")
    assert not state.exists()


def test_failed_production_check_restores_previous_traffic(monkeypatch, tmp_path):
    previous = {"old-a": 80, "old-b": 20}
    traffic = [
        {"revisionName": name, "percent": percent} for name, percent in previous.items()
    ]
    monkeypatch.setattr(
        service, "service_status", lambda: {"traffic": traffic, "url": "https://live"}
    )
    changes = []
    monkeypatch.setattr(service, "set_traffic", changes.append)

    def failed_smoke(_url):
        raise RuntimeError("readiness failed")

    monkeypatch.setattr(service, "smoke", failed_smoke)
    state = tmp_path / "traffic.json"
    state.write_text(json.dumps({"previous": previous, "revision": "new"}))
    with pytest.raises(RuntimeError, match="readiness failed"):
        service.promote(state)
    assert changes == [{"new": 100}, previous]


def test_promotion_preserves_concurrent_traffic_change(monkeypatch, tmp_path):
    monkeypatch.setattr(
        service,
        "service_status",
        lambda: {"traffic": [{"revisionName": "manual", "percent": 100}]},
    )
    changes = []
    monkeypatch.setattr(service, "set_traffic", changes.append)
    state = tmp_path / "traffic.json"
    state.write_text(json.dumps({"previous": {"old": 100}, "revision": "new"}))
    with pytest.raises(RuntimeError, match="traffic changed"):
        service.promote(state)
    assert changes == []
