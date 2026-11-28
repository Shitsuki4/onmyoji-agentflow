"""Offline explicit-seed contracts; no device, shell, network, or upstream execution."""
from __future__ import annotations

import logging
import math
import subprocess
from dataclasses import replace

import pytest

from helpers import blank
from test_handler_runner import MillisecondClock, SyntheticFrames, compiled
from test_handlers import case, handler
from onmyoji_agentflow import app as app_module
from onmyoji_agentflow.device import base as base_module
from onmyoji_agentflow.device import humanize as humanize_module
from onmyoji_agentflow.device.adb import AdbDevice
from onmyoji_agentflow.device.base import Controller, Device
from onmyoji_agentflow.device.humanize import HumanizeConfig, resolve_assttyys_seed
from onmyoji_agentflow.workflow.engine import Runner


SEED = " \tTARGET_SEED_PRIVATE\n"
PROVENANCE = "TARGET_PROVENANCE_PRIVATE"
LEGACY = "TARGET_SERIAL_PRIVATE"
RECT = (100, 200, 140, 260)
END_RECT = (600, 300, 680, 420)


def forbidden(*_args, **_kwargs):
    raise AssertionError("seed validation must not query a device/shell or reach sampling")


@pytest.fixture(autouse=True)
def no_device_or_shell_queries(monkeypatch):
    monkeypatch.setattr(app_module, "open_device", forbidden)
    monkeypatch.setattr(AdbDevice, "_run", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)


class RecordingDevice(Device):
    def __init__(self):
        self.events = []

    def screenshot(self):
        raise AssertionError("seed unit tests must not request a device screenshot")

    def tap(self, x, y, press_ms=40):
        self.events.append(("tap", x, y, press_ms))

    def swipe(self, p1, p2, duration_ms=400):
        self.events.append(("swipe", p1, p2, duration_ms))

    def assttyys_press(self, x, y, press_ms):
        self.events.append(("assttyys_press", x, y, press_ms))

    def assttyys_swipe(self, p1, p2, duration_ms):
        self.events.append(("assttyys_swipe", p1, p2, duration_ms))

    def back(self):
        self.events.append(("back",))


class FakeConfig(dict):
    def __init__(self, instances, style):
        super().__init__(humanize={"style": style, "base_sleep_ms": 30, "random_sleep_ms": 100})
        self.instances = instances

    def instance(self, name):
        return self.instances[name]


def make_app(instances, style="assttyys"):
    app = object.__new__(app_module.App)
    app.cfg = FakeConfig(instances, style)
    devices = {name: RecordingDevice() for name in instances}
    app.device = devices.__getitem__
    return app, devices


def source_config(**overrides):
    values = dict(style="assttyys", device_id=LEGACY, base_sleep_ms=30, random_sleep_ms=100,
                  assttyys_seed=SEED, assttyys_seed_source="source_android_id",
                  assttyys_seed_provenance=PROVENANCE, assttyys_seed_strict=True)
    values.update(overrides)
    return HumanizeConfig(**values)


def invoke(controller, operation):
    if operation == "click":
        return controller.click(RECT, delay_ms=345, press_hint=50)
    return controller.swipe(RECT, END_RECT, delay_ms=345, duration_ms=(137, 137))


def assert_redacted(*values):
    rendered = "\n".join(str(value) for value in values)
    for marker in ("TARGET_SEED_PRIVATE", "TARGET_PROVENANCE_PRIVATE", "TARGET_SERIAL_PRIVATE"):
        assert marker not in rendered


@pytest.fixture
def means(monkeypatch):
    seen = {"hashes": [], "biases": [], "delays": []}
    original_hash = humanize_module.str_hash_to_num

    def capture_hash(seed, start, end):
        value = original_hash(seed, start, end)
        seen["hashes"].append((seed, start, end, value))
        return value

    def capture_point(_region, bias, _influence):
        seen["biases"].append(bias)
        return bias

    def capture_delay(bounds, mean):
        seen["delays"].append((bounds, mean))
        return float(math.floor(mean))

    monkeypatch.setattr(humanize_module, "str_hash_to_num", capture_hash)
    monkeypatch.setattr(humanize_module, "get_region_bias_rnd2", capture_point)
    monkeypatch.setattr(humanize_module, "get_normal_random", capture_delay)
    return seen


