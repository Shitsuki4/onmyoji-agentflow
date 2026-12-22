"""Sync publishes independent conversions and retains complete old releases."""
import pytest

from onmyoji_agentflow.app import App
from onmyoji_agentflow.convert import assttyys, oas, oas_native
from onmyoji_agentflow.sync import GEN, UP
from onmyoji_agentflow.workflow.schema import bundled_dir
from onmyoji_agentflow.yamlio import dump_yaml, load_yaml


@pytest.fixture
def native_env(tmp_path, monkeypatch):
    source = tmp_path / "oas"
    for task in ("Demo", "Other"):
        script = source / "tasks" / task / "script_task.py"
        script.parent.mkdir(parents=True)
        script.write_text("class ScriptTask:\n    def run(self): return 1\n", encoding="utf-8")
    state = {"failed": set(), "calls": [], "x": 10, "incomplete": set()}

    def resources(_source, dest):
        dest.mkdir(parents=True, exist_ok=True)
        tasks = {}
        for task in ("Demo", "Other"):
            doc = {"resources": {"I_BTN": {"type": "click", "rect": [state["x"], 10, 30, 30]}}}
            (dest / f"{task}.yaml").write_text(dump_yaml(doc), encoding="utf-8")
            images = dest / "images" / task
            images.mkdir(parents=True, exist_ok=True)
            (images / "marker.png").write_bytes(b"converted-image")
            tasks[task] = {"resources": 1}
        for task in state["incomplete"]:
            tasks[task]["status"] = "incomplete"
            tasks[task]["complete"] = False
        (dest / "report.json").write_text(__import__("json").dumps({"tasks": tasks}), encoding="utf-8")
        return {"tasks": tasks, "navigation": None}

    def builder(task):
        def compile(_source, _resources, *, calibrations=None):
            state["calls"].append(task)
            if task in state["failed"]:
                raise ValueError("source changed, needs translator")
            return {"complete": True, "workflow":
                    {"format": 1, "name": f"oas_{task.lower()}",
                     "resources": [f"upstream/oas/{task}.yaml"],
                     "states": [{"id": "go", "when": {"res": "I_BTN"},
                                 "do": [{"click": "I_BTN"}, {"stop": "done"}]}]}}
        return compile

    monkeypatch.setattr(oas, "convert", resources)
    monkeypatch.setattr(oas_native, "OAS_NATIVE_REGISTRY", {task: builder(task) for task in ("Demo", "Other")})
    monkeypatch.setattr(oas_native, "OAS_NATIVE_WORKFLOWS", {task: f"oas_{task.lower()}" for task in ("Demo", "Other")})
    app = App(tmp_path / "home", device_factory=lambda _: pytest.fail("sync must not access emulator"))
    app.sync.ucfg["auto_publish"] = True
    return app, source, state


def test_native_sync_incremental_failure_preserves_workflow_and_resources(native_env):
    app, source, state = native_env
    first = app.sync.sync(local=source, translate=False)
    assert first.status == "merged", first.details
    assert state["calls"] == ["Demo", "Other"]
    before = app.ws.read_bytes("workflows/oas_demo.yaml")
    assert app.supervisor.load("oas_demo").resources["I_BTN"]["rect"][0] == 10
    other = app.ws.read_bytes("workflows/oas_other.yaml")
    baseline = app.ws.read_bytes(f"{GEN}/workflows/oas_demo.yaml")

    state["calls"].clear()
    second = app.sync.sync(local=source, translate=False)
    assert second.status == "unchanged", second.details
    assert state["calls"] == []
    assert before is not None
    assert app.ws.read_bytes("workflows/oas_demo.yaml") == before

    script = source / "tasks/Demo/script_task.py"
    script.write_text(script.read_text(encoding="utf-8") + "# upstream changed\n", encoding="utf-8")
    state["failed"].add("Demo")
    third = app.sync.sync(local=source, translate=False)
    assert third.status == "merged", third.details
    assert state["calls"] == ["Demo"]
    assert app.ws.read_bytes("workflows/oas_demo.yaml") == before
    assert app.ws.read_bytes(f"{GEN}/workflows/oas_demo.yaml") == baseline
    assert app.ws.read_bytes("workflows/oas_other.yaml") == other
    jobs = [row for row in app.programs.list() if row["entry_id"] == "oas:Demo"]
    assert jobs[0]["status"] != "runnable"

    state["x"] = 11
    fourth = app.sync.sync(local=source, translate=False)
    assert fourth.status == "merged", fourth.details
    assert app.supervisor.load("oas_demo").resources["I_BTN"]["rect"][0] == 10
    assert load_yaml(app.ws.path / f"{UP}/oas/Demo.yaml")["resources"]["I_BTN"]["rect"][0] == 11
    assert app.supervisor.load("oas_other").resources["I_BTN"]["rect"][0] == 11


