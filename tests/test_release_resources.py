"""Published workflow resources stay consistent across upstream updates."""
import copy
from pathlib import Path

import pytest

from onmyoji_agentflow.errors import WorkflowError
from onmyoji_agentflow.releases import freeze_resources
from onmyoji_agentflow.sync import _expanded_resource_names
from onmyoji_agentflow.workflow.schema import load_workflow
from onmyoji_agentflow.yamlio import dump_yaml


def test_freeze_keeps_namespace_images_masks_and_old_bytes(tmp_path):
    resource = tmp_path / "resources/upstream/oas/Demo.yaml"
    resource.parent.mkdir(parents=True)
    (resource.parent / "image.png").write_bytes(b"old image")
    (resource.parent / "mask.png").write_bytes(b"old mask")
    resource.write_text(dump_yaml({"source": "upstream", "resources": {
        "I_BTN": {"type": "image", "file": "image.png", "mask_file": "mask.png",
                  "roi": [0, 0, 20, 20], "front": [0, 0, 20, 20]},
    }}), encoding="utf-8")
    raw = {"format": 1, "name": "demo", "resource_namespaces": True,
           "resources": ["upstream/oas/Demo.yaml"],
           "states": [{"id": "seen", "when": {"res": "Demo::I_BTN"}, "do": []}]}
    original = copy.deepcopy(raw)
    files = freeze_resources(raw, tmp_path)
    assert len(files) == 3
    assert raw["resources"][0].endswith("/Demo.yaml")
    ref = raw["resources"][:]
    assert freeze_resources(raw, tmp_path) == {}
    assert raw["resources"] == ref
    (resource.parent / "image.png").write_bytes(b"new image")
    (resource.parent / "mask.png").write_bytes(b"new mask")
    workflow = load_workflow(raw, [tmp_path / "resources"])
    assert Path(workflow.resources["Demo::I_BTN"]["path"]).read_bytes() == b"old image"
    assert Path(workflow.resources["Demo::I_BTN"]["mask_path"]).read_bytes() == b"old mask"
    freeze_resources(original, tmp_path)
    assert original["resources"] != ref


def test_freeze_rejects_missing_and_outside_resources(tmp_path):
    with pytest.raises(WorkflowError):
        freeze_resources({"resources": ["missing.yaml"]}, tmp_path)
    with pytest.raises(WorkflowError):
        freeze_resources({"resources": ["../outside.yaml"]}, tmp_path)


def test_freeze_ignores_missing_image_for_unreferenced_resource(tmp_path):
    from onmyoji_agentflow.yamlio import load_yaml

    resource = tmp_path / "resources/upstream/oas/Restart.yaml"
    resource.parent.mkdir(parents=True)
    resource.write_text(dump_yaml({"resources": {
        "I_USED": {"type": "image", "file": "present.png", "roi": [0, 0, 4, 4], "front": [0, 0, 4, 4]},
        "I_UNUSED": {"type": "image", "file": "absent.png", "roi": [0, 0, 4, 4], "front": [0, 0, 4, 4]},
    }}), encoding="utf-8")
    (resource.parent / "present.png").write_bytes(b"used")
    raw = {"format": 1, "name": "restart", "resources": ["upstream/oas/Restart.yaml"],
           "states": [{"id": "used", "when": {"res": "I_USED"}, "do": []}]}

    frozen = freeze_resources(raw, tmp_path)
    doc = load_yaml(tmp_path / "resources" / raw["resources"][0])
    assert len(frozen) == 2
    assert set(doc["resources"]) == {"I_USED"}


def test_resource_freeze_includes_resources_referenced_by_included_states(tmp_path):
    from onmyoji_agentflow.yamlio import load_yaml

    workflow_dir = tmp_path / "workflows"
    workflow_dir.mkdir()
    (workflow_dir / "battle.yaml").write_text(
        "states:\n- id: result\n  when: {res: RESULT_SCREEN}\n  do: []\n", encoding="utf-8")
    raw = {
        "format": 1, "name": "wrapper",
        "resources": ["assttyys/colors.yaml"],
        "include_states": [{"workflow": "battle", "ids": ["result"]}],
        "states": [{"id": "start", "when": {"expr": "True"}, "do": []}],
    }
    colors = tmp_path / "resources/upstream/assttyys/colors.yaml"
    colors.parent.mkdir(parents=True)
    colors.write_text(dump_yaml({"resources": {
        "RESULT_SCREEN": {"type": "colors", "points": [[1, 2, "#ffffff"]]},
        "UNUSED": {"type": "colors", "points": [[3, 4, "#000000"]]},
    }}), encoding="utf-8")

    used = _expanded_resource_names(raw, workflow_dir)
    assert used == {"RESULT_SCREEN"}
    freeze_resources(raw, tmp_path, resource_names=used)
    published_ref = raw["resources"][0]
    frozen = load_yaml(tmp_path / "resources" / published_ref)
    assert set(frozen["resources"]) == {"RESULT_SCREEN"}