@pytest.mark.parametrize("operation", ["click", "swipe"])
def test_oas_ignores_strict_seed_metadata_without_query_or_leak(operation, monkeypatch, caplog):
    cfg = source_config(style="oas", assttyys_seed_source=SEED)
    device = RecordingDevice()
    controller = Controller(device, cfg, sleep=lambda _: None)
    monkeypatch.setattr(base_module, "resolve_assttyys_seed", forbidden)
    monkeypatch.setattr(humanize_module, "resolve_assttyys_seed", forbidden)
    with caplog.at_level(logging.INFO, logger="onmyoji_agentflow"):
        invoke(controller, operation)
    assert [event[0] for event in device.events] == ["tap" if operation == "click" else "swipe"]
    assert len(controller.ops) == 1
    assert "assttyys seed" not in caplog.text
    assert_redacted(repr(cfg), repr(controller.ops), caplog.text)


@pytest.mark.parametrize("settings", [
    pytest.param({"assttyys_seed": None, "assttyys_seed_source": None,
                  "assttyys_seed_provenance": None}, id="strict-missing-seed"),
    pytest.param({"assttyys_seed_source": "custom"}, id="strict-custom"),
    pytest.param({"assttyys_seed_source": SEED}, id="invalid-source"),
    pytest.param({"assttyys_seed_provenance": " \t\n"}, id="blank-provenance"),
])
@pytest.mark.parametrize("runtime_switch", [False, True])
def test_back_seed_gate_precedes_ops_backend_and_delay(
        settings, runtime_switch, monkeypatch, caplog):
    cfg = source_config(style="oas" if runtime_switch else "assttyys", **settings)
    device = RecordingDevice()
    sleeps = []
    controller = Controller(device, cfg, sleep=sleeps.append)
    if runtime_switch:
        # An OAS back remains valid with the same strict/invalid metadata.
        with caplog.at_level(logging.INFO, logger="onmyoji_agentflow"):
            controller.back(delay_ms=345)
        assert device.events == [("back",)]
        assert controller.ops == [{"op": "back", "observe": False}]
        assert len(sleeps) == 1 and 0.375 <= sleeps[0] <= 0.475
        assert "assttyys seed" not in caplog.text
        device.events.clear()
        controller.ops.clear()
        sleeps.clear()
        # Match Runner's runtime replace semantics without changing the original.
        controller.hcfg = replace(cfg, style="assttyys")
    monkeypatch.setattr(base_module, "after_delay_ms", forbidden)
    with pytest.raises(ValueError) as caught:
        controller.back(delay_ms=345)
    assert device.events == controller.ops == sleeps == []
    assert controller._warned == set()
    assert_redacted(repr(cfg), str(caught.value), repr(caught.value), caplog.text)
    if runtime_switch:
        controller.hcfg = cfg
        assert controller.hcfg.style == "oas"


def test_default_app_keeps_legacy_seed_and_records_unknown_fallback(means, caplog):
    app, devices = make_app({"TARGET": {"serial": LEGACY, "mumu_id": 0}})
    controller = app.controller("TARGET")
    sleeps = []
    controller.sleep = sleeps.append
    with caplog.at_level(logging.INFO, logger="onmyoji_agentflow"):
        invoke(controller, "click")
        invoke(controller, "swipe")
    assert controller.hcfg.device_id == LEGACY
    assert resolve_assttyys_seed(controller.hcfg) == (LEGACY, "unknown")
    assert len(means["hashes"]) == 4
    assert all(call[0] == LEGACY for call in means["hashes"])
    assert [event[0] for event in devices["TARGET"].events] == ["assttyys_press", "assttyys_swipe"]
    assert devices["TARGET"].events[1][-1] == 137
    assert len(sleeps) == len(controller.ops) == 2
    assert caplog.text.count("source=unknown") == 1
    assert "legacy device_id/serial fallback" in caplog.text
    assert "not authenticated" in caplog.text
    assert_redacted(repr(controller.hcfg), repr(controller.ops), caplog.text)


def test_mumu_only_instance_keeps_historical_string_fallback(caplog):
    app, _devices = make_app({"TARGET": {"mumu_id": 0}})
    controller = app.controller("TARGET")
    controller.sleep = lambda _: None
    with caplog.at_level(logging.INFO, logger="onmyoji_agentflow"):
        invoke(controller, "click")
    assert controller.hcfg.device_id == "0"
    assert resolve_assttyys_seed(controller.hcfg) == ("0", "unknown")
    assert "source=unknown" in caplog.text