def test_incomplete_oas_task_retains_published_assets_and_blocks_program_translation(native_env):
    app, source, state = native_env
    first = app.sync.sync(local=source, translate=False)
    assert first.status == "merged", first.details
    before_yaml = app.ws.read_bytes(f"{UP}/oas/Demo.yaml")
    before_workflow = app.ws.read_bytes("workflows/oas_demo.yaml")

    state["x"] = 25
    state["incomplete"].add("Demo")
    script = source / "tasks/Demo/script_task.py"
    script.write_text(script.read_text(encoding="utf-8") + "# input changed\n", encoding="utf-8")
    second = app.sync.sync(local=source, translate=False)

    assert second.status == "merged", second.details
    assert app.ws.read_bytes(f"{UP}/oas/Demo.yaml") == before_yaml
    assert app.ws.read_bytes("workflows/oas_demo.yaml") == before_workflow
    assert load_yaml(app.ws.path / f"{UP}/oas/Other.yaml")["resources"]["I_BTN"]["rect"][0] == 25
    job = next(row for row in app.programs.list(source="oas") if row["entry_id"] == "oas:Demo")
    assert job["status"] == "blocked"
    assert "不完整" in job["note"]
    assert second.details["conversion"]["oas"]["incomplete_tasks"]["Demo"]["publication"] == "previous"

    # Once the prior report marks this task incomplete, a later incomplete
    # conversion must not carry forward its retained YAML or image directory.
    state["x"] = 35
    script.write_text(script.read_text(encoding="utf-8") + "# failed again\n", encoding="utf-8")
    third = app.sync.sync(local=source, translate=False)

    assert third.status == "merged", third.details
    assert not (app.ws.path / f"{UP}/oas/Demo.yaml").exists()
    assert not (app.ws.path / f"{UP}/oas/images/Demo").exists()
    blocked = third.details["conversion"]["oas"]["incomplete_tasks"]["Demo"]
    assert blocked["publication"] == "blocked"
    assert f"{UP}/oas/Demo.yaml" not in third.details.get("upstream_changed_resource_refs", [])


def test_single_source_sync_keeps_other_generated_baseline(native_env):
    app, source, state = native_env
    assert app.sync.sync(local=source, translate=False).status == "merged"
    before = app.ws.read_bytes(f"{GEN}/workflows/oas_demo.yaml")
    preserved = f"{GEN}/workflows/assttyys_owned.yaml"
    branch, _ = app.ws.propose("fixture", "data", {preserved: b"source-owned-baseline"}, "fixture")
    app.ws.merge(branch, "fixture")
    app.ws.delete_branch(branch)
    state["x"] = 12
    result = app.sync.sync(local=source, only=["oas"], translate=False)
    assert result.status == "merged", result.details
    assert app.ws.read_bytes(preserved) == b"source-owned-baseline"
    assert app.ws.read_bytes(f"{GEN}/workflows/oas_demo.yaml") != before


