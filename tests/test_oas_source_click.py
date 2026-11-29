"""Offline behavior checks for the explicit OAS ordinary ADB click contract."""
from __future__ import annotations

import copy
import random

import cv2
import numpy as np
import pytest

from helpers import FakeClock, blank
from onmyoji_agentflow.device import adb as adb_module
from onmyoji_agentflow.device import base as base_module
from onmyoji_agentflow.device.adb import AdbDevice
from onmyoji_agentflow.device.base import Controller, Device
from onmyoji_agentflow.device.humanize import HumanizeConfig
from onmyoji_agentflow.device.replay import ReplayDevice
from onmyoji_agentflow.errors import WorkflowError
from onmyoji_agentflow.workflow.engine import Runner
from onmyoji_agentflow.workflow.schema import load_workflow


RECT = [100, 200, 120, 240]
IMAGE = {"backend": "adb", "target": "rule_image"}
CLICK = {"backend": "adb", "target": "rule_click"}


def forbidden(*args, **kwargs):
    raise AssertionError("unexpected legacy input, common sampling or random call")


@pytest.fixture
def no_common_sampling(monkeypatch):
    for name in ("pick_point", "press_ms", "after_delay_ms"):
        monkeypatch.setattr(base_module, name, forbidden)
    for name in ("randint", "uniform", "random", "choice"):
        monkeypatch.setattr(random, name, forbidden)


@pytest.fixture
def lower_samples(monkeypatch):
    calls = []

    def draw(low, high, size):
        calls.append((low, high, size))
        return np.full(size, low, dtype=np.int64)

    monkeypatch.setattr(np.random, "randint", draw)
    return calls


def controller_for(*, shape=(720, 1280, 3), style="oas", observe=False, screenshot=True):
    device = ReplayDevice([np.zeros(shape, dtype=np.uint8)])
    waits = []
    controller = Controller(device, HumanizeConfig(style=style), observe=observe, sleep=waits.append)
    if screenshot:
        controller.screenshot()
    return controller, device, waits


def raw_click(action, when=None):
    return {"format": 1, "name": "source-click", "states": [
        {"id": "click", "when": when or {"expr": "True"},
         "do": [copy.deepcopy(action), {"stop": "done"}]}]}


@pytest.mark.parametrize("source,expected_calls", [
    (IMAGE, [(0, 20, 3), (0, 40, 3)]),
    (CLICK, [(100, 120, 3), (200, 240, 3)]),
])
def test_source_samplers_keep_axis_order_bounds_and_three_sample_rounding(
        monkeypatch, no_common_sampling, source, expected_calls):
    calls = []

    def draw(low, high, size):
        offsets = [0, 1, 1] if not calls else [0, 2, 3]
        calls.append((low, high, size))
        return np.array(offsets, dtype=np.int64) + low

    monkeypatch.setattr(np.random, "randint", draw)
    controller, device, waits = controller_for()
    monkeypatch.setattr(device, "tap", forbidden)
    assert controller.oas_click(RECT, source) == (101, 202)
    assert calls == expected_calls
    assert device.inputs == [("oas_click_adb", 101, 202)]
    assert waits == []
    assert controller.ops == [{
        "op": "click", "oas_source": source, "rect": RECT, "point": [101, 202],
        "command_kind": "input tap", "duration_encoded": False,
        "business_delay_ms": 0, "observe": False,
    }]
    assert "press_ms" not in controller.ops[0]


@pytest.mark.parametrize("rect", [
    [1.0, 2, 3, 4], [True, 2, 3, 4], [1, 2, 3], [1, 2, 3, 4, 5],
    [10, 20, 10, 40], [10, 20, 30, 20], [30, 20, 10, 40],
    [-1, 0, 10, 20], [0, 0, 1281, 720], [0, 0, 1280, 721],
    [0, 0, float("nan"), 10], None,
])
def test_invalid_rect_fails_before_rng_logging_or_input(monkeypatch, rect):
    monkeypatch.setattr(np.random, "randint", forbidden)
    controller, device, waits = controller_for()
    with pytest.raises(ValueError, match="oas_source"):
        controller.oas_click(rect, IMAGE)
    assert controller.ops == device.inputs == waits == []


