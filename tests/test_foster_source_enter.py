"""Offline integration checks for only the ranked-foster successful ENTER leaf.

Run after applying the overlay to a disposable copy of W. The real Runner,
Controller, FosterSelector, ownership/selection/card guards and ADB primitive
are used; screenshots/OCR, subprocess transport and sleeping are synthetic.
No upstream module is imported or executed. No device is constructed/connected.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from onmyoji_agentflow import foster
from onmyoji_agentflow.convert import oas_kekkai_utilize as kekkai
from onmyoji_agentflow.convert.navigation_family import EXPECTED_LOGIN_RED_CLOSE_SOURCE_SHA256
from onmyoji_agentflow.device import adb as adb_module
from onmyoji_agentflow.device import base as base_module
from onmyoji_agentflow.device.adb import AdbDevice
from onmyoji_agentflow.device.base import Controller, Device
from onmyoji_agentflow.device.humanize import HumanizeConfig
from onmyoji_agentflow.errors import BudgetExceeded, ConfirmationDenied, DeviceError, WorkflowError
from onmyoji_agentflow.workflow.engine import Runner
from onmyoji_agentflow.workflow.schema import load_workflow
# Reuse the existing finite sampler fixtures; do not duplicate its full suite.
from test_oas_source_click import lower_samples, no_common_sampling  # noqa: F401


IMAGE = {"backend": "adb", "target": "rule_image"}
CARD_ROI = (760, 175, 245, 340)
FULL_ROI = (200, 145, 430, 460)
NAME_ROI = (318, 145, 212, 460)
FRESH_RECT = [960, 580, 977, 591]


class Clock:
    def __init__(self):
        self.now = 0.0
        self.waits = []
        self.on_sleep = None

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.waits.append(seconds)
        if self.on_sleep:
            self.on_sleep(seconds)
        self.now += seconds


def _raw(resources=None, *, source=True):
    enter = {"button": "ENTER", "entered_var": "entered"}
    if source:
        enter["oas_source"] = dict(IMAGE)
    return {"format": 1, "name": "foster-source-enter", "resources": [],
        "inline_resources": resources or {name: {"type": "image", "path": "TARGET"}
                                          for name in ("ENTER", "LOCAL", "CROSS", "PANEL")},
        "vars": {"ku_phase": "friends", "entered": False}, "loop_delay_ms": 0,
        "states": [{"id": "ranked_foster", "when": {"all": [
            {"expr": "ku_phase == 'friends'"}, {"res": "PANEL"}, {"res": "ENTER"}]},
            "do": [{"select_foster": {"max_pages": 30, "selected_tabs": ["LOCAL", "CROSS"],
                                      "enter_realm": enter}}, {"stop": "fixture finished"}]}]}


@pytest.fixture
def panel(tmp_path, monkeypatch):
    rng = np.random.default_rng(816)
    sizes = {"ENTER": (11, 17), "LOCAL": (7, 13), "CROSS": (9, 15), "PANEL": (5, 19)}
    patches, resources = {}, {}
    for name, (height, width) in sizes.items():
        patch = rng.integers(30, 220, (height, width, 3), dtype=np.uint8)
        path = tmp_path / (name + ".png")
        assert cv2.imwrite(str(path), patch)
        patches[name] = patch
        resources[name] = {"type": "image", "path": str(path), "threshold": .999}
    # OCR-only star evidence is intentional here; read_card itself remains real.
    # Image/OCR conflict handling already has its own foster regression tests.
    monkeypatch.setattr(foster, "_read_star_template", lambda *_: None)

    def build(*, source=True, change=None, region=0, style="oas", scale=1,
              capable=True, observe=False, command_error=None):
        def paste(frame, name, x, y):
            patch = patches[name]
            height, width = patch.shape[:2]
            frame[y:y + height, x:x + width] = patch

        frames = []
        for number in (1, 2):
            frame = np.full((720, 1280, 3), 240, dtype=np.uint8)
            frame[0, 0] = number
            paste(frame, "PANEL", 30, 30)
            if not (number == 2 and change == "button"):
                paste(frame, "ENTER", *(FRESH_RECT[:2] if number == 2 else (800, 550)))
            active = "CROSS" if region else "LOCAL"
            inactive = "LOCAL" if region else "CROSS"
            if not (number == 2 and change in ("tab", "no_tabs")):
                paste(frame, active, 370 if region else 250, 100)
            if number == 2 and change in ("tab", "both_tabs"):
                paste(frame, inactive, 250 if region else 370, 100)
            top = 381 if number == 2 and change == "selected" else 169
            frame[top:top + 4, 320:600] = (255, 10, 140)
            frame[top + 101:top + 105, 320:600] = (255, 10, 140)
            if number == 2 and change == "unread_cross":
                frame[430:440, 340:380] = 40
            frames.append(cv2.resize(frame, (1280 * scale, 720 * scale), interpolation=cv2.INTER_NEAREST)
                          if scale != 1 else frame)

        reader_calls, screens, commands, legacy, backend_waits = [], [], [], [], []

        def screenshot():
            index = len(screens)
            assert index < 2, "unexpected rescan/retry after the ENTER attempt"
            screens.append(index + 1)
            return frames[index].copy()

        def reader(frame, roi):
            number, roi = int(frame[0, 0, 0]), tuple(roi)
            reader_calls.append((number, roi))
            fresh = number == 2
            if roi == CARD_ROI:
                kind = "斗鱼" if fresh and change == "type" else "太鼓"
                stars = 5 if fresh and change == "stars" else 6
                if fresh and change == "unknown_card":
                    return [("未识别", 850, 300)]
                timer = "00:00:00" if fresh and change == "expired" else "01:00:00"
                return [(f"{kind}{stars}星 {timer}", 850, 300)]
            assert roi in (FULL_ROI, NAME_ROI), roi
            name = "OTHER" if fresh and change == "friend" else "TARGET"
            if fresh and change == "ownership" and roi == NAME_ROI:
                name = "OTHER"
            rows = [(name, 410, 221)]
            if fresh and change in ("duplicate", "selected"):
                rows.append(("TARGET" if change == "duplicate" else "OTHER", 410, 433))
            return rows

        class LegacyOnly(Device):
            def screenshot(self):
                raise AssertionError("fixture screenshot was not bound")

            def tap(self, *args, **kwargs):
                raise AssertionError("unexpected legacy tap")

            def swipe(self, *args, **kwargs):
                raise AssertionError("unexpected legacy swipe")

        # Bypass __init__: these are inert objects; _run never calls subprocess.
        device = object.__new__(AdbDevice if capable else LegacyOnly)
        device.screenshot = screenshot
        device.tap = lambda x, y, press: legacy.append((x, y, press))

        def run(command, *args, **kwargs):
            commands.append(list(command))
            if command_error is not None:
                raise command_error
            return ""

        device._run = run
        clock = Clock()
        controller = Controller(device, HumanizeConfig(style=style, base_sleep_ms=39, random_sleep_ms=71),
                                observe=observe, sleep=clock.sleep)
        monkeypatch.setattr(adb_module.time, "time", lambda: 0.0)
        monkeypatch.setattr(adb_module.time, "sleep", backend_waits.append)
        runner = Runner(load_workflow(_raw(resources, source=source)), controller, text_reader=reader,
                        clock=clock, wall_clock=lambda: 0.0)
        # Only the successful leaf is under test, not the preceding full scan.
        # Real step(phase=verify) still validates first-frame owner/card evidence.
        selector = foster.FosterSelector(require_highlight=True)
        selector.region = region
        selector.phase = "verify"
        selector.best = foster.FosterCandidate("TARGET", 6, "太鼓", 3600, str(region))
        runner._foster_selector = selector
        return SimpleNamespace(runner=runner, ctl=controller, device=device, clock=clock,
            reader_calls=reader_calls, screens=screens, commands=commands, legacy=legacy,
            backend_waits=backend_waits, frames=frames, selector=selector)

    return build


@pytest.mark.parametrize("region", [0, 1])
def test_runner_uses_final_fresh_enter_box_once(panel, no_common_sampling, lower_samples, region):
    case = panel(region=region)
    authorized = []

    def before(state, action, variables):
        authorized.append((copy.deepcopy(state), copy.deepcopy(action), variables["entered"]))

    case.runner.before_input = before
    case.clock.on_sleep = lambda _: authorized.append(("sleep", case.runner.vars["entered"]))
    result = case.runner.run()
    assert result.status == "success", result.summary()
    assert result.variables["entered"] is True and not hasattr(case.runner, "_foster_selector")
    assert result.actions == 1 and result.ticks == 1 and case.screens == [1, 2]
    assert case.commands == [["shell", "input", "tap", 960, 580]]
    assert case.legacy == []
    assert lower_samples == [(0, 17, 3), (0, 11, 3)]
    assert case.ctl.ops == [{"op": "click", "oas_source": IMAGE, "rect": FRESH_RECT,
        "point": [960, 580], "command_kind": "input tap", "duration_encoded": False,
        "business_delay_ms": 500, "observe": False}]
    state, tap, entered = authorized[0]
    assert state["when"]["all"][-1] == {"res": "ENTER"}
    assert tap == {"click_found": True, "use_match_size": True, "recheck": True, "delay": 500,
                   "oas_source": IMAGE}
    assert entered is False
    assert all(item == ("sleep", False) for item in authorized[1:])
    assert sum(case.clock.waits) == pytest.approx(.5)
    assert case.backend_waits == [.05]  # one fast ADB call, independently from business wait
    for number in (1, 2):
        assert all((number, roi) in case.reader_calls for roi in (FULL_ROI, NAME_ROI, CARD_ROI))


@pytest.mark.parametrize("change", [
    "button", "tab", "both_tabs", "no_tabs", "friend", "duplicate", "ownership", "selected",
    "type", "stars", "unknown_card", "expired",
])
def test_fresh_guard_changes_produce_zero_input(panel, no_common_sampling, lower_samples, change):
    case = panel(change=change)
    result = case.runner.run()
    assert result.status == "failed" and result.failure_kind == "recognition", result.summary()
    assert result.variables["entered"] is False and result.actions == 0
    assert case.screens == [1, 2] and case.selector.phase == "previewed"
    assert case.commands == case.legacy == case.ctl.ops == lower_samples == []
    assert case.clock.waits == case.backend_waits == []


def test_unread_cross_region_row_blocks_fresh_entry(panel, no_common_sampling, lower_samples):
    case = panel(region=1, change="unread_cross")
    assert foster.missing_cross_friend_rows(case.frames[0], [("TARGET", 410, 221)]) == 0
    assert foster.missing_cross_friend_rows(case.frames[1], [("TARGET", 410, 221)]) == 1
    result = case.runner.run()
    assert result.failure_kind == "recognition" and result.variables["entered"] is False
    assert case.commands == case.legacy == case.ctl.ops == lower_samples == []
    assert case.screens == [1, 2]


@pytest.mark.parametrize("options,reason", [
    ({"capable": False}, "explicit OAS ADB click capability"),
    ({"style": "assttyys"}, "requires oas style"),
    ({"scale": 2}, "observed native 1280x720"),
])
def test_backend_style_and_raw_size_fail_at_real_source_dispatch(
        panel, no_common_sampling, lower_samples, options, reason):
    case = panel(**options)
    result = case.runner.run()
    assert result.status == "failed" and reason in result.reason, result.summary()
    assert result.actions == 1 and case.screens == [1, 2]  # actually reached input, not observe/unknown UI
    assert (2, CARD_ROI) in case.reader_calls
    assert result.variables["entered"] is False
    assert case.commands == case.legacy == case.ctl.ops == lower_samples == []
    assert case.clock.waits == case.backend_waits == []


def test_observed_native_frame_is_required_even_after_guard_preparation(panel, no_common_sampling, lower_samples):
    case = panel()
    case.runner.before_input = lambda *_: setattr(case.ctl, "_raw_size_observed", False)
    result = case.runner.run()
    assert result.status == "failed" and "observed native 1280x720" in result.reason
    assert result.variables["entered"] is False and case.screens == [1, 2]
    assert case.commands == case.legacy == case.ctl.ops == lower_samples == []


@pytest.mark.parametrize("error", [DeviceError("fixture transport failed"), TimeoutError("fixture timeout")])
def test_command_error_is_one_attempt_without_success_or_fallback(panel, no_common_sampling, lower_samples, error):
    case = panel(command_error=error)
    result = case.runner.run()
    assert result.status == "failed" and "fixture" in result.reason
    assert case.commands == [["shell", "input", "tap", 960, 580]]
    assert case.legacy == [] and result.actions == 1
    assert result.variables["entered"] is False and case.runner._foster_selector is case.selector
    assert case.screens == [1, 2] and len(case.ctl.ops) == 1
    assert lower_samples == [(0, 17, 3), (0, 11, 3)]
    assert case.clock.waits == case.backend_waits == []


def test_interrupted_business_wait_does_not_mark_success_or_repeat(panel, no_common_sampling, lower_samples):
    case = panel()

    def interrupt(_):
        raise DeviceError("fixture business wait interrupted")

    case.clock.on_sleep = interrupt
    result = case.runner.run()
    assert result.failure_kind == "device" and result.variables["entered"] is False
    assert case.commands == [["shell", "input", "tap", 960, 580]] and case.legacy == []
    assert case.screens == [1, 2] and case.clock.waits == [.25]
    assert case.runner._foster_selector is case.selector


@pytest.mark.parametrize("mode", ["stop", "action_limit", "lease_denied", "budget"])
def test_fresh_input_boundary_still_prevents_dispatch(panel, no_common_sampling, lower_samples, mode):
    case = panel()
    stopped = [False]
    released = []
    case.runner.should_stop = lambda: stopped[0]

    def before(*_):
        if mode == "lease_denied":
            raise ConfirmationDenied("fixture lease denied")
        if mode == "budget":
            raise BudgetExceeded("fixture budget exhausted")
        if mode == "action_limit":
            case.runner.max_actions = 0
        else:
            stopped[0] = True
        return released.append

    case.runner.before_input = before
    result = case.runner.run()
    expected = {"stop": "stopped", "action_limit": "limit", "lease_denied": "failed", "budget": "failed"}
    assert result.status == expected[mode], result.summary()
    assert result.variables["entered"] is False and result.actions == 0 and case.screens == [1, 2]
    assert case.commands == case.legacy == case.ctl.ops == lower_samples == []
    assert released == ([False] if mode in ("stop", "action_limit") else [])


def test_observe_is_input_free_not_a_source_backend_validation(panel, no_common_sampling, lower_samples):
    case = panel(observe=True, capable=False, style="assttyys")
    result = case.runner.run()
    assert result.status == "success" and result.variables["entered"] is False
    assert case.screens == [1] and case.reader_calls == []
    assert case.commands == case.legacy == case.ctl.ops == lower_samples == []
    assert result.evidence["verified"] is False


def test_default_enter_preserves_legacy_call_sampling_and_1500_delay(panel, monkeypatch):
    case = panel(source=False)
    sampled = []

    def point(rect, cfg):
        sampled.append(("point", list(rect)))
        return 963, 584

    def press(cfg, hint):
        sampled.append(("press", hint))
        return 37

    def delay(cfg, milliseconds):
        sampled.append(("delay", milliseconds))
        return milliseconds + 40

    monkeypatch.setattr(base_module, "pick_point", point)
    monkeypatch.setattr(base_module, "press_ms", press)
    monkeypatch.setattr(base_module, "after_delay_ms", delay)
    case.ctl.oas_click = lambda *_args, **_kwargs: pytest.fail("default took source dispatch")
    result = case.runner.run()
    assert result.status == "success" and result.variables["entered"] is True
    assert sampled == [("point", FRESH_RECT), ("press", None), ("delay", 1500)]
    assert case.legacy == [(963, 584, 37)] and case.commands == []
    assert sum(case.clock.waits) == pytest.approx(1.54)
    assert "oas_source" not in case.ctl.ops[0] and case.backend_waits == []


@pytest.mark.parametrize("source", [None, True, [], "adb", {}, {"backend": "adb"},
    {"backend": True, "target": "rule_image"}, {"backend": "nemu", "target": "rule_image"},
    {"backend": "adb", "target": "rule_click"}, {"backend": "adb", "target": 1},
    {"backend": "adb", "target": "rule_image", "delay": 500}])
def test_schema_rejects_nonfixed_source(source):
    raw = _raw()
    raw["states"][0]["do"][0]["select_foster"]["enter_realm"]["oas_source"] = source
    with pytest.raises(WorkflowError):
        load_workflow(raw)


@pytest.mark.parametrize("field,value", [("delay", 500), ("press_ms", 30), ("unknown", True)])
def test_schema_rejects_enter_unknown_fields(field, value):
    raw = _raw()
    raw["states"][0]["do"][0]["select_foster"]["enter_realm"][field] = value
    with pytest.raises(WorkflowError):
        load_workflow(raw)


@pytest.mark.parametrize("change", ["enter_type", "button_type", "output_metric", "missing_tabs", "outer_source"])
def test_schema_keeps_nested_structure_and_output_constraints(change):
    raw = _raw()
    action = raw["states"][0]["do"][0]
    spec = action["select_foster"]
    if change == "enter_type":
        spec["enter_realm"] = True
    elif change == "button_type":
        spec["enter_realm"]["button"] = 1
    elif change == "output_metric":
        spec["enter_realm"]["entered_var"] = "actions"
    elif change == "missing_tabs":
        del spec["selected_tabs"]
    else:
        action["oas_source"] = dict(IMAGE)
    with pytest.raises(WorkflowError):
        load_workflow(raw)


@pytest.mark.parametrize("source", [False, True])
def test_schema_preserves_legacy_unknown_select_foster_spec_fields(source):
    raw = _raw(source=source)
    spec = raw["states"][0]["do"][0]["select_foster"]
    spec["legacy_extension"] = {"fixture": True}
    loaded = load_workflow(raw)
    assert loaded.states[0]["do"][0]["select_foster"] == spec


@pytest.mark.parametrize("max_pages", [True, 0, 61, 30.0])
def test_schema_preserves_original_max_pages_error(max_pages):
    raw = _raw()
    raw["states"][0]["do"][0]["select_foster"]["max_pages"] = max_pages
    with pytest.raises(WorkflowError) as error:
        load_workflow(raw)
    assert str(error.value) == "state ranked_foster.do[0]: select_foster.max_pages 需要 1–60 的整数"


def test_engine_revalidates_nested_source_before_any_dispatch(panel, no_common_sampling, lower_samples):
    case = panel()
    # Simulate post-validation mutation; the nested runtime action still rejects RuleClick.
    case.runner.wf.states[0]["do"][0]["select_foster"]["enter_realm"]["oas_source"]["target"] = "rule_click"
    result = case.runner.run()
    assert result.status == "failed" and "rule_image" in result.reason
    assert result.variables["entered"] is False and result.actions == 0
    assert case.commands == case.legacy == case.ctl.ops == lower_samples == []


@pytest.fixture
def composition(monkeypatch, tmp_path):
    """Isolate composition only; never pretend these stubs authenticate upstream.

    Schema and runtime are NOT stubbed in any of the integration tests above.
    Here sibling compilers/pin I/O are replaced so only the new option's raw
    output delta, dependency gate and binder's drift checks are under test.
    """
    checks = []

    def base(*_args, **_kwargs):
        return {"format": 1, "name": "fixture", "resources": [], "params": {},
            "vars": {"ku_phase": "navigate"}, "navigation": {"pages": {}, "calls": {}},
            "states": [
                {"id": "ku_friend_list_ready", "when": {"all": [
                    {"expr": "ku_phase == 'friends'"}, {"res": "KekkaiUtilize::I_U_ENTER_REALM"}]},
                 "do": [{"stop": "fixture"}]},
                {"id": "ku_friend_list_open", "when": {"all": [{"expr": "ku_phase == 'friends'"}]},
                 "do": [{"wait": 0}]},
            ],
            "oas_kekkai_foster_contract": {"source_obligations": [
                {"id": "ku_friend_scan", "blocking": True, "requirement": "retained"},
                {"id": "ku_followups", "blocking": True}]}}

    monkeypatch.setattr(kekkai, "compile_kekkai_foster_check", base)
    monkeypatch.setattr(kekkai, "compile_kekkai_realm_harvest", lambda *_: {
        "resources": [], "vars": {}, "params": {}, "states": []})
    monkeypatch.setattr(kekkai, "compile_kekkai_guild_harvest", lambda *_args, **_kwargs: {
        "resources": [], "vars": {}, "params": {"kg_max_tries": {"default": 3}}, "states": [],
        "navigation": {"calls": {}}, "oas_kekkai_guild_contract": {"source_pins": dict(kekkai.PINS)}})
    monkeypatch.setattr(kekkai, "bind_growth", lambda *_: None)
    monkeypatch.setattr(kekkai, "bind_schedule", lambda _source, raw: raw["params"].update(
        oas_success_seconds={"default": 1}))
    monkeypatch.setattr(kekkai, "load_workflow", lambda *_: None)
    monkeypatch.setattr(kekkai, "_verify_sources", lambda source, pins: checks.append((source, dict(pins))))

    def compile(**options):
        return kekkai.compile_kekkai_occupied_candidate(tmp_path, tmp_path, scan_friends=True,
                                                       **{"inspect_friend_realm": True, **options})

    return SimpleNamespace(compile=compile, checks=checks, root=tmp_path)


def _entry(raw):
    return next(state for state in raw["states"] if state["id"] == "ku_friend_list_ready")


@pytest.mark.parametrize("retry", [False, True])
def test_compiler_opt_in_changes_only_enter_source_and_narrow_contract(composition, retry):
    omitted = composition.compile(retry_empty_friends=retry)
    explicit = composition.compile(retry_empty_friends=retry, oas_source_foster_enter=False)
    assert omitted == explicit and composition.checks == []
    opted = composition.compile(retry_empty_friends=retry, oas_source_foster_enter=True)
    assert composition.checks == [(composition.root, kekkai.EXPECTED_FOSTER_ENTER_SOURCE_SHA256)]
    expected = copy.deepcopy(omitted)
    _entry(expected)["do"][0]["select_foster"]["enter_realm"]["oas_source"] = dict(IMAGE)
    contract = opted["oas_kekkai_candidate_contract"]["oas_source_foster_enter"]
    expected["oas_kekkai_candidate_contract"]["oas_source_foster_enter"] = copy.deepcopy(contract)
    assert opted == expected
    assert contract["business_delay_ms"] == 500 and contract["source"]["start_line"] == 451
    assert contract["oas_source"] == IMAGE and contract["source_pins"] == kekkai.EXPECTED_FOSTER_ENTER_SOURCE_SHA256
    assert opted["oas_kekkai_candidate_contract"]["original_task_complete"] is False
    assert opted["oas_kekkai_candidate_contract"]["source_obligations"] == omitted["oas_kekkai_candidate_contract"]["source_obligations"]
    # Existing post-entry inspection timeout is retained, not a new entry retry loop.
    assert any(state["id"] == "ku_foster_realm_inspection_timeout" for state in opted["states"])


@pytest.mark.parametrize("value", [0, 1, None, "false", [], {}])
def test_compiler_requires_strict_bool_before_reading_sources(composition, value):
    with pytest.raises(ValueError, match="strict bool"):
        composition.compile(oas_source_foster_enter=value)
    assert composition.checks == []


@pytest.mark.parametrize("inspect", [False, 1, "true", None])
def test_compiler_source_requires_explicit_inspection(composition, inspect):
    with pytest.raises(ValueError, match="inspect_friend_realm=True"):
        composition.compile(oas_source_foster_enter=True, inspect_friend_realm=inspect)
    assert composition.checks == []


def test_compiler_keeps_ranked_scan_dependency(composition):
    with pytest.raises(ValueError, match="ranked dual-tab scan"):
        kekkai.compile_kekkai_occupied_candidate(composition.root, composition.root,
            inspect_friend_realm=True, oas_source_foster_enter=True)


@pytest.mark.parametrize("drift", ["duplicate", "guard", "float", "button", "unknown", "initial"])
def test_binding_structure_drift_fails_without_guessing(composition, monkeypatch, drift):
    original = kekkai._bind_friend_realm_inspection

    def altered(raw):
        original(raw)
        state = _entry(raw)
        spec = state["do"][0]["select_foster"]
        if drift == "duplicate":
            raw["states"].append(copy.deepcopy(state))
        elif drift == "guard":
            state["when"]["all"].pop()
        elif drift == "float":
            spec["max_pages"] = 30.0
        elif drift == "button":
            spec["enter_realm"]["button"] = spec["selected_tabs"][0]
        elif drift == "unknown":
            spec["enter_realm"]["delay"] = 500
        else:
            raw["vars"]["ku_foster_entered"] = 0

    monkeypatch.setattr(kekkai, "_bind_friend_realm_inspection", altered)
    with pytest.raises(ValueError, match="binding structure mismatch"):
        composition.compile(oas_source_foster_enter=True)


def test_new_pins_are_only_preapproved_task_and_shared_chain_constants():
    shared = {path: digest for path, digest in EXPECTED_LOGIN_RED_CLOSE_SOURCE_SHA256.items()
              if not path.startswith("tasks/Restart/")}
    task = {path: kekkai.PINS[path] for path in (kekkai.ENTRY, "tasks/KekkaiUtilize/assets.py")}
    assert kekkai.EXPECTED_FOSTER_ENTER_SOURCE_SHA256 == {**task, **shared}
    assert kekkai.FOSTER_ENTER_SOURCE_DESIGNATION == "48f34cb0d73304f290e5d653ad052f67da1ff4e6"


@pytest.mark.parametrize("filename", list(kekkai.EXPECTED_FOSTER_ENTER_SOURCE_SHA256))
def test_each_approved_input_chain_pin_rejects_drift(tmp_path, filename):
    path = tmp_path / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# inert, deliberately unapproved fixture\n", encoding="utf-8")
    approved = kekkai.EXPECTED_FOSTER_ENTER_SOURCE_SHA256[filename]
    # The expected value remains the preapproved constant, never this file's hash.
    with pytest.raises(ValueError, match="source fingerprint mismatch"):
        kekkai._verify_sources(tmp_path, {filename: approved})
    assert kekkai.EXPECTED_FOSTER_ENTER_SOURCE_SHA256[filename] == approved


def test_missing_source_stops_compilation_before_any_sibling_compiler(tmp_path, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("source pins were not checked before compilation")

    monkeypatch.setattr(kekkai, "compile_kekkai_foster_check", forbidden)
    with pytest.raises(OSError):
        kekkai.compile_kekkai_occupied_candidate(tmp_path, tmp_path, scan_friends=True,
            inspect_friend_realm=True, oas_source_foster_enter=True)
