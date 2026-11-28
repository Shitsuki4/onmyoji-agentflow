"""Offline tests for the isolated ordinary assttyys Shell swipe capability."""
from __future__ import annotations

import numpy as np
import pytest

from onmyoji_agentflow.device import base as base_module
from onmyoji_agentflow.device.adb import AdbDevice
from onmyoji_agentflow.device.base import Controller, Device
from onmyoji_agentflow.device.humanize import HumanizeConfig
from onmyoji_agentflow.device.nemu import NemuDevice
from onmyoji_agentflow.device.replay import ReplayDevice


START_RECT = (100, 200, 140, 260)
END_RECT = (600, 300, 680, 420)
START = (120, 240)
END = (640, 360)
DURATION = 137
INVALID_DURATIONS = [0, -1, 1.0, float("nan"), float("inf"), True, False, None]


class LegacyDevice(Device):
    """A valid legacy backend which has not opted into the new capability."""

    def __init__(self, frame_shape=(720, 1280, 3)):
        self.frame_shape = frame_shape
        self.swipes = []
        self.timed = []
        self.events = []

    def screenshot(self):
        return np.zeros(self.frame_shape, dtype=np.uint8)

    def tap(self, x, y, press_ms=40):
        raise AssertionError("a swipe must not fall back to tap")

    def swipe(self, p1, p2, duration_ms=400):
        self.swipes.append((p1, p2, duration_ms))
        self.events.append(("swipe", p1, p2, duration_ms))


class RecordingDevice(LegacyDevice):
    def __init__(self, frame_shape=(720, 1280, 3)):
        super().__init__(frame_shape)
        self.error = None

    def assttyys_swipe(self, p1, p2, duration_ms):
        self.timed.append((p1, p2, duration_ms))
        self.events.append(("assttyys_swipe", p1, p2, duration_ms))
        if self.error is not None:
            raise self.error


class ForbiddenIpc:
    def __init__(self):
        self.accesses = []

    def __getattr__(self, name):
        self.accesses.append(name)
        raise AssertionError(f"ordinary assttyys swipe must not access IPC: {name}")


class LegacyIpc:
    def __init__(self):
        self.swipes = []

    def swipe_nemu_ipc(self, p1, p2):
        self.swipes.append((p1, p2))


def make_adb():
    device = object.__new__(AdbDevice)
    commands = []
    device._run = lambda command, binary=False, timeout=None: commands.append(command)
    return device, commands


def make_nemu(touch, adb):
    device = object.__new__(NemuDevice)
    device.touch, device.adb, device.ipc = touch, adb, ForbiddenIpc()
    return device


@pytest.fixture
def fixed_swipe(monkeypatch):
    calls = {"samples": [], "delays": []}

    def sample(start_rect, end_rect, cfg):
        calls["samples"].append((start_rect, end_rect, cfg))
        return START, END, DURATION

    def delay(cfg, hint):
        calls["delays"].append((cfg.style, hint))
        return 73

    monkeypatch.setattr(base_module, "swipe_points", sample)
    monkeypatch.setattr(base_module, "after_delay_ms", delay)
    return calls


@pytest.mark.parametrize("style", ["oas", "assttyys"])
def test_controller_dispatches_swipe_and_keeps_endpoints_duration_and_delay_order(style, fixed_swipe):
    device = RecordingDevice()
    controller = Controller(device, HumanizeConfig(style=style),
                            sleep=lambda seconds: device.events.append(("sleep", seconds)))
    result = controller.swipe(START_RECT, END_RECT, delay_ms=345, duration_ms=(100, 200))

    assert result == (START, END)
    expected_kind = "assttyys_swipe" if style == "assttyys" else "swipe"
    assert device.events == [(expected_kind, START, END, DURATION), ("sleep", 0.073)]
    assert device.timed == ([(START, END, DURATION)] if style == "assttyys" else [])
    assert device.swipes == ([(START, END, DURATION)] if style == "oas" else [])
    assert controller.ops == [{"op": "swipe", "from": list(START), "to": list(END),
                               "duration_ms": DURATION, "observe": False}]
    assert len(fixed_swipe["samples"]) == 1
    start_rect, end_rect, sampled_cfg = fixed_swipe["samples"][0]
    assert (start_rect, end_rect) == (START_RECT, END_RECT)
    assert sampled_cfg.style == style
    assert sampled_cfg.swipe_duration_ms == (100, 200)
    assert fixed_swipe["delays"] == [(style, 345)]