def test_full_native_extent_is_valid_without_clamping(lower_samples, no_common_sampling):
    controller, device, _ = controller_for()
    assert controller.oas_click([0, 0, 1280, 720], IMAGE) == (0, 0)
    assert lower_samples == [(0, 1280, 3), (0, 720, 3)]
    assert device.inputs == [("oas_click_adb", 0, 0)]


class LegacyOnly(Device):
    name = "adb"  # A backend name alone is not an opt-in capability.

    def __init__(self):
        self.inputs = []

    def screenshot(self):
        return blank()

    def tap(self, *args):
        self.inputs.append(args)

    def swipe(self, *args):
        self.inputs.append(args)


@pytest.mark.parametrize("observe", [False, True])
def test_unsupported_backend_fails_closed_even_in_observe(monkeypatch, observe):
    monkeypatch.setattr(np.random, "randint", forbidden)
    device, waits = LegacyOnly(), []
    controller = Controller(device, observe=observe, sleep=waits.append)
    controller.screenshot()
    with pytest.raises(NotImplementedError, match="explicit OAS ADB click"):
        controller.oas_click(RECT, IMAGE)
    assert controller.ops == device.inputs == waits == []


@pytest.mark.parametrize("options", [
    {"style": "assttyys"}, {"style": "unknown"}, {"screenshot": False},
    {"shape": (1080, 1920, 3)}, {"shape": (1280, 720, 3)},
])
def test_wrong_style_or_unobserved_or_non_native_geometry_rejects_before_rng(monkeypatch, options):
    monkeypatch.setattr(np.random, "randint", forbidden)
    controller, device, waits = controller_for(**options)
    with pytest.raises(ValueError, match="oas_source"):
        controller.oas_click(RECT, IMAGE)
    assert controller.ops == device.inputs == waits == []


def test_observe_records_intent_but_never_calls_the_primitive(lower_samples, no_common_sampling, monkeypatch):
    controller, device, waits = controller_for(observe=True)
    monkeypatch.setattr(device, "oas_click_adb", forbidden)
    controller.oas_click(RECT, IMAGE, delay_ms=12.5)
    assert device.inputs == []
    assert waits == [0.0125]
    assert controller.ops[0]["observe"] is True
    assert controller.ops[0]["duration_encoded"] is False


@pytest.mark.parametrize("advance", [False, True])
def test_replay_explicit_primitive_records_and_advances_once(monkeypatch, advance):
    device = ReplayDevice([blank() for _ in range(3)], advance_on_input=advance)
    monkeypatch.setattr(device, "tap", forbidden)
    device.oas_click_adb(12, 34)
    assert device.inputs == [("oas_click_adb", 12, 34)]
    assert device.index == (1 if advance else 0)


@pytest.mark.parametrize("elapsed,expected_waits", [
    (0.0, [0.05]), (0.049, [0.05]), (0.05, [0.05]), (0.050001, []), (0.2, []),
])
def test_adb_primitive_is_always_tap_with_full_conditional_wait(monkeypatch, elapsed, expected_waits):
    device = object.__new__(AdbDevice)
    commands, waits = [], []
    device._run = lambda command: commands.append(command)
    times = iter((0.0, elapsed))
    monkeypatch.setattr(adb_module.time, "time", lambda: next(times))
    monkeypatch.setattr(adb_module.time, "sleep", waits.append)
    monkeypatch.setattr(device, "tap", forbidden)
    device.oas_click_adb(12, 34)
    assert commands == [["shell", "input", "tap", 12, 34]]
    assert waits == expected_waits  # full 50ms, not 50ms minus elapsed