def test_source_seed_is_raw_per_instance_and_means_do_not_depend_on_serial(means, caplog):
    explicit = dict(assttyys_seed=SEED, assttyys_seed_source="source_android_id",
                    assttyys_seed_provenance=PROVENANCE, assttyys_seed_strict=True)
    app, devices = make_app({
        "TARGET_LEFT": {"serial": LEGACY, "mumu_id": 0, **explicit},
        "TARGET_RIGHT": {"serial": "TARGET_OTHER_SERIAL_PRIVATE", "mumu_id": 1, **explicit},
    })
    controllers = []
    with caplog.at_level(logging.INFO, logger="onmyoji_agentflow"):
        for name in ("TARGET_LEFT", "TARGET_RIGHT"):
            controller = app.controller(name)
            controller.sleep = lambda _: None
            controllers.append(controller)
            invoke(controller, "click")
            invoke(controller, "swipe")
    assert controllers[0].hcfg.device_id != controllers[1].hcfg.device_id
    assert len(means["hashes"]) == 8
    assert all(call[0] == SEED for call in means["hashes"])
    assert len(means["biases"]) == 2 and means["biases"][0] == means["biases"][1]
    assert len(means["delays"]) == 4 and means["delays"][:2] == means["delays"][2:]
    for controller in controllers:
        assert controller.hcfg.assttyys_seed == SEED
        assert controller.hcfg.assttyys_seed_provenance == PROVENANCE
        assert controller.hcfg.assttyys_seed_strict is True
        assert resolve_assttyys_seed(controller.hcfg) == (SEED, "source_android_id")
        assert_redacted(repr(controller.hcfg), repr(controller.ops), caplog.text)
    for device in devices.values():
        assert [event[0] for event in device.events] == ["assttyys_press", "assttyys_swipe"]
        assert device.events[1][-1] == 137
    assert "source=source_android_id" in caplog.text
    assert "user supplied, not authenticated" in caplog.text


def test_custom_seed_is_used_but_never_upgraded_to_source(means, caplog):
    cfg = source_config(assttyys_seed_source="custom", assttyys_seed_provenance=None,
                        assttyys_seed_strict=False)
    controller = Controller(RecordingDevice(), cfg, sleep=lambda _: None)
    with caplog.at_level(logging.INFO, logger="onmyoji_agentflow"):
        invoke(controller, "click")
        invoke(controller, "swipe")
    assert resolve_assttyys_seed(cfg) == (SEED, "custom")
    assert len(means["hashes"]) == 4 and all(call[0] == SEED for call in means["hashes"])
    assert "source=custom" in caplog.text and "source=source_android_id" not in caplog.text
    assert "not authenticated" in caplog.text
    assert_redacted(repr(cfg), repr(controller.ops), caplog.text)


INVALID_SETTINGS = [
    pytest.param({"assttyys_seed": None, "assttyys_seed_source": None,
                  "assttyys_seed_provenance": None}, id="strict-missing-seed"),
    pytest.param({"assttyys_seed_source": "custom"}, id="strict-custom"),
    pytest.param({"assttyys_seed": True}, id="bool-seed"),
    pytest.param({"assttyys_seed": 1}, id="numeric-seed"),
    pytest.param({"assttyys_seed": ""}, id="empty-seed"),
    pytest.param({"assttyys_seed": " \t\n"}, id="blank-seed"),
    pytest.param({"assttyys_seed_source": None}, id="missing-source"),
    pytest.param({"assttyys_seed_source": True}, id="bool-source"),
    pytest.param({"assttyys_seed_source": SEED}, id="invalid-private-source"),
    pytest.param({"assttyys_seed_provenance": None}, id="missing-provenance"),
    pytest.param({"assttyys_seed_provenance": True}, id="bool-provenance"),
    pytest.param({"assttyys_seed_provenance": " \t\n"}, id="blank-provenance"),
    pytest.param({"assttyys_seed_strict": 1}, id="numeric-strict"),
    pytest.param({"assttyys_seed_strict": "false"}, id="string-strict"),
    pytest.param({"assttyys_seed": False, "assttyys_seed_strict": False}, id="invalid-nonstrict-seed"),
    pytest.param({"assttyys_seed": None, "assttyys_seed_strict": False}, id="metadata-without-seed"),
    pytest.param({"assttyys_seed": None, "assttyys_seed_source": None,
                  "assttyys_seed_provenance": None, "assttyys_seed_strict": False,
                  "device_id": True}, id="invalid-legacy-fallback"),
]


