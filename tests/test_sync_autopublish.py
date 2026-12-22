"""Focused coverage for automatic publication of converted upstream workflows."""

import pytest

from onmyoji_agentflow.config import DEFAULT_CONFIG, validate_setting
from onmyoji_agentflow import sync as syncmod
from onmyoji_agentflow.sync import GEN

from test_sync import _main_file, _used_resource, env


def test_upstream_auto_publish_defaults_to_true():
    assert DEFAULT_CONFIG["upstream"]["auto_publish"] is True
    assert DEFAULT_CONFIG["upstream"]["schedule"]["enabled"] is True
    validate_setting("upstream.auto_publish", False)
    with pytest.raises(ValueError):
        validate_setting("upstream.auto_publish", "yes")


def test_workflow_change_auto_publishes_after_structure_check(env, monkeypatch):
    app, up, src = env
    app.sync.ucfg["auto_publish"] = True
    first = app.sync.sync(local=src)
    assert first.status == "merged", first.message
    assert b"releases/" in app.ws.read_bytes("workflows/orochi.yaml")

    up.workflow_edits["orochi"] = lambda doc: doc.__setitem__(
        "description", (doc.get("description") or "") + " upstream update")
    up.commit["assttyys"] = "c" * 40

    monkeypatch.setattr(app.supervisor, "_validate_in",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("legacy validation called")))
    monkeypatch.setattr(app.supervisor, "_run_once",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("simulator called")))

    result = app.sync.sync(local=src, instance="main")

    assert result.status == "merged", result.message
    assert "workflows/orochi.yaml" in result.details["diff"]["files"]["modified"]
    validation = result.details["validation"]["orochi"]
    assert validation["verification"] == "structural"
    assert "replay" not in validation and "observe" not in validation and "trial" not in validation
    assert "upstream update" in _main_file(app, "workflows/orochi.yaml")
    change = app.store.query("SELECT status FROM changes WHERE id=?", (result.change_ids[0],))[0]
    assert change["status"] == "merged"


def test_first_native_workflow_publishes_without_existing_main_version(env, monkeypatch):
    app, up, src = env
    app.sync.ucfg["auto_publish"] = True
    original = up.convert

    def add_first_workflow(fetched, out, **kwargs):
        prefixes, errors, report = original(fetched, out, **kwargs)
        path = out / GEN / "workflows" / "oas_first_task.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(__import__("yaml").safe_dump({
            "format": 1, "name": "oas_first_task", "resources": [],
            "states": [{"id": "done", "when": {"expr": "True"},
                        "do": [{"stop": {"reason": "complete"}}]}],
            "source": {"origin": "oas", "entry_id": "oas:first",
                        "fingerprint": "first-fingerprint", "verification": "structural"},
        }), encoding="utf-8")
        prefixes[str(path.relative_to(out).as_posix())] = "oas"
        catalog = out / "resources/upstream/oas/programs"
        catalog.mkdir(parents=True, exist_ok=True)
        (catalog / "index.yaml").write_text(__import__("yaml").safe_dump({
            "format": 1, "source": "oas", "entries": [{
                "id": "oas:first", "title": "First",
                "fingerprint": "first-fingerprint", "commit": "b" * 40,
                "workflow": "oas_first_task", "kind": "task", "files": [],
                "entry_files": [], "resource_files": [],
            }],
        }, allow_unicode=True), encoding="utf-8")
        prefixes["resources/upstream/oas/programs/"] = "oas"
        return prefixes, errors, report

    monkeypatch.setattr(syncmod, "convert_sources", add_first_workflow)
    result = app.sync.sync(local=src)

    assert result.status == "merged", result.message
    assert app.ws.workflow_path("oas_first_task").is_file()
    assert result.details["validation"]["oas_first_task"]["verification"] == "structural"


def test_auto_publish_does_not_approve_modified_local_workflow(env):
    app, _up, src = env
    app.sync.ucfg["auto_publish"] = True
    path = app.ws.workflow_path("orochi")
    raw = __import__("yaml").safe_load(path.read_text(encoding="utf-8"))
    raw["description"] = "local-only change"
    path.write_text(__import__("yaml").safe_dump(raw, allow_unicode=True), encoding="utf-8")
    app.ws.git("add", "-A")
    app.ws.git("commit", "-qm", "local edit before first upstream sync")

    result = app.sync.sync(local=src)

    assert result.status == "waiting_user", result.message
    assert result.details["validation"]["orochi"]["verification"] != "structural"
    assert "local-only change" in app.ws.workflow_path("orochi").read_text(encoding="utf-8")


def test_recognition_change_auto_publishes_without_replay(env, monkeypatch):
    app, up, src = env
    app.sync.ucfg["auto_publish"] = True
    first = app.sync.sync(local=src)
    assert first.status == "merged", first.message
    used = _used_resource(app)
    points = up.colors["resources"][used]["points"]
    points[0] = [points[0][0] + 1, points[0][1], points[0][2]]
    up.commit["assttyys"] = "d" * 40

    monkeypatch.setattr(app.supervisor, "_validate_in",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("legacy validation called")))
    monkeypatch.setattr(app.supervisor, "_run_once",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("simulator called")))

    result = app.sync.sync(local=src, instance="main")

    assert result.status == "merged", result.message
    # Publishing an immutable resource snapshot changes the workflow reference
    # in the same candidate, so the effective release is workflow+resource.
    assert result.details["kind"] == "workflow"
    assert result.details["validation"]["orochi"]["verification"] == "structural"
    current = _main_file(app, "resources/assttyys/colors.yaml")
    assert str(points[0][0]) in current


def test_structure_failure_keeps_previous_workflow(env, monkeypatch):
    app, up, src = env
    app.sync.ucfg["auto_publish"] = True
    assert app.sync.sync(local=src).status == "merged"
    before = _main_file(app, "workflows/orochi.yaml")
    up.workflow_edits["orochi"] = lambda doc: doc["states"][0].__setitem__("when", {"invalid": True})
    up.commit["assttyys"] = "e" * 40

    monkeypatch.setattr(app.supervisor, "_validate_in",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("legacy validation called")))
    monkeypatch.setattr(app.supervisor, "_run_once",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("simulator called")))

    result = app.sync.sync(local=src, instance="main")

    assert result.status == "broken", result.message
    assert _main_file(app, "workflows/orochi.yaml") == before
    assert result.details["validation"]["orochi"]["failed_step"]
    change = app.store.query("SELECT status FROM changes WHERE id=?", (result.change_ids[0],))[0]
    assert change["status"] == "rejected"
