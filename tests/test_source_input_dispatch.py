"""Offline tests for isolated duration-preserving assttyys input dispatch."""
from __future__ import annotations

import numpy as np
import pytest

from onmyoji_agentflow.device import base as base_module
from onmyoji_agentflow.device import adb as adb_module
from onmyoji_agentflow.device.adb import AdbDevice
from onmyoji_agentflow.device.base import Controller, Device
from onmyoji_agentflow.device._oas.nemu_ipc import NemuIpc
from onmyoji_agentflow.device.humanize import HumanizeConfig
from onmyoji_agentflow.device.nemu import NemuDevice
from onmyoji_agentflow.device.replay import ReplayDevice


NOOP = lambda _seconds: None


class RecordingDevice(Device):
    def __init__(self):
        self.taps = []
        self.timed = []
        self.events = []

    def screenshot(self):
        return np.zeros((720, 1280, 3), dtype=np.uint8)

    def tap(self, x, y, press_ms=40):
        self.events.append("tap")
        self.taps.append((x, y, press_ms))

    def assttyys_press(self, x, y, press_ms):
        self.events.append("timed")
        self.timed.append((x, y, press_ms))

    def swipe(self, p1, p2, duration_ms=400):
        self.events.append("swipe")


class UnsupportedDevice(Device):
    def __init__(self):
        self.taps = []

    def screenshot(self):
        return np.zeros((720, 1280, 3), dtype=np.uint8)

    def tap(self, x, y, press_ms=40):
        self.taps.append((x, y, press_ms))

    def swipe(self, p1, p2, duration_ms=400):
        pass


class FailingTimedDevice(RecordingDevice):
    def assttyys_press(self, x, y, press_ms):
        self.events.append("timed")
        self.timed.append((x, y, press_ms))
        raise RuntimeError("synthetic backend failure")


def test_controller_dispatches_only_assttyys_to_timed_capability(monkeypatch):
    monkeypatch.setattr(base_module, "press_ms", lambda _cfg, _hint=None: 60)

    oas = RecordingDevice()
    oas_controller = Controller(oas, HumanizeConfig(style="oas"), sleep=lambda _: oas.events.append("sleep"))
    oas_controller.click((10, 20, 30, 40), delay_ms=0)
    assert oas.taps and not oas.timed
    assert oas.events == ["tap", "sleep"]

    assttyys = RecordingDevice()
    assttyys_controller = Controller(assttyys, HumanizeConfig(style="assttyys"),
                                      sleep=lambda _: assttyys.events.append("sleep"))
    assttyys_controller.click((10, 20, 30, 40), delay_ms=0, press_hint=50)
    x, y = assttyys_controller.ops[0]["point"]
    assert assttyys.timed == [(x, y, 60)] and not assttyys.taps
    assert assttyys.events == ["timed", "sleep"]
    assert assttyys_controller.ops[0]["press_ms"] == 60


def test_controller_assttyys_scales_coordinates_after_full_hd_screenshot(monkeypatch):
    monkeypatch.setattr(base_module, "pick_point", lambda _rect, _cfg: (320, 180))
    monkeypatch.setattr(base_module, "press_ms", lambda _cfg, _hint=None: 80)
    device = RecordingDevice()
    monkeypatch.setattr(device, "screenshot", lambda: np.zeros((1080, 1920, 3), dtype=np.uint8))
    controller = Controller(device, HumanizeConfig(style="assttyys"), sleep=NOOP)

    assert controller.screenshot().shape == (720, 1280, 3)
    assert controller.raw_size == (1920, 1080)
    assert controller.click((300, 160, 340, 200), delay_ms=0, press_hint=80) == (320, 180)
    assert device.timed == [(480, 270, 80)]
    assert device.taps == []
    assert device.events == ["timed"]
    assert controller.ops[0]["point"] == [320, 180]
    assert controller.ops[0]["press_ms"] == 80


def test_observe_assttyys_is_zero_input_and_keeps_operation_record():
    device = RecordingDevice()
    controller = Controller(device, HumanizeConfig(style="assttyys"), observe=True, sleep=NOOP)
    controller.click((10, 20, 30, 40), delay_ms=0)
    assert not device.taps and not device.timed
    assert len(controller.ops) == 1 and controller.ops[0]["observe"] is True


def test_unsupported_timed_backend_fails_closed_without_untimed_fallback():
    device = UnsupportedDevice()
    controller = Controller(device, HumanizeConfig(style="assttyys"), sleep=NOOP)
    with pytest.raises(NotImplementedError, match="duration-preserving"):
        controller.click((10, 20, 30, 40), delay_ms=0)
    assert device.taps == []


def test_backend_failure_has_no_second_input_attempt(monkeypatch):
    monkeypatch.setattr(base_module, "press_ms", lambda _cfg, _hint=None: 60)
    device = FailingTimedDevice()
    controller = Controller(device, HumanizeConfig(style="assttyys"), sleep=NOOP)
    with pytest.raises(RuntimeError, match="synthetic backend failure"):
        controller.click((10, 20, 30, 40), delay_ms=0)
    assert len(device.timed) == 1