def test_controller_assttyys_swipe_scales_both_endpoints_but_not_duration(fixed_swipe):
    device = RecordingDevice(frame_shape=(1080, 1920, 3))
    controller = Controller(device, HumanizeConfig(style="assttyys"), sleep=lambda _: None)

    assert controller.screenshot().shape == (720, 1280, 3)
    assert controller.raw_size == (1920, 1080)
    assert controller.swipe(START_RECT, END_RECT, delay_ms=0) == (START, END)
    assert device.timed == [((180, 360), (960, 540), DURATION)]
    assert device.swipes == []
    assert controller.ops[0]["from"] == list(START)
    assert controller.ops[0]["to"] == list(END)
    assert controller.ops[0]["duration_ms"] == DURATION


def test_observe_assttyys_swipe_has_zero_input_and_keeps_record_and_delay(fixed_swipe):
    device = RecordingDevice()
    device.error = AssertionError("observe mode must never invoke the backend")
    controller = Controller(device, HumanizeConfig(style="assttyys"), observe=True,
                            sleep=lambda seconds: device.events.append(("sleep", seconds)))

    assert controller.swipe(START_RECT, END_RECT, delay_ms=345) == (START, END)
    assert device.timed == device.swipes == []
    assert device.events == [("sleep", 0.073)]
    assert controller.ops == [{"op": "swipe", "from": list(START), "to": list(END),
                               "duration_ms": DURATION, "observe": True}]
    assert fixed_swipe["delays"] == [("assttyys", 345)]


def test_controller_unsupported_assttyys_swipe_has_no_legacy_fallback_or_delay(fixed_swipe):
    device = LegacyDevice()
    controller = Controller(device, HumanizeConfig(style="assttyys"),
                            sleep=lambda seconds: device.events.append(("sleep", seconds)))

    with pytest.raises(NotImplementedError, match="duration-preserving assttyys swipe"):
        controller.swipe(START_RECT, END_RECT)
    assert device.timed == device.swipes == device.events == []
    assert controller.ops[0]["duration_ms"] == DURATION
    assert fixed_swipe["delays"] == []


def test_controller_assttyys_swipe_error_is_preserved_without_retry_or_delay(fixed_swipe):
    device = RecordingDevice()
    error = InterruptedError("synthetic timed swipe failure")
    device.error = error
    controller = Controller(device, HumanizeConfig(style="assttyys"),
                            sleep=lambda seconds: device.events.append(("sleep", seconds)))

    with pytest.raises(InterruptedError) as caught:
        controller.swipe(START_RECT, END_RECT)
    assert caught.value is error
    assert device.timed == [(START, END, DURATION)]
    assert device.swipes == []
    assert device.events == [("assttyys_swipe", START, END, DURATION)]
    assert fixed_swipe["delays"] == []


@pytest.mark.parametrize("duration", [1, 10, 137, 400, 1200])
def test_adb_assttyys_swipe_uses_exact_shell_endpoints_and_duration(duration):
    device, commands = make_adb()
    device.assttyys_swipe(START, END, duration)
    assert commands == [["shell", "input", "swipe", *START, *END, duration]]


def test_adb_assttyys_swipe_error_is_not_retried():
    device, commands = make_adb()
    error = RuntimeError("synthetic adb failure")

    def fail(command, binary=False, timeout=None):
        commands.append(command)
        raise error

    device._run = fail
    with pytest.raises(RuntimeError) as caught:
        device.assttyys_swipe(START, END, DURATION)
    assert caught.value is error
    assert commands == [["shell", "input", "swipe", *START, *END, DURATION]]


def test_existing_adb_swipe_keeps_legacy_duration_coercion():
    device, commands = make_adb()
    device.swipe(START, END, 400.9)
    assert commands == [["shell", "input", "swipe", *START, *END, 400]]


def test_existing_nemu_swipe_keeps_oas_ipc_curve_even_with_bound_adb():
    adb = RecordingDevice()
    device = make_nemu("nemu", adb)
    device.ipc = LegacyIpc()
    device.swipe(START, END, DURATION)
    assert device.ipc.swipes == [(START, END)]
    assert adb.swipes == adb.timed == adb.events == []


def test_existing_nemu_adb_touch_swipe_keeps_legacy_adb_dispatch():
    adb = RecordingDevice()
    device = make_nemu("adb", adb)
    device.swipe(START, END, DURATION)
    assert adb.swipes == [(START, END, DURATION)]
    assert adb.timed == []
    assert device.ipc.accesses == []