def test_adb_primitive_has_no_duration_argument_or_retry(monkeypatch):
    device = object.__new__(AdbDevice)
    commands, waits = [], []

    def fail(command):
        commands.append(command)
        raise RuntimeError("synthetic transport failure")

    device._run = fail
    monkeypatch.setattr(adb_module.time, "sleep", waits.append)
    with pytest.raises(TypeError):
        device.oas_click_adb(12, 34, 100)
    with pytest.raises(TypeError):
        device.oas_click_adb(12, 34, duration_ms=100)
    assert commands == []
    with pytest.raises(RuntimeError, match="synthetic transport failure"):
        device.oas_click_adb(12, 34)
    assert commands == [["shell", "input", "tap", 12, 34]]
    assert waits == []


@pytest.mark.parametrize("point", [(True, 1), (1.0, 2), (-1, 2), (1280, 2), (1, 720)])
@pytest.mark.parametrize("backend", [AdbDevice, ReplayDevice])
def test_explicit_primitives_reject_bad_points_without_input(backend, point):
    device = object.__new__(backend) if backend is AdbDevice else ReplayDevice([blank()])
    commands = []
    if backend is AdbDevice:
        device._run = commands.append
    with pytest.raises(ValueError, match="oas_source point"):
        device.oas_click_adb(*point)
    assert commands == []
    if backend is ReplayDevice:
        assert device.inputs == [] and device.index == 0


def test_backend_wait_precedes_exact_business_wait(monkeypatch, lower_samples, no_common_sampling):
    device, events = object.__new__(AdbDevice), []
    device._run = lambda command: events.append(("command", command))
    device.screenshot = blank
    times = iter((0.0, 0.04))
    monkeypatch.setattr(adb_module.time, "time", lambda: next(times))
    monkeypatch.setattr(adb_module.time, "sleep", lambda value: events.append(("primitive_wait", value)))
    controller = Controller(device, sleep=lambda value: events.append(("business_wait", value)))
    controller.screenshot()
    controller.oas_click(RECT, IMAGE, delay_ms=25.5)
    assert events == [("command", ["shell", "input", "tap", 100, 200]),
                      ("primitive_wait", 0.05), ("business_wait", 0.0255)]


@pytest.mark.parametrize("extra,expected", [({}, []), ({"delay": 0}, []), ({"delay": 25.5}, [0.0255])])
def test_runner_uses_only_explicit_scalar_business_delay(lower_samples, no_common_sampling, extra, expected):
    action = {"click": RECT, "oas_source": CLICK, **extra}
    device, waits = ReplayDevice([blank()]), []
    controller = Controller(device, sleep=waits.append)
    result = Runner(load_workflow(raw_click(action)), controller, clock=FakeClock()).run()
    assert result.status == "success", result.summary()
    assert result.actions == 1
    assert device.inputs == [("oas_click_adb", 100, 200)]
    assert waits == expected
    assert controller.ops[0]["business_delay_ms"] == extra.get("delay", 0)


def image_case(tmp_path, action):
    # Real nondegenerate template matching, not a recognizer stub.
    patch = np.random.default_rng(812).integers(0, 255, (7, 9, 3), dtype=np.uint8)
    path = tmp_path / "source-click-template.png"
    assert cv2.imwrite(str(path), patch)
    first, fresh = blank(), blank()
    first[200:207, 100:109] = patch
    fresh[300:307, 700:709] = patch
    raw = raw_click(action, {"res": "mark"})
    raw["inline_resources"] = {"mark": {"type": "image", "path": str(path), "threshold": 0.999}}
    return raw, first, fresh