@pytest.mark.parametrize("duration", [10, 50, 60, 80, 100, 150])
def test_adb_timed_press_always_uses_exact_same_point_swipe(duration):
    device = object.__new__(AdbDevice)
    commands = []
    device._run = lambda command, binary=False, timeout=None: commands.append(command)
    device.assttyys_press(12, 34, duration)
    assert commands == [["shell", "input", "swipe", 12, 34, 12, 34, duration]]


def test_existing_adb_tap_threshold_is_unchanged(monkeypatch):
    device = object.__new__(AdbDevice)
    commands = []
    device._run = lambda command, binary=False, timeout=None: commands.append(command)
    monkeypatch.setattr(adb_module.time, "sleep", lambda _seconds: None)
    device.tap(12, 34, 80)
    device.tap(12, 34, 100)
    assert commands == [
        ["shell", "input", "tap", 12, 34],
        ["shell", "input", "swipe", 12, 34, 12, 34, 100],
    ]


@pytest.mark.parametrize("duration", [0, -1, 1.0, float("nan"), float("inf"), True, None])
def test_adb_timed_press_rejects_nonpositive_noninteger_or_nonfinite(duration):
    device = object.__new__(AdbDevice)
    commands = []
    device._run = lambda command, binary=False, timeout=None: commands.append(command)
    with pytest.raises(ValueError, match="positive finite integer"):
        device.assttyys_press(12, 34, duration)
    assert commands == []


class FakePrimitive:
    def __init__(self, events):
        self.events = events
        self.down_error = None
        self.release_error = None

    def down(self, x, y):
        self.events.append(("down", x, y))
        if self.down_error is not None:
            raise self.down_error

    def up(self):
        self.events.append(("up",))
        if self.release_error is not None:
            raise self.release_error


class FakeIpc:
    def __init__(self):
        self.clicks = []
        self.long_clicks = []
        self.events = []
        self.primitive = FakePrimitive(self.events)
        self.primitive_reads = 0
        self.sleeps = []
        self.hold_error = None
        self.pause_error = None

    @property
    def nemu_ipc(self):
        self.primitive_reads += 1
        return self.primitive

    def sleep(self, seconds):
        self.events.append(("sleep", seconds))
        self.sleeps.append(seconds)
        if len(self.sleeps) == 1 and self.hold_error is not None:
            raise self.hold_error
        if len(self.sleeps) == 2 and self.pause_error is not None:
            raise self.pause_error

    def click_nemu_ipc(self, x, y):
        self.clicks.append((x, y))

    def long_click_nemu_ipc(self, x, y, duration=1.0):
        self.long_clicks.append((x, y, duration))
        # Exercise the actual legacy wrapper with fake primitives and no sleeps.
        NemuIpc.long_click_nemu_ipc(self, x, y, duration)


@pytest.fixture
def nemu_device():
    device = object.__new__(NemuDevice)
    device.touch, device.adb, device.ipc = "nemu", RecordingDevice(), FakeIpc()
    return device


@pytest.mark.parametrize("duration", [0, -1, 1.0, float("nan"), True],
                         ids=["zero", "negative", "float", "nan", "bool"])
def test_nemu_invalid_timed_press_has_zero_primitive_access_and_zero_input(duration, nemu_device):
    device = nemu_device
    with pytest.raises(ValueError, match="positive finite integer"):
        device.assttyys_press(12, 34, duration)
    assert device.ipc.primitive_reads == 0
    assert device.ipc.events == device.ipc.sleeps == []
    assert device.ipc.long_clicks == device.ipc.clicks == []
    assert device.adb.timed == device.adb.taps == device.adb.events == []


@pytest.mark.parametrize("duration", [10, 50, 60, 80, 100, 150])
def test_nemu_timed_press_preserves_short_duration_without_oas_click(duration, nemu_device):
    device = nemu_device
    device.assttyys_press(12, 34, duration)
    assert device.ipc.events == [
        ("down", 12, 34),
        ("sleep", pytest.approx(duration / 1000)),
        ("up",),
        ("sleep", 0.050),
    ]
    assert device.ipc.primitive_reads == 1
    assert device.ipc.long_clicks == []
    assert device.ipc.clicks == []
    assert device.adb.timed == device.adb.taps == []


@pytest.mark.parametrize("error_type", [RuntimeError, KeyboardInterrupt])
def test_nemu_timed_press_releases_after_down_failure(error_type, nemu_device):
    device = nemu_device
    error = error_type("down may already have dispatched")
    device.ipc.primitive.down_error = error
    with pytest.raises(error_type) as caught:
        device.assttyys_press(12, 34, 60)
    assert caught.value is error
    assert device.ipc.events == [("down", 12, 34), ("up",)]
    assert device.ipc.primitive_reads == 1
    assert device.ipc.long_clicks == device.ipc.clicks == []
    assert device.adb.timed == device.adb.taps == []