def test_catalog_conversion_reuses_unchanged_functions_and_tasks(tmp_path, monkeypatch):
    from onmyoji_agentflow.sync import Fetched, convert_sources
    from onmyoji_agentflow.convert import build_mvp

    source = tmp_path / "source"
    common = source / "src/common"
    funcs = common / "funcList"
    funcs.mkdir(parents=True)
    (common / "multiDetectColors.ts").write_text(
        "export const multiDetectColors: IMultiDetectColors = {'screen': {desc: [1280,720,[[0,1,2,0xffffff]]]}};\n",
        encoding="utf-8")
    (common / "multiFindColors.ts").write_text(
        "export const multiFindColors: IMultiFindColors = {};\n", encoding="utf-8")
    (common / "schemeList.ts").write_text("[{schemeName: 'demo', list: [1,2]}]", encoding="utf-8")
    for fid in (1, 2):
        text = (f"export class Func {{ id = {fid}; name = 'f{fid}'; "
                "operator: IFuncOperatorOrigin[] = [{desc: 'screen', "
                "oper: [[0,1280,720,1,2,3,4,500]]}]; }")
        (funcs / f"F{fid:03d}.ts").write_text(text, encoding="utf-8")

    tasks = source / "tasks"
    for name in ("Demo", "Other"):
        folder = tasks / name
        folder.mkdir(parents=True)
        (folder / "script_task.py").write_text("class ScriptTask: pass\n", encoding="utf-8")
        (folder / "click.json").write_text(
            '[{"itemName":"button","roiFront":"1,2,3,4","roiBack":"0,0,1,1"}]', encoding="utf-8")
    (tasks / "GameUi").mkdir()
    (tasks / "GameUi/default_pages.py").write_text("page_main = Page(G.I_MAIN)\n", encoding="utf-8")

    def skip_build(*args, **kwargs):
        return []

    monkeypatch.setattr(build_mvp, "build_all", skip_build)
    ass_calls, oas_calls, navigation_calls = [], [], []
    real_ass, real_oas = assttyys.convert, oas.convert

    def track_ass(root, out, **kwargs):
        ass_calls.extend(sorted(kwargs.get("func_ids") or []))
        return real_ass(root, out, **kwargs)

    def track_oas(root, out, **kwargs):
        oas_calls.extend(kwargs.get("tasks") or [])
        navigation_calls.append(kwargs.get("navigation"))
        return real_oas(root, out, **kwargs)

    monkeypatch.setattr(assttyys, "convert", track_ass)
    monkeypatch.setattr(oas, "convert", track_oas)
    fetched = {"assttyys": Fetched("assttyys", source, "a" * 40, "local"),
               "oas": Fetched("oas", source, "b" * 40, "local")}

    prefixes, errors, _ = convert_sources(fetched, tmp_path / "first")
    assert not errors and prefixes
    ass_calls.clear()
    oas_calls.clear()
    navigation_calls.clear()
    prefixes, errors, _ = convert_sources(
        fetched, tmp_path / "second", previous=tmp_path / "first")
    assert not errors and prefixes
    assert ass_calls == [] and oas_calls == []
    assert navigation_calls == [False]
    assert (tmp_path / "second/resources/upstream/oas/navigation.yaml").is_file()

    nav_source = tasks / "GameUi/default_pages.py"
    nav_source.write_text("page_main = Page(G.I_MAIN)\npage_other = Page(G.I_OTHER)\n", encoding="utf-8")
    ass_calls.clear(); oas_calls.clear(); navigation_calls.clear()
    _, errors, _ = convert_sources(fetched, tmp_path / "navigation", previous=tmp_path / "second")
    assert not errors
    assert ass_calls == [] and oas_calls == [] and navigation_calls == [True]
    assert (tmp_path / "navigation/resources/upstream/oas/navigation.yaml").is_file()

    path = funcs / "F001.ts"
    path.write_text(path.read_text() + "\n// changed\n", encoding="utf-8")
    (tasks / "Demo/click.json").write_text(
        '[{"itemName":"button","roiFront":"2,2,3,4","roiBack":"0,0,1,1"}]', encoding="utf-8")
    ass_calls.clear()
    oas_calls.clear()
    _, errors, _ = convert_sources(fetched, tmp_path / "third", previous=tmp_path / "second")
    assert not errors
    assert ass_calls == [1]
    assert oas_calls == ["Demo"]

    # Removing a source entry removes its converted artifact and catalog row.
    (funcs / "F002.ts").unlink()
    import shutil
    shutil.rmtree(tasks / "Other")
    ass_calls.clear()
    oas_calls.clear()
    _, errors, _ = convert_sources(fetched, tmp_path / "fourth", previous=tmp_path / "third")
    assert not errors
    assert not (tmp_path / "fourth/snapshot/resources/upstream/assttyys/funcs/002.yaml").exists()
    assert not (tmp_path / "fourth/snapshot/resources/upstream/oas/Other.yaml").exists()
    assert ass_calls == [2]
    assert oas_calls == []


def test_sync_rollback_reverts_all_its_publications(native_env, monkeypatch):
    app, source, _state = native_env
    start = app.ws.head()

    def publish_extra(report, translate, root=None, base=None):
        if root is None:
            return []
        ids = []
        for name in ("one", "two"):
            branch, commit = app.ws.propose(name, "data", {f"resources/{name}.txt": name}, "translation fixture")
            cid = app.store.execute("INSERT INTO changes(created,workflow,kind,branch,commit_id,status,note) VALUES (?,?,?,?,?,?,?)",
                                    (0, name, "data", branch, commit, "proposed", "fixture")).lastrowid
            app.supervisor.merge_change(cid)
            ids.append(cid)
        report.setdefault("change_ids", []).extend(ids)
        return ids

    monkeypatch.setattr(app.sync, "_programs", publish_extra)
    result = app.sync.sync(local=source)
    assert result.status == "merged", result.details
    assert len(result.details["published_commits"]) == 3
    app.sync.rollback(result.id)
    assert app.ws.git("diff", "--name-only", start, "main") == ""
    assert app.sync.get(result.id)["status"] == "rolled_back"