def test_rule_image_click_found_uses_fresh_real_match_box(
        tmp_path, lower_samples, no_common_sampling):
    action = {"click_found": True, "oas_source": IMAGE, "recheck": True}
    raw, first, fresh = image_case(tmp_path, action)
    device, waits = ReplayDevice([first, fresh]), []
    controller = Controller(device, sleep=waits.append)
    result = Runner(load_workflow(raw), controller, clock=FakeClock()).run()
    assert result.status == "success", result.summary()
    assert device.inputs == [("oas_click_adb", 700, 300)]
    assert controller.ops[0]["rect"] == [700, 300, 709, 307]
    assert lower_samples == [(0, 9, 3), (0, 7, 3)]
    assert waits == [] and result.actions == 1


def test_disappearing_match_never_samples_or_clicks_stale_box(tmp_path, monkeypatch):
    raw, first, _ = image_case(tmp_path, {"click_found": True, "oas_source": IMAGE, "recheck": True})
    monkeypatch.setattr(np.random, "randint", forbidden)
    device = ReplayDevice([first, blank()])
    controller = Controller(device, sleep=lambda _: None)
    result = Runner(load_workflow(raw), controller, clock=FakeClock()).run()
    assert result.failure_kind == "recognition", result.summary()
    assert controller.ops == device.inputs == [] and result.actions == 0


def test_recheck_retry_rescans_before_exactly_one_source_input(tmp_path, lower_samples, no_common_sampling):
    action = {"click_found": True, "oas_source": IMAGE, "recheck": True, "recheck_retry": True}
    raw, first, fresh = image_case(tmp_path, action)
    device = ReplayDevice([first, blank(), fresh, fresh])
    controller = Controller(device, sleep=lambda _: None)
    result = Runner(load_workflow(raw), controller, clock=FakeClock()).run()
    assert result.status == "success", result.summary()
    assert device.inputs == [("oas_click_adb", 700, 300)] and result.actions == 1
    assert lower_samples == [(0, 9, 3), (0, 7, 3)]


INVALID_SOURCES = [None, [], {}, {"backend": "adb"}, {"target": "rule_click"},
    {"backend": "minitouch", "target": "rule_click"}, {"backend": "adb", "target": "long_click"},
    {"backend": True, "target": "rule_image"}, {"backend": "adb", "target": []},
    {**IMAGE, "extra": 0}]


@pytest.mark.parametrize("source", INVALID_SOURCES)
def test_schema_rejects_invalid_source_metadata_before_any_input(source, monkeypatch):
    monkeypatch.setattr(np.random, "randint", forbidden)
    device = ReplayDevice([blank()])
    with pytest.raises(WorkflowError, match="oas_source"):
        load_workflow(raw_click({"click": RECT, "oas_source": source}))
    assert device.inputs == []


INVALID_EXTRAS = [
    {"press_ms": 0}, {"press_ms": None}, {"press": 10}, {"duration_ms": 10}, {"duration": 10},
    {"default_delay": 500}, {"delay_ms": 500}, {"typo": 1}, {"offset": [0, 0, 1, 1]},
    {"delay": [0, 10]}, {"delay": (0, 10)}, {"delay": "10"}, {"delay": None},
    {"delay": True}, {"delay": -1}, {"delay": float("nan")}, {"delay": float("inf")},
    {"delay": 2_147_483_648}, {"first": "yes"}, {"recheck": 1}, {"assttyys_source": {}},
]


@pytest.mark.parametrize("extra", INVALID_EXTRAS)
def test_schema_rejects_unknown_keys_press_and_non_scalar_delay(extra):
    with pytest.raises(WorkflowError, match="oas_source"):
        load_workflow(raw_click({"click": RECT, "oas_source": IMAGE, **extra}))


