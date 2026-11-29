"""Offline regression tests for the production foster-placement state machine.

The public candidate compiler, placement/growth binders, schema, template matcher,
Runner, Controller and duration parser are real. Only the surrounding source/
navigation/harvest fragments, scheduler pin I/O, images, OCR and time are synthetic.
These fixtures do not authenticate upstream pins or claim live placement acceptance.
The test terminal observes the compiled positive-timer boundary, not task completion.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from helpers import FakeClock, blank, fake_text_reader, register_texts
from onmyoji_agentflow.convert import oas_kekkai_utilize as kekkai
from onmyoji_agentflow.device.base import Controller
from onmyoji_agentflow.device.replay import ReplayDevice
from onmyoji_agentflow.vision.ocr import OcrUnavailable
from onmyoji_agentflow.workflow.engine import Runner
from onmyoji_agentflow.workflow.oas_schedule import PARAMS as SCHEDULE_PARAMS
from onmyoji_agentflow.workflow.schema import load_workflow
from onmyoji_agentflow.yamlio import dump_yaml


FRIEND = "KekkaiUtilize"
GROWTH = kekkai.GROWTH_ASSETS
REALM = f"{FRIEND}::I_CHECK_FRIEND_REALM_1"
VACANCY = f"{FRIEND}::I_U_ADD_1"
SELECTED = f"{GROWTH}::I_RS_N_SELECTED"
CONFIRM = f"{GROWTH}::I_U_CONFIRM_SMALL"
ALTERNATE = f"{GROWTH}::I_U_CIRCLE_ALTERNATE"
ALTERNATE_CONFIRM = f"{GROWTH}::I_U_CONFIRM_ALTERNATE"
GENERAL = "GlobalGame::I_UI_CONFIRM"
BACK = "GlobalGame::I_UI_BACK_BLUE"
PANEL = f"{GROWTH}::I_RS_RECORDS_SHIKI"
OWN_ADD = f"{FRIEND}::I_UTILIZE_ADD"
TOAST_ROI = (420, 200, 440, 100)
TIMER_ROI = (1140, 117, 100, 30)
REJECTION = "寄养失败：已寄养其他式神"


@pytest.fixture
def placement(tmp_path, monkeypatch):
    # Small inert resources; all image predicates still use real template matching.
    names = {
        FRIEND: [
            "I_U_ENTER_REALM", "I_CHECK_FRIEND_REALM_1", "I_CHECK_FRIEND_REALM_3",
            "I_U_ADD_1", "I_U_ADD_2", "I_REALM_SHIN", "I_SHI_DEFENSE", "I_SHI_GROWN",
            "I_UTILIZE_ADD", "I_GUILD_INFO", "I_GUILD_REALM",
            "I_UTILIZE_FRIEND_GROUP", "I_UTILIZE_ZONES_GROUP",
        ],
        GROWTH: [
            "I_RS_RECORDS_SHIKI", "I_RS_LEVEL_MAX", "I_RS_NO_ADD",
            "I_U_CONFIRM_SMALL", "I_U_CIRCLE_ALTERNATE", "I_U_CONFIRM_ALTERNATE",
            *[f"I_DETECT_EMPTY_{i}" for i in range(1, 7)],
            *[f"I_RS_{rank}{suffix}" for rank in kekkai.CLASSES for suffix in ("", "_SELECTED")],
        ],
        "GlobalGame": ["I_UI_BACK_RED", "I_UI_BACK_BLUE", "I_UI_CONFIRM", "I_UI_CONFIRM_SAMLL"],
    }
    rng = np.random.default_rng(816)
    images, resources, boxes = {}, {}, {}
    aliases = sorted(f"{namespace}::{name}" for namespace, group in names.items() for name in group)
    for index, alias in enumerate(aliases):
        patch = rng.integers(30, 220, (13, 17, 3), dtype=np.uint8)
        path = tmp_path / f"marker-{index}.png"
        assert cv2.imwrite(str(path), patch)
        x, y = 20 + index % 10 * 115, 15 + index // 10 * 90
        images[alias], boxes[alias] = patch, [x, y, 17, 13]
        resources[alias] = {"type": "image", "path": str(path), "roi": boxes[alias], "threshold": .9999}
    resources[f"{FRIEND}::O_UTILIZE_RES_TIME"] = {
        "type": "ocr", "mode": "Duration", "roi": list(TIMER_ROI),
    }
    clicks = {f"C_SHIKIGAMI_LEFT_{i}": {"type": "click", "rect": [i * 130, 610, i * 130 + 60, 675]}
              for i in range(1, 8)}
    clicks["C_SHIKIGAMI_SWITCH_1"] = {"type": "click", "rect": [30, 600, 90, 640]}
    (tmp_path / f"{GROWTH}.yaml").write_text(dump_yaml({"resources": clicks}), encoding="utf-8")
    (tmp_path / "GlobalGame.yaml").write_text(dump_yaml({"resources": {}}), encoding="utf-8")

    inherited = {"id": "fixture_inherited_obligation", "blocking": True, "requirement": "retained upstream gap"}
    base = {
        "format": 1, "name": "foster-rejection-fixture", "resources": [],
        "inline_resources": resources, "default_result": "unknown", "loop_delay_ms": 250,
        "limits": {"timeout_s": 180, "unknown_timeout_s": 90,
                   "stuck_timeout_s": 120, "no_progress_timeout_s": 180},
        "vars": {"ku_phase": "friends", "ku_seconds": -1,
                 "ku_next_delay_seconds": -1, "ku_checked_at_ms": -1},
        "params": {"ku_utilize_enable": {"default": True},
                   "ku_min_interval_seconds": {"default": 0, "min": 0}},
        "navigation": {"format": 1, "calls": {}, "links": [], "pages": {
            "page_guild": {"when": {"res": f"{FRIEND}::I_GUILD_INFO"}},
        }},
        "states": [
            {"id": "ku_friend_list_ready", "when": {"all": [
                {"expr": "ku_phase == 'friends'"}, {"res": f"{FRIEND}::I_U_ENTER_REALM"},
            ]}, "do": [{"stop": "unused source-fragment fixture"}]},
            {"id": "ku_friend_list_open", "when": {"all": [
                {"expr": "ku_phase == 'friends'"}, {"res": PANEL}, {"res": OWN_ADD},
            ]}, "do": [{"wait": 0}]},
        ],
        "oas_kekkai_foster_contract": {"original_task_complete": False, "source_obligations": [
            inherited, {"id": "ku_friend_scan", "blocking": True, "requirement": "unbound friend scan"},
            {"id": "ku_followups", "blocking": True, "requirement": "unbound followups"},
        ]},
    }
    # Replace only unrelated composition/source I/O, never the placement binder,
    # schema validation, matcher or runtime. This is not source-pin verification.
    monkeypatch.setattr(kekkai, "compile_kekkai_foster_check", lambda *_args, **_kwargs: copy.deepcopy(base))
    monkeypatch.setattr(kekkai, "compile_kekkai_realm_harvest", lambda *_: {
        "resources": [], "vars": {}, "params": {}, "states": [],
    })
    monkeypatch.setattr(kekkai, "compile_kekkai_guild_harvest", lambda *_args, **_kwargs: {
        "resources": [], "vars": {}, "params": {"kg_max_tries": {"default": 3}}, "states": [],
        "navigation": {"calls": {}}, "oas_kekkai_guild_contract": {"source_pins": dict(kekkai.PINS)},
    })
    monkeypatch.setattr(kekkai, "bind_schedule", lambda _source, raw: raw["params"].update(
        copy.deepcopy(SCHEDULE_PARAMS)))
    raw = kekkai.compile_kekkai_occupied_candidate(
        tmp_path, tmp_path, scan_friends=True, inspect_friend_realm=True, place_friend_unit=True)
    raw["states"].extend([
        {"id": "fixture_positive_timer_boundary", "when": {"expr": "ku_phase == 'timed'"}, "do": [{"stop": {
            "reason": "compiled placement timer boundary only", "result": "unknown", "verified": False,
            "evidence": {"scope": "placement_fragment_test"}, "oas_schedule": {
                "task": "KekkaiUtilize", "delay_seconds_var": "ku_next_delay_seconds",
                "observed_ms_var": "ku_checked_at_ms",
            },
        }}]},
        # Lower priority than EVERY production state, so an overbroad rejection
        # guard cannot be hidden by this unrelated pre-placement terminal.
        {"id": "fixture_preplacement", "when": {"expr": "ku_phase == 'friends'"},
         "do": [{"stop": {"reason": "unrelated pre-placement", "result": "unknown", "verified": False}}]},
    ])
    workflow = load_workflow(raw)
    serial = 0

    def frame(*markers, toast="", toast_xy=(640, 250), timer=""):
        nonlocal serial
        serial += 1
        image = blank()
        image[0, 0] = serial
        for alias in markers:
            x, y, width, height = boxes[alias]
            image[y:y + height, x:x + width] = images[alias]
        texts = []
        if toast:
            texts.append((toast, *toast_xy))
        if timer:
            texts.append((timer, 1190, 132))
        return register_texts(image, texts)

    def build(frames, *, phase="foster_place", picks=1, variables=None, params=None,
              advance_on_input=True, max_seconds=None):
        device = ReplayDevice(frames, advance_on_input=advance_on_input)
        controller = Controller(device, sleep=lambda _: None)
        text_calls, single_calls, events = [], [], []

        def text_reader(image, region):
            text_calls.append(tuple(region))
            return fake_text_reader(image, region)

        def single_reader(image, region, _score):
            single_calls.append(tuple(region))
            return "".join(text for text, _, _ in fake_text_reader(image, region))

        runner = Runner(workflow, controller, clock=FakeClock(), wall_clock=lambda: 0.0,
                        text_reader=text_reader, single_ocr_reader=single_reader, params=params,
                        max_seconds=max_seconds, initial_vars={
                            "ku_phase": phase, "ku_place_pick_count": picks, "ku_foster_slot": 1,
                            "ku_place_started_ms": 0, "ku_place_return_ms": 0, **(variables or {}),
                        }, on_event=lambda kind, data: events.append((kind, data)))
        return SimpleNamespace(runner=runner, device=device, controller=controller,
                               text_calls=text_calls, single_calls=single_calls, events=events)

    return SimpleNamespace(frame=frame, build=build, raw=raw, boxes=boxes, clicks=clicks, inherited=inherited)


def assert_rejected(case, phase="foster_place"):
    result = case.runner.run()
    assert result.status == "failed" and result.failure_kind == "workflow_fail", result.summary()
    assert result.failed_state == "ku_place_server_rejected"
    assert result.ticks == 1 and [state for _, state in result.history] == ["ku_place_server_rejected"]
    assert "已寄养其他式神" in result.reason and "剩余时间未核对" in result.reason
    assert result.variables["ku_phase"] == phase
    assert result.variables["ku_place_rejection_text"] == REJECTION
    assert result.variables["ku_seconds"] == result.variables["ku_next_delay_seconds"] == -1
    assert result.variables["ku_checked_at_ms"] == -1
    assert result.actions == 0 and case.device.inputs == case.controller.ops == []
    assert result.business_result == "failed" and not result.business_ok
    assert result.oas_schedule is None and result.oas_target is None and result.oas_wakes == {}
    assert not result.evidence.get("verified")
    assert case.text_calls == [TOAST_ROI] and case.single_calls == []
    assert not any(kind == "receipt" for kind, _ in case.events)
    return result


@pytest.mark.parametrize("overlay", [None, CONFIRM, ALTERNATE, GENERAL])
def test_explicit_rejection_preempts_repick_and_confirmation_with_vacancy(placement, overlay):
    markers = [REALM, VACANCY, SELECTED, *([overlay] if overlay else [])]
    case = placement.build([placement.frame(*markers, toast=REJECTION)])
    result = assert_rejected(case)
    assert result.variables["ku_place_pick_count"] == 1


def test_explicit_rejection_preempts_disappearing_vacancy_return(placement):
    case = placement.build([placement.frame(REALM, SELECTED, toast=REJECTION)])
    result = assert_rejected(case)
    assert result.variables["ku_place_return_ms"] == 0
    assert "ku_place_slot_filled" not in [state for _, state in result.history]


@pytest.mark.parametrize("phase,markers,timer", [
    ("foster_alternate", [REALM, VACANCY, ALTERNATE_CONFIRM], ""),
    ("foster_return", [REALM, BACK], ""),
    ("foster_return", [PANEL], "01:00:00"),
])
def test_rejection_preempts_alternate_return_input_and_even_positive_timer(placement, phase, markers, timer):
    case = placement.build([placement.frame(*markers, toast=REJECTION, timer=timer)], phase=phase)
    assert_rejected(case, phase)


def test_same_text_in_unrelated_preplacement_phase_is_not_this_rejection(placement):
    # A nonzero counter alone is insufficient: the placement phase must also match.
    case = placement.build([placement.frame(toast=REJECTION)], phase="friends", picks=1)
    result = case.runner.run()
    assert result.status == "success" and result.business_result == "unknown", result.summary()
    assert [state for _, state in result.history] == ["fixture_preplacement"]
    assert result.variables["ku_place_rejection_text"] == "" and case.text_calls == []
    assert result.actions == 0 and case.device.inputs == [] and not result.business_ok
    assert result.oas_schedule is None


def test_rejection_requires_an_attempted_placement_not_just_placement_phase(placement):
    case = placement.build([placement.frame(REALM, VACANCY, SELECTED, CONFIRM, toast=REJECTION)],
                           picks=0, max_seconds=3)
    result = case.runner.run()
    assert result.status == "limit" and result.business_result == "unknown", result.summary()
    assert result.actions == 0 and case.device.inputs == []
    assert result.variables["ku_place_rejection_text"] == "" and case.text_calls == []
    assert result.oas_schedule is None and not result.business_ok


def normal_frames(placement, *, toast="", toast_xy=(640, 250), timer="01:00:00", own_add=False):
    return [
        placement.frame(REALM, VACANCY, SELECTED),
        placement.frame(REALM, VACANCY, CONFIRM, toast=toast, toast_xy=toast_xy),
        placement.frame(REALM, BACK),
        placement.frame(PANEL, *([OWN_ADD] if own_add else []), timer=timer),
    ]


@pytest.mark.parametrize("vacant", [True, False])
def test_returned_confirmation_then_rejection_never_retries_or_schedules(placement, vacant):
    frames = normal_frames(placement)[:2]
    frames.append(placement.frame(REALM, SELECTED, *([VACANCY] if vacant else []), toast=REJECTION))
    case = placement.build(frames, picks=0)
    result = case.runner.run()
    assert result.status == "failed" and result.failed_state == "ku_place_server_rejected", result.summary()
    assert [state for _, state in result.history] == [
        "ku_place_pick_7", "ku_place_confirm", "ku_place_server_rejected",
    ]
    assert result.actions == len(case.device.inputs) == len(case.controller.ops) == 2
    assert result.variables["ku_place_pick_count"] == 1
    assert result.variables["ku_place_rejection_text"] == REJECTION
    assert result.variables["ku_seconds"] == result.variables["ku_next_delay_seconds"] == -1
    assert result.variables["ku_checked_at_ms"] == -1 and case.single_calls == []
    assert result.business_result == "failed" and not result.business_ok
    assert result.oas_schedule is None and result.oas_target is None


@pytest.mark.parametrize("minimum,delay,timer_state", [
    (0, 3600, "ku_place_timer_verified"),
    (7200, 7200, "ku_place_timer_minimum"),
])
def test_normal_pick_confirm_return_requires_fresh_positive_own_timer(placement, minimum, delay, timer_state):
    case = placement.build(normal_frames(placement), picks=0, params={"ku_min_interval_seconds": minimum})
    result = case.runner.run()
    assert result.status == "success", result.summary()
    assert [state for _, state in result.history] == [
        "ku_place_pick_7", "ku_place_confirm", "ku_place_slot_filled", "ku_place_exit_friend_blue",
        timer_state, "fixture_positive_timer_boundary",
    ]
    assert result.actions == len(case.device.inputs) == len(case.controller.ops) == 3
    assert all(item[0] == "tap" for item in case.device.inputs)
    assert case.controller.ops[0]["rect"] == placement.clicks["C_SHIKIGAMI_LEFT_7"]["rect"]
    x, y, width, height = placement.boxes[CONFIRM]
    assert case.controller.ops[1]["rect"] == [x, y, x + width, y + height]
    assert result.variables["ku_place_pick_count"] == 1
    assert result.variables["ku_seconds"] == 3600 and result.variables["ku_next_delay_seconds"] == delay
    assert result.variables["ku_checked_at_ms"] >= 0 and result.variables["ku_place_rejection_text"] == ""
    assert case.single_calls == [TIMER_ROI]
    assert result.oas_schedule == "KekkaiUtilize" and result.oas_target[0] == delay
    # Executing this fragment is not a verified completion of the original task.
    assert result.business_result == "unknown" and not result.business_ok


@pytest.mark.parametrize("timer,own_add,seconds", [
    ("", False, -1), ("00:00:00", False, 0), ("unreadable", False, -1), ("01:00:00", True, 3600),
])
def test_missing_zero_invalid_or_add_visible_own_timer_cannot_succeed(placement, timer, own_add, seconds):
    case = placement.build(normal_frames(placement, timer=timer, own_add=own_add), picks=0,
                           variables={"ku_seconds": 3600})  # stale value must not authorize success
    result = case.runner.run()
    assert result.status == "failed" and result.failed_state == "ku_place_return_timeout", result.summary()
    assert "有效倒计时" in result.reason and result.business_result == "failed"
    assert result.actions == len(case.device.inputs) == 3  # no repeated pick/confirm
    assert result.variables["ku_phase"] == "foster_return" and result.variables["ku_seconds"] == seconds
    assert result.variables["ku_next_delay_seconds"] == result.variables["ku_checked_at_ms"] == -1
    assert result.oas_schedule is None and result.oas_target is None and not result.business_ok
    assert "fixture_positive_timer_boundary" not in [state for _, state in result.history]
    assert bool(case.single_calls) is not own_add


@pytest.mark.parametrize("toast,xy", [
    (REJECTION, (640, 350)),  # exact phrase, but outside the toast ROI
    ("寄养失败", (640, 250)),
    ("确认寄养所选式神？", (640, 250)),
])
def test_guard_is_specific_to_rejection_phrase_in_toast_roi(placement, toast, xy):
    case = placement.build(normal_frames(placement, toast=toast, toast_xy=xy), picks=0)
    result = case.runner.run()
    assert result.status == "success" and result.actions == len(case.device.inputs) == 3, result.summary()
    assert result.variables["ku_place_rejection_text"] == ""
    assert "ku_place_server_rejected" not in [state for _, state in result.history]


@pytest.mark.parametrize("phase,markers,state", [
    ("foster_place", [REALM, VACANCY, SELECTED], "ku_place_pick_6"),
    ("foster_place", [REALM, VACANCY, CONFIRM], "ku_place_confirm"),
    ("foster_place", [REALM, VACANCY, ALTERNATE], "ku_place_alternate"),
    ("foster_alternate", [REALM, VACANCY, ALTERNATE_CONFIRM], "ku_place_alternate_confirm"),
    ("foster_return", [REALM, BACK], "ku_place_exit_friend_blue"),
])
def test_rejection_first_seen_on_fresh_input_recheck_still_emits_zero_input(placement, phase, markers, state):
    case = placement.build([placement.frame(*markers), placement.frame(*markers, toast=REJECTION)],
                           phase=phase, advance_on_input=False)
    result = case.runner.run()
    assert result.status == "failed" and result.failure_kind == "recognition", result.summary()
    assert result.failed_state == state and result.variables["ku_place_rejection_text"] == REJECTION
    assert result.actions == 0 and case.device.inputs == case.controller.ops == []
    assert result.business_result == "failed" and result.oas_schedule is None
    assert result.variables["ku_next_delay_seconds"] == result.variables["ku_checked_at_ms"] == -1


def test_unidentified_generic_confirmation_remains_blocked(placement):
    case = placement.build([placement.frame(REALM, VACANCY, SELECTED, GENERAL)])
    result = case.runner.run()
    assert result.status == "failed" and result.failed_state == "ku_place_unverified_confirmation", result.summary()
    assert "通用确认框" in result.reason and result.variables["ku_place_rejection_text"] == ""
    assert result.actions == 0 and case.device.inputs == [] and result.oas_schedule is None


def test_unavailable_toast_ocr_cannot_fall_through_to_an_input(placement):
    case = placement.build([placement.frame(REALM, VACANCY, SELECTED)])

    def unavailable(_image, _region):
        raise OcrUnavailable("fixture toast OCR unavailable")

    case.runner.text_reader = unavailable
    result = case.runner.run()
    assert result.status == "failed" and result.failure_kind == "recognition", result.summary()
    assert result.actions == 0 and case.device.inputs == [] and result.oas_schedule is None


def test_local_safety_adaptation_preserves_inherited_pins_and_blocking_obligations(placement):
    contract = placement.raw["oas_kekkai_candidate_contract"]
    assert contract["original_task_complete"] is False
    assert contract["source_pins"] == {**kekkai.PINS, **kekkai.SCHEDULE_PINS}
    assert placement.inherited in contract["source_obligations"]
    scan = next(goal for goal in contract["source_obligations"] if goal["id"] == "ku_friend_scan")
    assert scan["blocking"] is True
    assert "fresh positive timer" in scan["requirement"] and "generic growth-candidate confirmation" in scan["requirement"]
    assert any("Local safety guard" in note and "not original source behavior" in note
               for note in contract["native_adaptations"])
