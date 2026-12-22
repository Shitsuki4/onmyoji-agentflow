from pathlib import Path

import numpy as np

from onmyoji_agentflow.workflow.engine import Runner
from onmyoji_agentflow.workflow.schema import load_workflow


class ObserveController:
    def sleep(self, *_):
        pass

    def log(self, *_args, **_kwargs):
        pass

    def tap(self, *_args, **_kwargs):
        raise AssertionError("diagnose must not send input")

    def capture(self):
        return None


def challenge_frame(workflow):
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    state = next(item for item in workflow.states if item["id"] == "challenge_0")
    points = state["when"]["all"][0]["colors"]
    for x, y, color in points:
        color = color.lstrip("#")
        red, green, blue = (int(color[index:index + 2], 16) for index in (0, 2, 4))
        frame[y, x] = (blue, green, red)
    return frame


def test_requested_orochi_layer_blocks_current_challenge():
    path = Path(__file__).parents[1] / "src/onmyoji_agentflow/data/workflows/orochi.yaml"
    workflow = load_workflow(path)
    runner = Runner(workflow, ObserveController(), params={"layer": 10})
    rows = runner.diagnose_frame(challenge_frame(workflow))
    selected = next(row for row in rows if row.get("selected"))
    assert selected["id"] == "layer_selection_required"
    assert not any(row.get("match") and row["id"].startswith("challenge_") for row in rows)


def test_default_orochi_layer_keeps_challenge_path_available():
    path = Path(__file__).parents[1] / "src/onmyoji_agentflow/data/workflows/orochi.yaml"
    workflow = load_workflow(path)
    runner = Runner(workflow, ObserveController(), params={"layer": 0})
    rows = runner.diagnose_frame(challenge_frame(workflow))
    assert not any(row.get("match") and row["id"] == "layer_selection_required" for row in rows)
    assert any(row.get("match") and row["id"] == "challenge_0" for row in rows)