@pytest.mark.parametrize("settings", INVALID_SETTINGS)
@pytest.mark.parametrize("operation", ["click", "swipe"])
@pytest.mark.parametrize("observe", [False, True])
def test_invalid_seed_contract_fails_before_sampling_ops_input_or_sleep(
        settings, operation, observe, monkeypatch, caplog):
    cfg = source_config(**settings)
    device = RecordingDevice()
    sleeps = []
    controller = Controller(device, cfg, observe=observe, sleep=sleeps.append)
    for name in ("pick_point", "press_ms", "swipe_points", "after_delay_ms"):
        monkeypatch.setattr(base_module, name, forbidden)
    with pytest.raises(ValueError) as caught:
        invoke(controller, operation)
    assert controller.ops == device.events == sleeps == []
    assert controller._warned == set()
    assert_redacted(repr(cfg), str(caught.value), repr(caught.value), caplog.text)


@pytest.mark.parametrize("field,value", [("assttyys_seed", True), ("assttyys_seed_strict", "false")])
def test_app_forwards_invalid_types_without_str_or_bool_coercion(field, value, monkeypatch):
    instance = dict(serial=LEGACY, assttyys_seed=SEED, assttyys_seed_source="source_android_id",
                    assttyys_seed_provenance=PROVENANCE, assttyys_seed_strict=True)
    instance[field] = value
    app, devices = make_app({"TARGET": instance})
    controller = app.controller("TARGET")
    controller.sleep = forbidden
    monkeypatch.setattr(base_module, "pick_point", forbidden)
    assert getattr(controller.hcfg, field) is value
    with pytest.raises(ValueError):
        invoke(controller, "click")
    assert controller.ops == devices["TARGET"].events == []


def test_strict_is_rechecked_after_legacy_warning_has_already_been_recorded(monkeypatch):
    cfg = HumanizeConfig(style="assttyys", device_id=LEGACY)
    device = RecordingDevice()
    controller = Controller(device, cfg, sleep=lambda _: None)
    invoke(controller, "click")
    before_ops, before_events = list(controller.ops), list(device.events)
    cfg.assttyys_seed_strict = True
    monkeypatch.setattr(base_module, "pick_point", forbidden)
    with pytest.raises(ValueError, match="strict assttyys"):
        invoke(controller, "click")
    assert controller.ops == before_ops and device.events == before_events


@pytest.mark.parametrize("operation", ["click", "swipe"])
@pytest.mark.parametrize("seed_kind", ["missing", "custom", "source_android_id"])
def test_real_runner_handler_switch_gates_inputs_and_restores_original_config(
        tmp_path, operation, seed_kind, monkeypatch, caplog):
    action = ({"click": list(RECT), "delay": 0} if operation == "click" else
              {"swipe": {"from": list(RECT), "to": list(END_RECT)},
               "duration_ms": [137, 137], "delay": 0})
    definition = handler(1, [case("seed_guard", actions=[action, {"inc": "done"}])],
                         variables={"done": 0})
    workflow = compiled(tmp_path, [definition])
    if seed_kind == "missing":
        original = HumanizeConfig(style="oas", device_id=LEGACY, assttyys_seed_strict=True)
    else:
        original = source_config(style="oas", assttyys_seed_source=seed_kind)
    if seed_kind != "source_android_id":
        for name in ("pick_point", "press_ms", "swipe_points", "after_delay_ms"):
            monkeypatch.setattr(base_module, name, forbidden)
    clock, replay = MillisecondClock(), SyntheticFrames([blank()])
    controller = Controller(replay, original, sleep=clock.sleep)
    during = []

    def capture_config(_state, _action, _variables):
        during.append(controller.hcfg)

    with caplog.at_level(logging.INFO, logger="onmyoji_agentflow"):
        result = Runner(workflow, controller, clock=clock, before_input=capture_config,
                        max_actions=3, max_seconds=5).run()
    assert len(during) == 1 and during[0].style == "assttyys"
    assert during[0].assttyys_seed_strict is True
    assert during[0].assttyys_seed == original.assttyys_seed
    assert during[0].assttyys_seed_source == original.assttyys_seed_source
    assert during[0].assttyys_seed_provenance == original.assttyys_seed_provenance
    assert controller.hcfg is original and original.style == "oas"
    if seed_kind == "source_android_id":
        assert result.status == "success", result.summary()
        assert len(controller.ops) == len(replay.inputs) == 1
        assert replay.inputs[0][0] == ("tap" if operation == "click" else "swipe")
    else:
        assert result.status == "failed" and result.failure_kind == "workflow_error"
        assert "strict assttyys" in result.reason
        assert controller.ops == replay.inputs == []
    assert_redacted(repr(original), repr(during), result.reason, repr(result.evidence),
                    repr(controller.ops), caplog.text)
