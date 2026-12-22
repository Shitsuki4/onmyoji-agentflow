"""Native whole-task mappings preserve existing scoped task identities."""
from __future__ import annotations

import hashlib
import json

from onmyoji_agentflow.convert.oas_native import OAS_NATIVE_WORKFLOWS
from onmyoji_agentflow.convert.programs import (CATALOG_VERSION, assttyys_func_fingerprint,
                                                build_catalog, oas_task_fingerprint)
from onmyoji_agentflow.convert.recipes import OAS_SCOPES
from onmyoji_agentflow.yamlio import load_yaml


def write_source(root, task):
    script = root / "tasks" / task / "script_task.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("raise RuntimeError('upstream must remain inert')\n", encoding="utf-8")
    return script


def catalog_entries(converted):
    return {entry["id"]: entry for entry in load_yaml(converted / "programs/index.yaml")["entries"]}


def legacy_fingerprint(entry, source):
    extra_names = ("entrypoint", "variant", "scope_description")
    material = {
        "version": CATALOG_VERSION,
        "id": entry["id"],
        "extra": {key: entry[key] for key in extra_names if key in entry},
        "files": {path: hashlib.sha256((source / path).read_text(encoding="utf-8-sig").encode()).hexdigest()
                  for path in entry["files"]},
        "resources": {},
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def test_whole_tasks_use_actual_native_names_while_scopes_remain_independent(tmp_path):
    source, converted = tmp_path / "oas", tmp_path / "converted"
    tasks = sorted(set(OAS_SCOPES) | {"GoryouRealm", "KekkaiUtilize", "Demo"})
    for task in tasks:
        write_source(source, task)
    build_catalog("oas", source, converted)
    entries = catalog_entries(converted)
    for task in tasks:
        whole = entries[f"oas:{task}"]
        if task in OAS_NATIVE_WORKFLOWS:
            assert whole["workflow"] == whole["native_workflow"] == OAS_NATIVE_WORKFLOWS[task]
        else:
            assert "native_workflow" not in whole
            assert whole["fingerprint"] == legacy_fingerprint(whole, source)
        for variant in OAS_SCOPES.get(task, {}):
            scoped = entries[f"oas:{task}#{variant}"]
            expected_name = "oas_" + hashlib.sha256(scoped["id"].encode()).hexdigest()[:12]
            assert scoped["workflow"] == expected_name
            assert scoped["workflow"] != whole["workflow"]
            assert "native_workflow" not in scoped
            assert scoped["fingerprint"] == legacy_fingerprint(scoped, source)


def test_catalog_native_fingerprints_ignore_unrelated_commits_and_track_source(tmp_path):
    source, converted = tmp_path / "oas", tmp_path / "converted"
    script = write_source(source, "Restart")
    write_source(source, "Pets")
    build_catalog("oas", source, converted, "a" * 40)
    before = catalog_entries(converted)
    build_catalog("oas", source, converted, "b" * 40)
    assert {key: entry["fingerprint"] for key, entry in catalog_entries(converted).items()} == {
        key: entry["fingerprint"] for key, entry in before.items()
    }
    script.write_text("raise RuntimeError('changed inert source')\n", encoding="utf-8")
    build_catalog("oas", source, converted, "c" * 40)
    after = catalog_entries(converted)
    assert after["oas:Restart"]["fingerprint"] != before["oas:Restart"]["fingerprint"]
    assert after["oas:Restart#daily_sign"]["fingerprint"] != before["oas:Restart#daily_sign"]["fingerprint"]
    assert after["oas:Pets"]["fingerprint"] == before["oas:Pets"]["fingerprint"]


def test_oas_task_fingerprint_tracks_images_after_non_image_items(tmp_path):
    source = tmp_path / "oas"
    task = source / "tasks" / "Component" / "SwitchSoul"
    task.mkdir(parents=True)
    (task / "click.json").write_text(json.dumps([
        {"itemName": "BUTTON", "roiFront": "1,2,3,4"},
        {"itemName": "ICON", "imageName": "icon.png", "roiFront": "1,2,3,4",
         "roiBack": "1,2,3,4"},
    ]), encoding="utf-8")
    image = task / "icon.png"
    image.write_bytes(b"old-image")
    before = oas_task_fingerprint(source, task)
    image.write_bytes(b"new-image")
    assert oas_task_fingerprint(source, task) != before


def test_assttyys_function_fingerprint_tracks_used_color_definition(tmp_path):
    source = tmp_path / "assttyys"
    script = source / "src/common/funcList/F001.ts"
    script.parent.mkdir(parents=True)
    script.write_text("id = 1; findColor('BTN');", encoding="utf-8")
    colors_before = {"BTN": {"points": [[1, 2, 0xFFFFFF]]}}
    colors_after = {"BTN": {"points": [[1, 2, 0x000000]]}}
    before = assttyys_func_fingerprint(source, script, colors_before, colors_before)
    after = assttyys_func_fingerprint(source, script, colors_after, colors_after)
    assert after != before