@pytest.mark.parametrize("touch", ["nemu", "adb"])
def test_nemu_assttyys_swipe_delegates_once_to_bound_adb_without_ipc(touch):
    adb = RecordingDevice()
    device = make_nemu(touch, adb)
    device.assttyys_swipe(START, END, DURATION)
    assert adb.timed == [(START, END, DURATION)]
    assert adb.swipes == []
    assert adb.events == [("assttyys_swipe", START, END, DURATION)]
    assert device.ipc.accesses == []


@pytest.mark.parametrize("touch", ["nemu", "adb"])
def test_nemu_assttyys_swipe_without_bound_adb_fails_before_any_ipc(touch):
    device = make_nemu(touch, None)
    with pytest.raises(NotImplementedError, match="requires a bound ADB backend"):
        device.assttyys_swipe(START, END, DURATION)
    assert device.ipc.accesses == []


@pytest.mark.parametrize("touch", ["nemu", "adb"])
def test_nemu_assttyys_swipe_bound_adb_failure_has_no_retry_or_ipc_fallback(touch):
    adb = RecordingDevice()
    error = InterruptedError("bound adb swipe failed")
    adb.error = error
    device = make_nemu(touch, adb)
    with pytest.raises(InterruptedError) as caught:
        device.assttyys_swipe(START, END, DURATION)
    assert caught.value is error
    assert adb.timed == [(START, END, DURATION)]
    assert adb.swipes == []
    assert adb.events == [("assttyys_swipe", START, END, DURATION)]
    assert device.ipc.accesses == []


@pytest.mark.parametrize("touch", ["nemu", "adb"])
def test_nemu_assttyys_swipe_unsupported_bound_adb_has_no_legacy_fallback(touch):
    adb = LegacyDevice()
    device = make_nemu(touch, adb)
    with pytest.raises(NotImplementedError, match="duration-preserving assttyys swipe"):
        device.assttyys_swipe(START, END, DURATION)
    assert adb.timed == adb.swipes == adb.events == []
    assert device.ipc.accesses == []


@pytest.mark.parametrize("advance_on_input", [False, True])
def test_replay_assttyys_swipe_keeps_legacy_tuple_and_advances_at_most_once(advance_on_input, fixed_swipe):
    frame = np.zeros((2, 2, 3), dtype=np.uint8)
    # Three frames expose a duplicate advance instead of hiding it at the last frame.
    device = ReplayDevice([frame.copy() for _ in range(3)], advance_on_input=advance_on_input)
    controller = Controller(device, HumanizeConfig(style="assttyys"), sleep=lambda _: None)
    controller.swipe(START_RECT, END_RECT, delay_ms=0)
    assert device.inputs == [("swipe", START, END)]
    assert device.index == (1 if advance_on_input else 0)
    assert controller.ops[0]["duration_ms"] == DURATION


@pytest.mark.parametrize("duration", INVALID_DURATIONS)
def test_default_assttyys_swipe_rejects_invalid_duration_before_legacy_input(duration):
    device = LegacyDevice()
    with pytest.raises(ValueError, match="positive finite integer"):
        device.assttyys_swipe(START, END, duration)
    assert device.timed == device.swipes == device.events == []


@pytest.mark.parametrize("duration", INVALID_DURATIONS)
def test_adb_assttyys_swipe_rejects_invalid_duration_before_shell_input(duration):
    device, commands = make_adb()
    with pytest.raises(ValueError, match="positive finite integer"):
        device.assttyys_swipe(START, END, duration)
    assert commands == []


@pytest.mark.parametrize("touch", ["nemu", "adb"])
@pytest.mark.parametrize("duration", INVALID_DURATIONS)
def test_nemu_assttyys_swipe_rejects_invalid_duration_before_delegation_or_ipc(duration, touch):
    adb = RecordingDevice()
    device = make_nemu(touch, adb)
    with pytest.raises(ValueError, match="positive finite integer"):
        device.assttyys_swipe(START, END, duration)
    assert adb.timed == adb.swipes == adb.events == []
    assert device.ipc.accesses == []


@pytest.mark.parametrize("duration", INVALID_DURATIONS)
def test_replay_assttyys_swipe_rejects_invalid_duration_without_input_or_advance(duration):
    frame = np.zeros((2, 2, 3), dtype=np.uint8)
    device = ReplayDevice([frame.copy() for _ in range(3)], advance_on_input=True)
    with pytest.raises(ValueError, match="positive finite integer"):
        device.assttyys_swipe(START, END, duration)
    assert device.inputs == []
    assert device.index == 0
