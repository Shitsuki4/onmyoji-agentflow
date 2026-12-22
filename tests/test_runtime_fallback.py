"""Offline checks for released upstream workflows and frozen resources."""
from __future__ import annotations

import json
import hashlib
from types import SimpleNamespace

import pytest

from helpers import blank
from onmyoji_agentflow.app import App
from onmyoji_agentflow.convert.oas_native import OAS_NATIVE_WORKFLOWS
from onmyoji_agentflow.marathon import load_plan
from onmyoji_agentflow.releases import freeze_resources
from onmyoji_agentflow.sync import CONVERTER_VERSION
from onmyoji_agentflow.device.base import Controller
from onmyoji_agentflow.device.humanize import HumanizeConfig
from onmyoji_agentflow.device.replay import ReplayDevice
from onmyoji_agentflow.yamlio import dump_yaml


@pytest.fixture
def app_with_stale_release(tmp_path):
    app = App(tmp_path / "home", device_factory=lambda _: pytest.fail("offline test opened a device"))
    app.cfg.data["upstream"]["schedule"]["enabled"] = False
    app.cfg.data["upstream"]["auto_publish"] = True

    source = "oas:Demo"
    workflow = "oas_" + hashlib.sha256(source.encode()).hexdigest()[:12]
    staging = tmp_path / "staging"
    old_resource = staging / "resources" / "upstream" / "oas" / "Demo.yaml"
    old_resource.parent.mkdir(parents=True)
    old_resource.write_text(dump_yaml({
        "resources": {"BUTTON": {"type": "click", "rect": [10, 10, 20, 20]}},
    }), encoding="utf-8")
    raw = {
        "format": 1,
        "name": workflow,
        "resources": ["upstream/oas/Demo.yaml"],
        "states": [{
            "id": "work",
            "when": {"expr": "True"},
            "do": [
                {"click": "BUTTON"},
                {"stop": {"reason": "offline fixture", "result": "unknown"}},
            ],
        }],
        "source": {
            "origin": "oas", "entry_id": source, "fingerprint": "old-fingerprint",
            "commit": "old-commit", "verification": "structural",
            "converter_version": CONVERTER_VERSION,
        },
    }
    frozen = freeze_resources(raw, staging)
    for relative, content in frozen.items():
        target = app.ws.path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    mutable_resource = app.ws.path / "resources" / "upstream" / "oas" / "Demo.yaml"
    mutable_resource.parent.mkdir(parents=True, exist_ok=True)
    mutable_resource.write_text(dump_yaml({
        "resources": {"BUTTON": {"type": "click", "rect": [600, 600, 620, 620]}},
    }), encoding="utf-8")
    app.ws.workflow_path(workflow).write_text(dump_yaml(raw), encoding="utf-8")
    catalog = app.ws.path / "resources" / "upstream" / "oas" / "programs" / "index.yaml"
    catalog.parent.mkdir(parents=True, exist_ok=True)
    catalog.write_text(dump_yaml({"entries": [{"id": source, "fingerprint": "new-fingerprint"}]}),
                       encoding="utf-8")
    app.ws.git("add", "-A")
    app.ws.git("commit", "-qm", "offline stale upstream fixture")

    device = ReplayDevice([blank()])
    app.supervisor.controller_factory = lambda _instance, observe: Controller(
        device, HumanizeConfig(), observe=observe, sleep=lambda _seconds: None)
    app.supervisor.confirm = lambda *args, **kwargs: pytest.fail("auto-published workflow requested first-run approval")
    return app, workflow, device, frozen


def test_native_program_variant_keeps_its_scoped_workflow():
    task = next(iter(OAS_NATIVE_WORKFLOWS))
    variant = task + "#daily_sign"
    plan = load_plan({"task_aware": False, "items": [{"program": "oas:" + variant}]})
    expected = "oas_" + hashlib.sha256(("oas:" + variant).encode()).hexdigest()[:12]
    assert plan["items"][0]["workflow"] == expected
    assert plan["items"][0]["workflow"] != OAS_NATIVE_WORKFLOWS[task]
    complete = load_plan({"task_aware": False, "items": [{"program": "oas:" + task}]})
    assert complete["items"][0]["workflow"] == OAS_NATIVE_WORKFLOWS[task]


def test_marathon_executes_stale_published_workflow_with_immutable_resources(app_with_stale_release, tmp_path):
    app, workflow, device, frozen = app_with_stale_release
    app.sync = SimpleNamespace(
        due=lambda: False,
        sync=lambda **_kwargs: SimpleNamespace(status="failed", message="offline upstream fixture", details={}),
    )
    plan = load_plan({"task_aware": False, "home_between": False, "items": [{"program": "oas:Demo"}]})
    assert plan["items"][0]["workflow"] == workflow
    plan["sync_before_start"] = True

    job = app.plans.start(path=plan, rounds=1, out=tmp_path / "marathon", background=False, repair=False)

    assert job["status"] == "finished"
    assert len(device.inputs) == 1 and device.inputs[0][0] == "tap"
    assert 10 <= device.inputs[0][1] < 20 and 10 <= device.inputs[0][2] < 20
    summary = json.loads((tmp_path / "marathon" / "summary.json").read_text(encoding="utf-8"))
    assert summary["warnings"] and "offline upstream fixture" in summary["warnings"][0]
    execution = app.store.query("SELECT summary FROM runs WHERE workflow=? AND mode='run' ORDER BY id DESC LIMIT 1",
                               (workflow,))[0]
    evidence = json.loads(execution["summary"])["evidence"]
    assert evidence["source_fallback"]["fingerprint"] == "old-fingerprint"
    assert len(frozen) == 1 and next(iter(frozen)).startswith("resources/releases/")