@pytest.mark.parametrize("error_type", [InterruptedError, KeyboardInterrupt])
def test_nemu_timed_press_releases_after_hold_failure(error_type, nemu_device):
    device = nemu_device
    error = error_type("hold interrupted")
    device.ipc.hold_error = error
    with pytest.raises(error_type) as caught:
        device.assttyys_press(12, 34, 60)
    assert caught.value is error
    assert device.ipc.events == [("down", 12, 34), ("sleep", 0.060), ("up",)]
    assert device.ipc.primitive_reads == 1
    assert device.ipc.long_clicks == device.ipc.clicks == []
    assert device.adb.timed == device.adb.taps == []


def test_nemu_timed_press_release_failure_is_not_retried(nemu_device):
    device = nemu_device
    error = RuntimeError("release failed")
    device.ipc.primitive.release_error = error
    with pytest.raises(RuntimeError) as caught:
        device.assttyys_press(12, 34, 60)
    assert caught.value is error
    assert device.ipc.events == [("down", 12, 34), ("sleep", 0.060), ("up",)]
    assert device.ipc.primitive_reads == 1
    assert device.ipc.long_clicks == device.ipc.clicks == []
    assert device.adb.timed == device.adb.taps == []


@pytest.mark.parametrize("failure_stage", ["down", "hold"])
def test_nemu_timed_press_preserves_input_error_with_release_error_as_cause(failure_stage, nemu_device):
    device = nemu_device
    input_error = InterruptedError("input failed")
    release_error = RuntimeError("release also failed")
    device.ipc.primitive.release_error = release_error
    expected = [("down", 12, 34)]
    if failure_stage == "down":
        device.ipc.primitive.down_error = input_error
    else:
        device.ipc.hold_error = input_error
        expected.append(("sleep", 0.060))
    with pytest.raises(InterruptedError) as caught:
        device.assttyys_press(12, 34, 60)
    assert caught.value is input_error
    assert caught.value.__cause__ is release_error
    assert device.ipc.events == expected + [("up",)]
    assert device.ipc.primitive_reads == 1
    assert device.ipc.long_clicks == device.ipc.clicks == []
    assert device.adb.timed == device.adb.taps == []


def test_nemu_timed_press_pause_failure_does_not_repeat_release(nemu_device):
    device = nemu_device
    error = InterruptedError("release pause interrupted")
    device.ipc.pause_error = error
    with pytest.raises(InterruptedError) as caught:
        device.assttyys_press(12, 34, 60)
    assert caught.value is error
    assert device.ipc.events == [
        ("down", 12, 34), ("sleep", 0.060), ("up",), ("sleep", 0.050),
    ]
    assert device.ipc.primitive_reads == 1
    assert device.ipc.long_clicks == device.ipc.clicks == []
    assert device.adb.timed == device.adb.taps == []


@pytest.mark.parametrize("duration", [10, 60, 150])
def test_nemu_existing_tap_keeps_oas_short_click_path(duration, nemu_device):
    device = nemu_device
    device.tap(12, 34, duration)
    assert device.ipc.clicks == [(12, 34)]
    assert device.ipc.long_clicks == []
    assert device.ipc.events == []
    assert device.ipc.primitive_reads == 0


@pytest.mark.parametrize("duration", [151, 1000])
def test_nemu_existing_tap_keeps_oas_long_click_path(duration, nemu_device):
    device = nemu_device
    device.tap(12, 34, duration)
    assert device.ipc.long_clicks == [(12, 34, pytest.approx(duration / 1000))]
    assert device.ipc.clicks == []
    assert device.ipc.events == [
        ("down", 12, 34),
        ("sleep", pytest.approx(duration / 1000)),
        ("up",),
        ("sleep", 0.050),
    ]


@pytest.mark.parametrize("duration", [10, 50, 60, 80, 100, 150])
def test_nemu_timed_press_delegates_each_duration_to_adb_channel(duration):
    class FakeAdb:
        def __init__(self):
            self.calls = []

        def assttyys_press(self, x, y, press_ms):
            self.calls.append((x, y, press_ms))

    adb = FakeAdb()
    device = object.__new__(NemuDevice)
    device.touch, device.adb, device.ipc = "adb", adb, FakeIpc()
    device.assttyys_press(12, 34, duration)
    assert adb.calls == [(12, 34, duration)]
    assert device.ipc.long_clicks == device.ipc.clicks == []
    assert device.ipc.events == []
    assert device.ipc.primitive_reads == 0


def test_replay_timed_press_advances_once_and_keeps_input_tuple_shape(monkeypatch):
    monkeypatch.setattr(base_module, "press_ms", lambda _cfg, _hint=None: 80)
    frame = np.zeros((2, 2, 3), dtype=np.uint8)
    device = ReplayDevice([frame, frame.copy()], advance_on_input=True)
    controller = Controller(device, HumanizeConfig(style="assttyys"), sleep=NOOP)
    controller.click((0, 0, 1, 1), delay_ms=0)
    x, y = controller.ops[0]["point"]
    assert device.inputs == [("tap", x, y)]
    assert device.index == 1
    assert controller.ops[0]["press_ms"] == 80
