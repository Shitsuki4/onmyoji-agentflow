"""Recognition branches may authorize only their own positive click targets."""
import copy

import pytest

from helpers import FakeClock, blank, fake_text_reader, register_texts
from onmyoji_agentflow.device.base import Controller
from onmyoji_agentflow.device.replay import ReplayDevice
from onmyoji_agentflow.errors import WorkflowError
from onmyoji_agentflow.workflow.engine import Runner
from onmyoji_agentflow.workflow.schema import load_workflow


def make_runner(condition=None, actions=None, **kwargs):
    raw = {"format": 1, "name": "targets", "vars": {"opened": 0}, "states": [
        {"id": "target", "when": condition or {"expr": "True"},
         "do": actions or [{"stop": "done"}]}]}
    return Runner(load_workflow(raw), Controller(ReplayDevice([blank()]), sleep=lambda _: None),
                  text_reader=fake_text_reader, **kwargs)


@pytest.mark.parametrize("condition", [
    {"any": [{"all": [{"text": "wrong"}, {"expr": "False"}]}, {"expr": "True"}]},
    {"not": {"all": [{"text": "wrong"}, {"expr": "False"}]}},
    {"all": [{"expr": "True"}, {"not": {"text": "absent"}}]},
])
def test_successful_guards_preserve_prior_positive_target(condition):
    image = register_texts(blank(), [("wrong", 70, 90)])
    runner = make_runner()
    runner._found, runner._found_box = (400, 200), (400, 200, 60, 30)
    assert runner._match(condition, image)
    assert runner._found == (400, 200)
    assert runner._found_box == (400, 200, 60, 30)


@pytest.mark.parametrize("condition", [
    {"all": [{"text": "wrong"}, {"expr": "False"}]},
    {"any": [{"all": [{"text": "wrong"}, {"expr": "False"}]}, {"text": "absent"}]},
    {"not": {"text": "wrong"}},
])
def test_failed_and_negated_conditions_do_not_export_targets(condition):
    runner = make_runner()
    assert not runner._match(condition, register_texts(blank(), [("wrong", 70, 90)]))
    assert runner._found is None and runner._found_box is None


def test_any_keeps_only_successful_branch_target_and_expr_does_not_erase_it():
    runner = make_runner()
    image = register_texts(blank(), [("wrong", 70, 90), ("探索", 679, 137)])
    condition = {"all": [{"any": [
        {"all": [{"text": "wrong"}, {"expr": "False"}]}, {"text": "探索"},
    ]}, {"expr": "True"}]}
    assert runner._match(condition, image)
    assert runner._found == (679, 137)


def test_branch_exception_restores_coordinates_and_is_not_negated_into_success():
    runner = make_runner()
    runner._found = (400, 200)
    with pytest.raises(WorkflowError):
        runner._match({"not": {"all": [{"text": "wrong"}, {"unknown": True}]}},
                      register_texts(blank(), [("wrong", 70, 90)]))
    assert runner._found == (400, 200)


def test_click_found_cannot_use_coordinate_from_failed_any_branch():
    condition = {"any": [{"all": [{"text": "wrong"}, {"expr": "False"}]}, {"expr": "True"}]}
    runner = make_runner(condition, [{"click_found": True}])
    rows = runner.diagnose_frame(register_texts(blank(), [("wrong", 70, 90)]))
    assert rows[0]["selected"] and rows[0]["found"] is None
    assert rows[0]["click_targets"] == []
    assert "正向识别坐标" in rows[0]["action_preview"][0]["error"]
    assert runner.ctl.device.inputs == []


def test_diagnose_preview_uses_initial_vars_and_restores_runner_state():
    runner = make_runner({"expr": "opened == 2"},
                         [{"inc": "opened"}, {"click": [10, 20, 30, 40]}],
                         initial_vars={"opened": 2})
    runner._found, runner._found_box = (80, 90), (80, 90, 10, 10)
    before = copy.deepcopy(runner.wf.raw)
    for _ in range(2):
        rows = runner.diagnose_frame(blank())
        assert rows[0]["selected"]
        assert rows[0]["click_targets"][0]["rect"] == [10, 20, 30, 40]
        assert rows[0]["click_targets"][0]["in_bounds"]
    assert runner.vars == {}
    assert runner._found == (80, 90) and runner._found_box == (80, 90, 10, 10)
    assert runner.wf.raw == before
    assert runner.ctl.device.inputs == [] and runner.ctl.ops == []


def test_diagnose_shadowed_ocr_writes_do_not_change_other_alternatives():
    raw = {"format": 1, "name": "priority", "vars": {"seen": "''"}, "states": [
        {"id": "first", "when": {"expr": "True"}, "do": [{"stop": "done"}]},
        {"id": "alternative", "when": {"text": "探索", "var": "seen"}, "do": [{"stop": "unused"}]},
        {"id": "last", "when": {"expr": "seen == '探索'"}, "do": [{"stop": "unused"}]},
    ]}
    runner = make_runner()
    runner.wf = load_workflow(raw)
    rows = runner.diagnose_frame(register_texts(blank(), [("探索", 679, 137)]))
    assert rows[0]["selected"]
    assert rows[1]["match"] and rows[1]["shadowed"] and not rows[1]["selected"]
    assert not rows[2]["match"]


def test_diagnose_does_not_select_after_condition_error():
    runner = make_runner()
    runner.wf.raw["states"].insert(0, {"id": "broken", "when": {"unknown": True}, "do": []})
    rows = runner.diagnose_frame(blank())
    assert "error" in rows[0]
    assert rows[1]["match"] and not rows[1]["selected"]


def test_recheck_resolves_click_target_on_the_fresh_frame():
    condition = {"all": [{"text": "探索"}, {"not": {"all": [
        {"text": "guard"}, {"expr": "False"},
    ]}}]}
    runner = make_runner(condition, [{"click_found": True, "offset": [-5, -5, 5, 5],
                                      "recheck": True, "delay": 0}], max_actions=1, clock=FakeClock(.01))
    old = register_texts(blank(40), [("探索", 200, 200), ("guard", 30, 40)])
    fresh = register_texts(blank(80), [("探索", 679, 137), ("guard", 50, 60)])
    runner.ctl.device = ReplayDevice([old, fresh])
    result = runner.run()
    assert result.actions == 1, result.summary()
    assert runner.ctl.ops[0]["rect"] == [674, 132, 684, 142]
    assert len(runner.ctl.device.inputs) == 1


def test_out_of_bounds_fixed_click_is_blocked_before_device_input():
    runner = make_runner({"expr": "True"}, [
        {"click": [1275, 715, 1285, 725]},
        {"stop": "unreachable"},
    ])
    result = runner.run()
    assert result.status == "failed"
    assert result.failure_kind == "recognition"
    assert "越过当前画面" in result.reason
    assert runner.ctl.device.inputs == []
