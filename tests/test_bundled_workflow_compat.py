from pathlib import Path

import yaml


WORKFLOW_DIR = Path(__file__).parents[1] / "src" / "onmyoji_agentflow" / "data" / "workflows"
COMPAT_NAME = "探索地图界面_实机兼容"
DARK_COMPAT_NAME = "探索地图界面_实机兼容_暗色"
COMPAT_POINTS = [[36, 36, "#f7e3a5"], [117, 26, "#f7efb5"], [1164, 25, "#d6b289"], [1223, 23, "#d6ad86"], [1165, 157, "#c4ae89"]]
DARK_COMPAT_POINTS = [[36, 36, "#b8a97a"], [117, 26, "#bbb289"], [1164, 25, "#a18566"], [1223, 23, "#9f8263"], [1165, 157, "#938363"]]


def load_workflow(name: str) -> dict:
    with (WORKFLOW_DIR / f"{name}.yaml").open(encoding="utf-8") as stream:
        return yaml.safe_load(stream)


def walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


def test_bundled_page_workflows_load_with_mumu_compat_resource():
    for name in ("home", "exploration", "daily_rewards", "orochi", "realm_raid"):
        workflow = load_workflow(name)
        resource = workflow["inline_resources"][COMPAT_NAME]
        assert resource["type"] == "colors"
        assert resource["points"] == COMPAT_POINTS
        dark = workflow["inline_resources"][DARK_COMPAT_NAME]
        assert dark["type"] == "colors"
        assert dark["points"] == DARK_COMPAT_POINTS
        assert any(node.get("res") == COMPAT_NAME for node in walk(workflow))
        assert any(node.get("res") == DARK_COMPAT_NAME for node in walk(workflow))


def test_bundled_exploration_contains_color_and_ocr_chapter_fallback():
    workflow = load_workflow("exploration")
    nodes = list(walk(workflow))
    assert any(node.get("find") == "探索_主线章节标题" and node.get("pick") == "last" for node in nodes)
    assert any(node.get("pattern") == "第[一二三四五六七八九十百零两0-9]+章" and node.get("pick") == "last" for node in nodes)
    assert any(node.get("res") == "探索地图界面" for node in nodes)
    assert any(node.get("res") == COMPAT_NAME for node in nodes)


def test_dark_mumu_snapshot_matches_dark_compatibility_anchors():
    import cv2
    import numpy as np

    from onmyoji_agentflow.vision.colors import compare_colors

    image = WORKFLOW_DIR.parents[3] / ".tmp" / "mumu-exploration-entry-20261222.png"
    if not image.is_file():
        return
    frame = cv2.imread(str(image), cv2.IMREAD_COLOR)
    assert frame is not None
    workflow = load_workflow("exploration")
    assert not compare_colors(frame, workflow["inline_resources"][COMPAT_NAME]["points"], 93)
    assert compare_colors(frame, workflow["inline_resources"][DARK_COMPAT_NAME]["points"], 93)
