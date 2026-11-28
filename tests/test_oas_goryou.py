"""Exercise the source-pinned 御灵 task loop without emulator inputs."""
import ast
import hashlib
from datetime import time
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from helpers import FakeClock, blank
from onmyoji_agentflow.convert.oas import convert_task
from onmyoji_agentflow.convert.oas_goryou import compile_goryou_candidate
from onmyoji_agentflow.device.base import Controller
from onmyoji_agentflow.device.replay import ReplayDevice
from onmyoji_agentflow.errors import WorkflowError
from onmyoji_agentflow.workflow import engine
from onmyoji_agentflow.workflow.schema import load_workflow
from test_navigation_family import converted, inert_source
from test_handler_runner import MillisecondClock


@pytest.fixture(scope="module")
def workflow(inert_source, converted):
    stage, folder = converted
    for task in ("GoryouRealm", "Restart", "Component_GeneralInvite", "Component_GeneralBuff", "Component_SwitchSoul"):
        convert_task(inert_source / "tasks" / task.replace("Component_", "Component/", 1), folder, task)
    packet = compile_goryou_candidate(inert_source, folder)
    assert not packet["complete"]
    return load_workflow(packet["workflow"], [stage / "resources"])


@pytest.fixture
def scene(workflow, monkeypatch):
    """Synthetic visibility only; the real Runner still owns all transitions."""
    aliases = {Path(resource["path"]).name: key for key, resource in workflow.resources.items()
               if "::" in key and resource["type"] == "image"}
    contains = {}

    def frame(*visible):
        key = len(contains) + 20
        contains[key] = visible
        # A changed symbolic marker alone leaves uniform frames with the same
        # perceptual hash. Give each scene reproducible, coarse visual texture;
        # keep the marker pixel solely for the synthetic visibility lookup.
        tiles = np.random.default_rng(key).integers(0, 2, size=(12, 20), dtype=np.uint8)
        texture = np.repeat(np.repeat(tiles * 200 + 20, 60, axis=0), 64, axis=1)
        image = blank(key)
        image[:] = texture[:, :, None]
        image[0, 0] = key
        return image

    def match(image, path, *_args, **_kwargs):
        key = aliases[Path(path).name]
        present = key in contains[int(image[0, 0, 0])]
        return present, float(present), tuple(workflow.resources[key]["front"])

    monkeypatch.setattr(engine, "match_template", match)
    return frame


@pytest.fixture
def frames(scene, request):
    challenge = ["GoryouRealm::I_GR_FIRE", "GoryouRealm::I_GR_UNLOCK", "GlobalGame::I_UI_BACK_YELLOW"]
    if getattr(request, "param", False):
        challenge.append("GameUi::I_CHECK_EXPLORATION")
    return scene(*challenge), scene("GameUi::I_CHECK_EXPLORATION")


@pytest.mark.parametrize("tickets", [0, None, 3])
def test_goryou_gates_ticket_use_and_only_finishes_after_return(workflow, frames, tickets):
    def read_single(_image, region, _threshold):
        if region == (1058, 630, 92, 49):
            return "×1"
        return str(tickets) if tickets is not None else ""

    device = ReplayDevice(list(frames), advance_on_input=True)
    result = engine.Runner(workflow, Controller(device, sleep=lambda _: None), clock=FakeClock(.05),
                           initial_vars={"gr_phase": "cycle"}, single_ocr_reader=read_single,
                           max_actions=1 if tickets == 3 else None, max_seconds=5).run()
    if tickets is None:
        assert device.inputs == []
    elif tickets == 0:
        assert result.status == "success", result.summary()
        assert result.variables["gr_exit_reason"] == "no_tickets"
        assert [s for _, s in result.history][-1] == "gr_returned_to_exploration"
        _, x, y = device.inputs[0]
        assert len(device.inputs) == 1 and 26 <= x <= 73 and 17 <= y <= 63
    else:
        assert result.status == "limit", result.summary()
        _, x, y = device.inputs[0]
        assert len(device.inputs) == 1 and 1051 <= x <= 1151 and 577 <= y <= 677
    assert not result.summary()["business_ok"]