@pytest.mark.parametrize("operation", [
    {"back": True}, {"swipe": [RECT, RECT]}, {"click_random": [RECT]}, {"wait": 1},
    {"click": RECT, "back": True}, {"click_found": True},
    {"click_found": True, "recheck": False}, {"click_found": 1, "recheck": True},
    {"click_found": True, "recheck": True, "use_match_size": False},
    {"click_found": True, "recheck": True, "offset": [0, 0, 9, 7]},
    {"click_found": True, "recheck": True, "projected_rect": [0, 0, 9, 7]},
])
def test_schema_rejects_other_operations_or_ambiguous_found_geometry(operation):
    with pytest.raises(WorkflowError):
        load_workflow(raw_click({**operation, "oas_source": IMAGE}))


@pytest.mark.parametrize("condition", [{"expr": "True"}, {"not": {"expr": "False"}}])
def test_source_click_found_requires_positive_match_geometry(condition):
    with pytest.raises(WorkflowError, match="positive fresh match box"):
        load_workflow(raw_click({"click_found": True, "oas_source": IMAGE, "recheck": True}, condition))


@pytest.mark.parametrize("rect", [[1.0, 2, 3, 4], [True, 2, 3, 4], [3, 2, 1, 4], [1, 2, 1, 4], [0, 0, 1281, 720]])
@pytest.mark.parametrize("resource", [False, True])
def test_schema_checks_literal_and_resource_rectangles_without_normalizing(rect, resource):
    raw = raw_click({"click": "target" if resource else rect, "oas_source": CLICK})
    if resource:
        raw["inline_resources"] = {"target": {"rect": rect}}
    with pytest.raises(WorkflowError, match="oas_source rect"):
        load_workflow(raw)


@pytest.mark.parametrize("style", ["oas", "assttyys"])
def test_legacy_runner_keeps_press_default_delay_and_dispatch(monkeypatch, style):
    sampled_delays, waits = [], []
    monkeypatch.setattr(base_module, "pick_point", lambda *_: (110, 220))
    monkeypatch.setattr(base_module, "press_ms", lambda *_: 91)

    def delay(cfg, hint):
        sampled_delays.append((cfg.style, hint))
        return 123

    monkeypatch.setattr(base_module, "after_delay_ms", delay)
    device = ReplayDevice([blank()])
    controller = Controller(device, HumanizeConfig(style=style), sleep=waits.append)
    result = Runner(load_workflow(raw_click({"click": RECT})), controller, clock=FakeClock()).run()
    assert result.status == "success", result.summary()
    assert device.inputs == [("tap", 110, 220)]
    assert sampled_delays == [(style, 500)] and waits == [0.123]
    assert controller.ops == [{"op": "click", "rect": RECT, "point": [110, 220],
                               "press_ms": 91, "observe": False}]


def test_legacy_adb_tap_threshold_is_not_changed(monkeypatch):
    device, commands = object.__new__(AdbDevice), []
    device._run = commands.append
    monkeypatch.setattr(adb_module.time, "time", lambda: 0.0)
    monkeypatch.setattr(adb_module.time, "sleep", lambda _: None)
    device.tap(12, 34, 80)
    device.tap(12, 34, 81)
    assert commands == [["shell", "input", "tap", 12, 34],
                        ["shell", "input", "swipe", 12, 34, 12, 34, 81]]


@pytest.mark.parametrize("target", [
    {"rect_vars": ["rx", "ry", "rw", "rh"]},
    {"rect_param": "area"},
])
def test_source_click_rejects_dict_targets_but_legacy_schema_still_accepts(target, monkeypatch):
    monkeypatch.setattr(np.random, "randint", forbidden)
    raw = raw_click({"click": target, "oas_source": CLICK, "recheck": True})
    raw["vars"] = {"rx": 100, "ry": 200, "rw": 20, "rh": 40}
    raw["params"] = {"area": {"default": "100,200,120,240"}}
    with pytest.raises(WorkflowError, match="oas_source click only supports literal/resource rectangles"):
        load_workflow(raw)
    # Otherwise valid dict targets retain their existing non-opt-in schema behavior.
    legacy = copy.deepcopy(raw)
    legacy["states"][0]["do"][0].pop("oas_source")
    load_workflow(legacy)
