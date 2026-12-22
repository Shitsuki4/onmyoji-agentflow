"""Automatic publication of translated upstream programs."""
import json
import hashlib
import shutil

import pytest

from onmyoji_agentflow.app import App
from onmyoji_agentflow.convert.programs import build_catalog
from onmyoji_agentflow.yamlio import dump_yaml


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def proposal():
    return {
        "complete": True,
        "unsupported": [],
        "notes": "完整转换",
        "workflow": {
            "format": 1,
            "name": "ignored",
            "resources": ["upstream/oas/Demo.yaml"],
            "states": [{
                "id": "prepare",
                "when": {"text": "准备"},
                "do": [{"click": "I_BUTTON"},
                       {"stop": {"reason": "有界执行结束", "result": "unknown"}}],
            }],
        },
    }


class LLM:
    def chat(self, messages, **kwargs):
        return json.dumps(proposal(), ensure_ascii=False)


@pytest.fixture
def app(tmp_path):
    source = tmp_path / "oas"
    converted = tmp_path / "converted"
    put(source / "tasks/Demo/script_task.py", "class ScriptTask:\n    def run(self): return 1\n")
    put(source / "tasks/Demo/config.py", "enabled = False\n")
    put(converted / "Demo.yaml", dump_yaml({
        "resources": {"I_BUTTON": {"type": "click", "rect": [10, 10, 20, 20]}},
    }))
    build_catalog("oas", source, converted, "a" * 40)

    result = App(tmp_path / "home", device_factory=lambda _: pytest.fail("不能访问设备"))
    shutil.copytree(converted, result.ws.path / "resources/upstream/oas")
    result.ws.git("add", "-A")
    result.ws.git("commit", "-qm", "fixture catalog")
    result.programs.index(result.ws.path, "main")
    return result


def job(app):
    return next(row for row in app.programs.list() if row["entry_id"] == "oas:Demo")


def test_explicit_auto_publish_uses_static_validation_and_merges_without_user_or_device(app, monkeypatch):
    monkeypatch.setattr(app.supervisor, "confirm",
                        lambda *args, **kwargs: pytest.fail("自动发布不应等待用户确认"))
    before = app.ws.head()

    result = app.programs.propose(job(app)["id"], proposal(), auto_publish=None)

    assert result["status"] == "runnable"
    assert app.ws.head() != before
    stored_job = app.store.query("SELECT status,change_id FROM program_jobs WHERE id=?",
                                 (job(app)["id"],))[0]
    change = app.store.query("SELECT status,merged_commit,validation FROM changes WHERE id=?",
                             (stored_job["change_id"],))[0]
    assert stored_job["status"] == "runnable"
    assert job(app)["status"] == "runnable"
    assert change["status"] == "merged" and change["merged_commit"]
    assert json.loads(change["validation"])["verification"] == "unverified"
    assert app.ws.workflow_path(job(app)["workflow"]).is_file()
    workflow_raw = app.ws.read(job(app)["workflow"], "main") if False else None
    import yaml
    workflow_raw = yaml.safe_load(app.ws.read(f"workflows/{job(app)['workflow']}.yaml"))
    snapshot = workflow_raw["resources"][0]
    assert snapshot.startswith("releases/")
    snapshot_path = app.ws.path / "resources" / snapshot
    assert snapshot_path.is_file()
    assert app.ws.read_bytes(f"resources/{snapshot}", change["merged_commit"]) == snapshot_path.read_bytes()


def test_manual_propose_keeps_waiting_user_default(app):
    result = app.programs.propose(job(app)["id"], proposal())

    assert result["status"] == "waiting_user"
    assert app.store.query("SELECT status FROM changes WHERE id=?", (result["change_id"],))[0]["status"] == "waiting_user"
    assert app.store.query("SELECT status FROM program_jobs WHERE id=?", (job(app)["id"],))[0]["status"] == "waiting_user"
    assert not app.ws.workflow_path("oas_Demo").exists()


def test_compile_uses_upstream_auto_publish_default(app):
    app.programs.llm = LLM()

    result = app.programs.compile(job(app)["id"], auto_publish=None)[0]

    assert result["status"] == "runnable"
    assert app.store.query("SELECT status FROM changes WHERE id=?", (result["change_id"],))[0]["status"] == "merged"

    source = app.store.query("SELECT id FROM program_jobs WHERE entry_id=?", ("oas:Demo",))[0]
    assert app.store.query("SELECT status FROM program_jobs WHERE id=?", (source["id"],))[0]["status"] == "runnable"


def test_config_can_disable_compile_auto_publish(app):
    app.cfg.data["upstream"]["auto_publish"] = False
    app.programs.llm = LLM()

    result = app.programs.compile(job(app)["id"], auto_publish=None)[0]

    assert result["status"] == "waiting_user"
    assert app.store.query("SELECT status FROM changes WHERE id=?", (result["change_id"],))[0]["status"] == "waiting_user"


def test_freezing_resource_snapshots_never_dirties_main(app):
    before = app.ws.head()
    result = app.programs.propose(job(app)["id"], proposal(), auto_publish=True)
    assert result["status"] == "runnable"
    assert app.ws.head() != before
    assert not app.ws.git("status", "--porcelain", "--untracked-files=all")