def test_goryou_does_not_send_a_second_challenge_if_the_page_stays_open(workflow, frames):
    def read_single(_image, region, _threshold):
        return "×1" if region == (1058, 630, 92, 49) else "3"

    clock = MillisecondClock()
    device = ReplayDevice([frames[0]])
    result = engine.Runner(workflow, Controller(device, sleep=clock.sleep), clock=clock,
                           initial_vars={"gr_phase": "cycle"}, single_ocr_reader=read_single,
                           max_seconds=15).run()
    assert result.failed_state == "gr_challenge_unconfirmed", result.summary()
    assert len(device.inputs) == 1
    assert result.variables["gr_attempts"] == result.variables["gr_ticket_receipts"] == 0
    assert result.variables["gr_wins"] == 0 and not result.business_ok
    assert "gr_ticket_spend_verified" not in [state for _, state in result.history]


@pytest.mark.parametrize("frames", [True], indirect=True)
def test_goryou_requires_leaving_the_boss_page_before_recording_victory(workflow, frames):
    clock = MillisecondClock()
    device = ReplayDevice(frames, advance_on_input=True)
    result = engine.Runner(
        workflow, Controller(device, sleep=clock.sleep), clock=clock,
        initial_vars={"gr_phase": "exit", "gr_wins": 1, "gr_attempts": 1, "gr_ticket_receipts": 1},
        max_seconds=15,
    ).run()
    assert result.business_ok and result.oas_schedule == "GoryouRealm", result.summary()
    assert [state for _, state in result.history] == ["gr_back_to_exploration", "gr_completed_with_victory"]
    assert len(device.inputs) == 1


def test_goryou_navigation_battle_uses_private_defaults(workflow):
    raw = workflow.raw
    callback = raw["navigation"]["calls"]["gr_nav_battle"]
    assert raw["navigation_family_contract"]["battle_config_binding"] == "default"
    assert callback["initial_vars"]["gr_nav_battle_config_lock_team_enable"] == workflow.param_defaults()["lock_team_enable"]
    callback_state = next(state for state in workflow.states if state["id"] == "gr_nav_battle_prepare_first_setup")
    assert "gr_nav_battle_config_lock_team_enable" in str(callback_state["when"])
    assert "gr_nav_battle_config_lock_team_enable" not in workflow.param_defaults()


@pytest.mark.parametrize("costume", [0, 1])
def test_goryou_numbered_soul_preset_applies_after_stable_ocr_and_group_check(
        workflow, inert_source, converted, monkeypatch, costume):
    stage, folder = converted
    raw = workflow.raw
    if costume:
        convert_task(inert_source / "tasks/Component/CostumeShikigami", folder, "Component_CostumeShikigami")
        raw = compile_goryou_candidate(inert_source, folder, shikigami_costume=costume)["workflow"]
    raw = {**raw, "stop_when": "gr_phase == 'navigation'"}
    wf = load_workflow(raw, [stage / "resources"])
    aliases = {Path(resource["path"]): key for key, resource in wf.resources.items()
               if "::" in key and resource["type"] == "image"}
    soul = "Component_SwitchSoul::"
    skin = "Component_CostumeShikigami::"
    suffix = f"_{costume}" if costume else ""
    panel = (skin if costume else soul) + "I_SOU_TEAM_PRESENT" + suffix
    group = (skin if costume else soul) + "I_SOU_CHECK_GROUP_3" + suffix
    team = (skin if costume else soul) + "I_SOU_SWITCH_2" + suffix
    if costume:
        page = raw["navigation"]["pages"]["page_shikigami_records"]["when"]
        assert page == {"res": f"{skin}I_CHECK_RECORDS{suffix}"}
    confirm = "GlobalGame::I_UI_CONFIRM"
    visible = [{panel}, {panel}, {panel}, {panel, group, team}, {panel, group, team, confirm}, {panel, group}]

    def match(image, path, *_args, **_kwargs):
        present = aliases[Path(path)] in visible[int(image[0, 0, 0]) - 20]
        return present, float(present), (200, 100, 40, 32)

    monkeypatch.setattr(engine, "match_template", match)
    clock = MillisecondClock()
    device = ReplayDevice([blank(value) for value in range(20, 26)], advance_on_input=True)
    result = engine.Runner(wf, Controller(device, sleep=clock.sleep), clock=clock,
        initial_vars={"gr_phase": "soul_scroll"}, text_reader=lambda *_: [("分组一", 1150, 130), ("分组三", 1150, 280)],
        params={"goryou_switch_soul_enabled": True, "goryou_soul_group": 3, "goryou_soul_team": 2}, max_seconds=25).run()
    assert result.status == "success", result.summary()
    assert [op[0] for op in device.inputs] == ["swipe", "tap", "tap", "tap", "tap"]
    assert result.variables["gr_soul_group_taps"] == 2 and result.variables["gr_soul_confirm_taps"] == 1
    assert result.variables["gr_soul_groups"] == '["分组一", "分组三"]'


def test_missing_goryou_soul_group_refuses_input(workflow):
    clock = MillisecondClock()
    device = ReplayDevice([blank()])
    result = engine.Runner(workflow, Controller(device, sleep=clock.sleep), clock=clock,
                           params={"goryou_switch_soul_enabled": True}).run()
    assert result.status == "failed" and result.failed_state == "gr_soul_unconfigured" and not device.inputs


@pytest.mark.parametrize("seconds", [7200, 86399])
def test_goryou_accepts_original_time_range_in_native_run(workflow, frames, seconds):
    # Source Time is datetime.time, not an unrestricted duration or a one-hour cap.
    source_time = time(seconds // 3600, seconds // 60 % 60, seconds % 60)
    assert source_time.hour * 3600 + source_time.minute * 60 + source_time.second == seconds
    assert workflow.param_defaults()["goryou_limit_seconds"] == 1800
    clock = MillisecondClock()
    device = ReplayDevice(list(frames), advance_on_input=True)
    result = engine.Runner(
        workflow, Controller(device, sleep=clock.sleep), clock=clock,
        params={"goryou_limit_seconds": seconds, "goryou_limit_count": 0},
        initial_vars={"gr_phase": "cycle"}, max_seconds=10,
        single_ocr_reader=lambda *_: pytest.fail("Count exit must precede ticket OCR"),
    ).run()
    assert result.status == "success", result.summary()
    assert result.variables["gr_exit_reason"] == "count_limit"
    assert result.variables["gr_attempts"] == result.variables["gr_wins"] == 0
    assert len(device.inputs) == 1  # Return only; no challenge or claimed victory.
    assert not result.business_ok


@pytest.mark.parametrize("seconds", [86400, -1, 1.5, True])
def test_goryou_rejects_values_outside_source_whole_second_domain(workflow, seconds):
    device = ReplayDevice([blank()])
    with pytest.raises(WorkflowError, match="goryou_limit_seconds"):
        engine.Runner(workflow, Controller(device, sleep=lambda _: None),
                      params={"goryou_limit_seconds": seconds})
    assert not device.inputs


@pytest.mark.parametrize("initial_ms", [999, 1000, 1001])
@pytest.mark.parametrize("frames", [True], indirect=True)
def test_goryou_soft_time_boundary_precedes_ocr_and_requires_strict_return(
        workflow, frames, initial_ms):
    clock = MillisecondClock()
    device = ReplayDevice(list(frames), advance_on_input=True)
    reads, exits = [], []

    def read_single(*_):
        # An unreadable ticket must leave the cycle pending, not become zero.
        reads.append(clock.ms)
        return ""

    def event(kind, payload):
        if kind == "start":
            # Move only the synthetic clock, after native initialization. No
            # elapsed/counter/receipt/outcome variable is supplied or replaced.
            clock.ms = initial_ms
        elif kind == "state" and payload["state"] == "gr_time_limit":
            exits.append(payload["vars"]["elapsed_ms"])

    result = engine.Runner(
        workflow, Controller(device, sleep=clock.sleep), clock=clock,
        params={"goryou_limit_seconds": 1}, initial_vars={"gr_phase": "cycle"},
        single_ocr_reader=read_single, on_event=event, max_seconds=10,
    ).run()
    assert result.status == "success", result.summary()
    assert [state for _, state in result.history] == [
        "gr_time_limit", "gr_back_to_exploration", "gr_returned_to_exploration"]
    assert len(exits) == 1 and exits[0] >= 1000
    if initial_ms < 1000:
        assert reads and reads[0] == initial_ms and all(ms < 1000 for ms in reads)
    else:
        assert not reads  # >=, not >; the time gate wins even before ticket OCR.
    assert result.variables["gr_exit_reason"] == "time_limit"
    assert result.variables["gr_attempts"] == result.variables["gr_wins"] == 0
    assert result.variables["gr_ticket_receipts"] == 0
    assert len(device.inputs) == 1 and device.index == 1
    assert not result.business_ok


@pytest.mark.parametrize("count,seconds,reason", [
    (0, 0, "count_limit"), (0, 1, "count_limit"), (30, 0, "time_limit"),
])
@pytest.mark.parametrize("frames", [True], indirect=True)
def test_goryou_zero_count_time_precedence_is_source_order(workflow, frames, count, seconds, reason):
    clock = MillisecondClock()
    device = ReplayDevice(list(frames), advance_on_input=True)
    result = engine.Runner(
        workflow, Controller(device, sleep=clock.sleep), clock=clock,
        params={"goryou_limit_count": count, "goryou_limit_seconds": seconds},
        initial_vars={"gr_phase": "cycle"}, max_seconds=10,
        single_ocr_reader=lambda *_: pytest.fail("Count/time gates must precede ticket OCR"),
    ).run()
    assert result.status == "success", result.summary()
    assert result.variables["gr_exit_reason"] == reason
    assert [state for _, state in result.history] == [
        "gr_" + reason, "gr_back_to_exploration", "gr_returned_to_exploration"]
    assert len(device.inputs) == 1
    assert result.variables["gr_attempts"] == result.variables["gr_wins"] == 0
    assert not result.business_ok


@pytest.mark.parametrize("battle_elapsed_s", [0, 2000], ids=["two_cycles", "progress_beyond_one_hour"])
def test_goryou_two_loss_cycles_keep_one_random_boss_and_count_attempts(
        workflow, scene, monkeypatch, battle_elapsed_s):
    # Two explicitly synthetic *losses*: all accounting and receipts must be
    # produced by the native fragment. No winning state or counter is seeded.
    challenge = ("GoryouRealm::I_GR_FIRE", "GoryouRealm::I_GR_UNLOCK", "GlobalGame::I_UI_BACK_YELLOW")
    device = ReplayDevice([
        scene("GameUi::I_CHECK_GORYOU"),
        scene(*challenge), scene("Component_GeneralBattle::I_BATTLE_INFO"),
        scene("Component_GeneralBattle::I_FALSE"),
        scene(*challenge), scene("Component_GeneralBattle::I_BATTLE_INFO"),
        scene("Component_GeneralBattle::I_FALSE"),
        scene(*challenge), scene("GameUi::I_CHECK_EXPLORATION"),
    ], advance_on_input=True)
    # Replace only this module's RNG reference: humanized input randomness in
    # other modules is untouched, and the real sample_int action still runs.
    rng = Mock(wraps=engine.random)
    rng.randint.return_value = 1
    monkeypatch.setattr(engine, "random", rng)
    clock = MillisecondClock()
    selected, losses = [], []

    def read_single(_image, region, _threshold):
        if region == (1058, 630, 92, 49):
            return "×1"
        return str({1: 3, 4: 2, 7: 1}[device.index])

    def event(kind, payload):
        if kind != "state":
            return
        state = payload["state"]
        if state == "gr_battle_prepare_real_battle":
            # A scripted synthetic battle later displays a loss. Advance only
            # scene visibility; do not alter native phase/matcher/accounting.
            assert device.index in (2, 5)
            device.index += 1
        elif state == "gr_battle_observe_loss":
            losses.append(device.index)
            clock.ms += battle_elapsed_s * 1000
        elif state == "gr_lock_correct" or state == "gr_ticket_spend_verified":
            selected.append(payload["vars"]["gr_boss"])

    result = engine.Runner(
        workflow, Controller(device, sleep=clock.sleep), clock=clock,
        params={"goryou_limit_count": 2, "goryou_limit_seconds": 7200},
        initial_vars={"gr_phase": "navigation", "gr_nav_arrived": 1},
        single_ocr_reader=read_single, on_event=event, max_seconds=7100,
    ).run()
    # The long case is deliberately not xfailed: a lifetime 3600-s no-progress
    # cap despite completed cycles is still a real regression, even if parameter
    # validation and the absolute timeout now admit a two-hour task.
    assert result.status == "success", result.summary()
    history = [state for _, state in result.history]
    rng.randint.assert_called_once_with(1, 4)
    assert history.count("gr_nav_returned") == history.count("gr_select_1") == 1
    assert history.count("gr_challenge") == history.count("gr_battle_observe_loss") == 2
    assert history.count("gr_battle_returned_false") == history.count("gr_ticket_spend_verified") == 2
    assert history[-3:] == ["gr_count_limit", "gr_back_to_exploration", "gr_returned_to_exploration"]
    assert losses == [3, 6] and selected == [1, 1, 1]
    assert result.variables["gr_attempts"] == result.variables["gr_ticket_receipts"] == 2
    assert result.variables["gr_wins"] == 0 and not result.business_ok
    assert result.variables["gr_exit_reason"] == "count_limit"
    assert len(device.inputs) == 6 and device.index == 8
