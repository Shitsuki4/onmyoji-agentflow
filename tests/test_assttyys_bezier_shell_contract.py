"""Offline opt-in Bezier-Shell metadata/wait contracts, not curve or device tests."""
from __future__ import annotations

import copy

import pytest

from helpers import blank
from onmyoji_agentflow import source_swipe as source_module
from onmyoji_agentflow.device import base as base_module
from onmyoji_agentflow.device import humanize as humanize_module
from onmyoji_agentflow.device.base import Controller, Device
from onmyoji_agentflow.device.humanize import HumanizeConfig
from onmyoji_agentflow.errors import WorkflowError
from onmyoji_agentflow.workflow.engine import Runner
from onmyoji_agentflow.workflow.schema import load_workflow, validate_action


START_RECT, END_RECT = [100, 200, 140, 260], [600, 300, 680, 420]
START, END, DURATION = (120, 240), (640, 360), 137
UNSET = object()


def forbidden(*_args, **_kwargs):
    raise AssertionError("unexpected sampler, legacy wait, or fallback")


def metadata(**updates):
    value = {"helper": "regionBezierSwipe", "tap_type": 2,
             "common_base_sleep_ms": 31, "common_random_sleep_ms": 23}
    value.update(updates)
    return value


def swipe_action(source=UNSET, duration=(DURATION, DURATION)):
    action = {"swipe": {"from": START_RECT[:], "to": END_RECT[:]},
              "duration_ms": list(duration) if isinstance(duration, tuple) else duration,
              "delay": 901}
    if source is not UNSET:
        action["assttyys_source"] = copy.deepcopy(source)
    return action


def workflow(action, path="inline"):
    action = copy.deepcopy(action)
    resources, condition = {}, {"expr": "True"}
    if path == "resource":
        resources["TARGET_SWIPE"] = {"type": "swipe", **action["swipe"]}
        action["swipe"] = "TARGET_SWIPE"
    elif path == "from_found":
        resources["TARGET_ANCHOR"] = {"type": "find_colors"}
        condition = {"find": "TARGET_ANCHOR"}
        action["swipe"] = {"from_found": [0, 0, 40, 60], "to": END_RECT[:]}
        action["recheck"] = True
    return load_workflow({"format": 1, "name": "source_shell_contract", "loop_delay_ms": 0,
                          "inline_resources": resources,
                          "states": [{"id": "once", "when": condition,
                                      "do": [action, {"stop": "done"}]}]})


class Clock:
    def __init__(self):
        self.ms = 0

    def __call__(self):
        return self.ms / 1000

    def sleep(self, seconds):
        self.ms += round(seconds * 1000)


class RecordingDevice(Device):
    def __init__(self):
        self.inputs = []
        self.error = None

    def screenshot(self):
        return blank()

    def tap(self, x, y, press_ms=40):
        raise AssertionError("swipe must never fall back to tap")

    def swipe(self, p1, p2, duration_ms=400):
        self.inputs.append(("swipe", p1, p2, duration_ms))

    def assttyys_swipe(self, p1, p2, duration_ms):
        self.inputs.append(("assttyys_swipe", p1, p2, duration_ms))
        if self.error is not None:
            raise self.error


@pytest.fixture
def samples(monkeypatch):
    calls = []

    def sample(start, end, cfg):
        calls.append((list(start), list(end), cfg.swipe_duration_ms))
        return START, END, DURATION

    def sample_source(start, end, duration):
        calls.append((list(start), list(end), tuple(duration)))
        return START, END, DURATION

    monkeypatch.setattr(base_module, "swipe_points", sample)
    monkeypatch.setattr(base_module, "sample_bezier_shell", sample_source)
    return calls


@pytest.mark.parametrize("start_rect,end_rect,duration,random_sleep,values", [
    (START_RECT, END_RECT, [130, 150], 23, [130, 100, 200, 600, 300, 0]),
    (START_RECT, END_RECT, [130, 150], 23, [150, 140, 260, 680, 420, 23]),
    ([100, 200, 100, 200], [600, 300, 600, 300], [137, 137], 0,
     [137, 100, 200, 600, 300, 0]),
])
def test_real_source_sampler_draw_order_inclusive_bounds_and_post_backend_jitter(
        start_rect, end_rect, duration, random_sleep, values, monkeypatch):
    # Deliberately do not request the samples fixture: exercise the real new helper.
    device, sleeps, draws = RecordingDevice(), [], []
    controller = Controller(device, HumanizeConfig(style="assttyys"), sleep=sleeps.append)
    expected_start, expected_end = tuple(values[1:3]), tuple(values[3:5])
    expected_input = ("assttyys_swipe", expected_start, expected_end, values[0])
    expected_bounds = [tuple(duration), (start_rect[0], start_rect[2]),
                       (start_rect[1], start_rect[3]), (end_rect[0], end_rect[2]),
                       (end_rect[1], end_rect[3]), (0, random_sleep)]

    def draw(lo, hi):
        index = len(draws)
        assert index < len(expected_bounds) and (lo, hi) == expected_bounds[index]
        if index < 5:
            assert device.inputs == controller.ops == sleeps == []
        else:
            assert device.inputs == [expected_input] and len(controller.ops) == 1
            assert sleeps == []
        assert lo <= values[index] <= hi
        draws.append((lo, hi))
        return values[index]

    monkeypatch.setattr(source_module, "randint", draw)
    monkeypatch.setattr(base_module, "swipe_points", forbidden)
    monkeypatch.setattr(base_module, "after_delay_ms", forbidden)
    result = controller.swipe(start_rect, end_rect, delay_ms=901, duration_ms=duration,
                              assttyys_source=metadata(common_random_sleep_ms=random_sleep))
    assert result == (expected_start, expected_end)
    assert draws == expected_bounds and device.inputs == [expected_input]
    expected_wait = values[0] + 200 + values[5]
    assert sleeps == [expected_wait / 1000]
    assert controller.ops[0]["duration_ms"] == values[0]
    assert controller.ops[0]["assttyys_source"]["post_wait_ms"] == expected_wait


@pytest.mark.parametrize("source,duration,start_rect,end_rect", [
    (metadata(tap_type=0), [137, 137], START_RECT, END_RECT),
    (metadata(), [0, 137], START_RECT, END_RECT),
    (metadata(), [137, 137], START_RECT, [600, 300, 1280, 420]),
])
def test_invalid_validation_consumes_no_rng_with_real_source_helper_available(
        source, duration, start_rect, end_rect, monkeypatch):
    device, sleeps, draws = RecordingDevice(), [], []
    controller = Controller(device, HumanizeConfig(style="assttyys"), sleep=sleeps.append)

    def unexpected_draw(lo, hi):
        draws.append((lo, hi))
        raise AssertionError("invalid metadata, duration or endpoint must fail before any RNG draw")

    monkeypatch.setattr(source_module, "randint", unexpected_draw)
    monkeypatch.setattr(base_module, "swipe_points", forbidden)
    with pytest.raises(ValueError):
        controller.swipe(start_rect, end_rect, duration_ms=duration, assttyys_source=source)
    assert draws == device.inputs == controller.ops == sleeps == []


@pytest.mark.parametrize("path", ["inline", "resource", "from_found"])
@pytest.mark.parametrize("arguments,effective_random,effective_base", [
    ({}, 23, 31),
    ({"base_sleep_ms": 0, "random_sleep_ms": 0}, 23, 31),
    ({"base_sleep_ms": 999, "random_sleep_ms": 7}, 7, 999),
    ({"base_sleep_ms": 0, "random_sleep_ms": 0,
      "common_base_sleep_ms": 0, "common_random_sleep_ms": 0}, 0, 0),
])
def test_real_runner_preserves_opt_in_metadata_and_uses_only_shell_post_wait(
        path, arguments, effective_random, effective_base, samples, monkeypatch):
    source = metadata(**arguments)
    wf = workflow(swipe_action(source), path)
    assert wf.states[0]["do"][0]["assttyys_source"] == source
    device, clock, draws = RecordingDevice(), Clock(), []
    cfg = HumanizeConfig(style="assttyys", base_sleep_ms=50_000, random_sleep_ms=50_000)
    controller = Controller(device, cfg, sleep=clock.sleep)
    seen = []

    def draw(lo, hi):
        # This draw must occur after exactly one successful duration-preserving input.
        assert device.inputs == [("assttyys_swipe", START, END, DURATION)]
        draws.append((lo, hi))
        return hi

    monkeypatch.setattr(source_module, "randint", draw)
    monkeypatch.setattr(base_module, "after_delay_ms", forbidden)
    runner = Runner(wf, controller, clock=clock, max_actions=2, max_seconds=5,
                    before_input=lambda _state, action, _vars: seen.append(copy.deepcopy(action)))
    if path == "from_found":
        # Stub only recognition; the real Runner still does recheck, prepare, and dispatch.
        def found(_condition, _image):
            runner._found = (100, 200)
            return True
        monkeypatch.setattr(runner, "_match", found)
    result = runner.run()
    assert result.status == "success", result.summary()
    assert seen[0]["assttyys_source"] == source
    assert samples == [(START_RECT, END_RECT, (DURATION, DURATION))]
    assert draws == [(0, effective_random)]
    assert clock.ms == DURATION + 200 + effective_random
    assert controller.hcfg is cfg
    op = controller.ops[0]
    assert op["from"] == list(START) and op["to"] == list(END) and op["duration_ms"] == DURATION
    assert op["assttyys_source"] == {
        "requested": source, "actual_shape": "straight",
        "effective_base_sleep_ms": effective_base, "effective_random_sleep_ms": effective_random,
        "post_wait_policy": "duration+200+uniform_int", "post_wait_ms": clock.ms,
    }
    # Evidence owns a snapshot rather than an alias of the mutable workflow request.
    wf.states[0]["do"][0]["assttyys_source"]["base_sleep_ms"] = 12345
    assert op["assttyys_source"]["requested"] == source


@pytest.mark.parametrize("source,duration", [
    (None, [137, 137]), ({}, [137, 137]),
    (metadata(tap_type=0), [137, 137]), (metadata(tap_type=1), [137, 137]),
    (metadata(tap_type=3), [137, 137]), (metadata(tap_type=True), [137, 137]),
    (metadata(tap_type="2"), [137, 137]), (metadata(helper="regionSwipe"), [137, 137]),
    (metadata(random_sleep_ms=-1), [137, 137]), (metadata(random_sleep_ms=True), [137, 137]),
    (metadata(random_sleep_ms=1.0), [137, 137]), (metadata(base_sleep_ms=None), [137, 137]),
    (metadata(common_random_sleep_ms=float("inf")), [137, 137]),
    (metadata(common_base_sleep_ms=source_module.MAX_SOURCE_MS + 1), [137, 137]),
    (metadata(extra_field=0), [137, 137]),
    (metadata(), None), (metadata(), []), (metadata(), [0, 137]),
    (metadata(), [True, 137]), (metadata(), [1.0, 137]), (metadata(), [200, 137]),
    (metadata(), [137, float("nan")]),
    (metadata(), [137, source_module.MAX_SOURCE_MS]),
])
def test_schema_and_direct_controller_reject_invalid_contract_before_any_sampling_or_ops(
        source, duration, monkeypatch):
    with pytest.raises(WorkflowError):
        workflow(swipe_action(source, duration))
    device, sleeps = RecordingDevice(), []
    controller = Controller(device, HumanizeConfig(style="assttyys"), sleep=sleeps.append)
    monkeypatch.setattr(base_module, "swipe_points", forbidden)
    monkeypatch.setattr(base_module, "sample_bezier_shell", forbidden)
    monkeypatch.setattr(base_module, "after_delay_ms", forbidden)
    monkeypatch.setattr(source_module, "randint", forbidden)
    with pytest.raises(ValueError):
        controller.swipe(START_RECT, END_RECT, duration_ms=duration, assttyys_source=source)
    assert controller.ops == device.inputs == sleeps == []


def test_schema_rejects_missing_branch_or_common_parameters_and_metadata_on_other_action():
    for missing in ("helper", "tap_type", "common_base_sleep_ms", "common_random_sleep_ms"):
        source = metadata()
        del source[missing]
        with pytest.raises(WorkflowError):
            workflow(swipe_action(source))
    with pytest.raises(WorkflowError):
        validate_action({"back": True, "assttyys_source": metadata(), "duration_ms": [137, 137]},
                        {}, set(), "test")


@pytest.mark.parametrize("tap_type", [None, 0, 1, 3])
def test_real_runner_revalidates_missing_or_unsupported_runtime_branch_zero_input(tap_type, monkeypatch):
    wf = workflow(swipe_action(metadata()))
    request = wf.states[0]["do"][0]["assttyys_source"]
    if tap_type is None:
        del request["tap_type"]
    else:
        request["tap_type"] = tap_type
    device, clock = RecordingDevice(), Clock()
    controller = Controller(device, HumanizeConfig(style="assttyys"), sleep=clock.sleep)
    monkeypatch.setattr(base_module, "swipe_points", forbidden)
    monkeypatch.setattr(base_module, "sample_bezier_shell", forbidden)
    monkeypatch.setattr(source_module, "randint", forbidden)
    result = Runner(wf, controller, clock=clock, max_actions=2, max_seconds=5).run()
    assert result.status == "failed" and result.failure_kind == "workflow_error"
    assert device.inputs == controller.ops == [] and clock.ms == 0


def test_real_runner_style_mismatch_rejects_opt_in_before_sampling(monkeypatch):
    device, clock = RecordingDevice(), Clock()
    controller = Controller(device, HumanizeConfig(style="oas"), sleep=clock.sleep)
    monkeypatch.setattr(base_module, "swipe_points", forbidden)
    monkeypatch.setattr(base_module, "sample_bezier_shell", forbidden)
    result = Runner(workflow(swipe_action(metadata())), controller, clock=clock,
                    max_actions=2, max_seconds=5).run()
    assert result.status == "failed" and "requires assttyys style" in result.reason
    assert device.inputs == controller.ops == [] and clock.ms == 0


@pytest.mark.parametrize("rect", [[True, 0, 10, 10], [0.5, 0, 10, 10], [-1, 0, 10, 10],
                                  [30, 0, 10, 10], [0, 0, 1280, 10], [0, 0, 10, 720]])
def test_opt_in_endpoint_bounds_checked_before_sampling(rect, monkeypatch):
    device, sleeps = RecordingDevice(), []
    controller = Controller(device, HumanizeConfig(style="assttyys"), sleep=sleeps.append)
    monkeypatch.setattr(base_module, "swipe_points", forbidden)
    monkeypatch.setattr(base_module, "sample_bezier_shell", forbidden)
    with pytest.raises(ValueError):
        controller.swipe(rect, END_RECT, duration_ms=(137, 137), assttyys_source=metadata())
    assert device.inputs == controller.ops == sleeps == []


@pytest.mark.parametrize("observe", [False, True])
def test_existing_seed_strict_gate_remains_before_opt_in_sampling(observe, monkeypatch):
    device, sleeps = RecordingDevice(), []
    cfg = HumanizeConfig(style="assttyys", assttyys_seed_strict=True)
    controller = Controller(device, cfg, observe=observe, sleep=sleeps.append)
    monkeypatch.setattr(base_module, "swipe_points", forbidden)
    monkeypatch.setattr(base_module, "sample_bezier_shell", forbidden)
    with pytest.raises(ValueError, match="strict assttyys"):
        controller.swipe(START_RECT, END_RECT, duration_ms=(137, 137), assttyys_source=metadata())
    assert device.inputs == controller.ops == sleeps == []


def test_backend_error_preserves_original_error_without_wait_draw_sleep_retry_or_fallback(samples, monkeypatch):
    device, sleeps = RecordingDevice(), []
    device.error = InterruptedError("synthetic Shell failure")
    controller = Controller(device, HumanizeConfig(style="assttyys"), sleep=sleeps.append)
    monkeypatch.setattr(source_module, "randint", forbidden)
    with pytest.raises(InterruptedError) as caught:
        controller.swipe(START_RECT, END_RECT, duration_ms=(137, 137), assttyys_source=metadata())
    assert caught.value is device.error
    assert device.inputs == [("assttyys_swipe", START, END, DURATION)] and sleeps == []
    assert "post_wait_ms" not in controller.ops[0]["assttyys_source"]


def test_observe_is_zero_input_but_keeps_explicit_wait_evidence(samples, monkeypatch):
    device, sleeps = RecordingDevice(), []
    controller = Controller(device, HumanizeConfig(style="assttyys"), observe=True, sleep=sleeps.append)
    monkeypatch.setattr(source_module, "randint", lambda lo, hi: 0)
    controller.swipe(START_RECT, END_RECT, duration_ms=(137, 137), assttyys_source=metadata())
    assert device.inputs == [] and sleeps == [0.337]
    assert controller.ops[0]["observe"] is True
    assert controller.ops[0]["assttyys_source"]["post_wait_ms"] == 337


@pytest.mark.parametrize("style", ["oas", "assttyys"])
def test_real_runner_legacy_action_keeps_dispatch_wait_and_exact_old_ops(style, samples, monkeypatch):
    device, clock, delays = RecordingDevice(), Clock(), []
    controller = Controller(device, HumanizeConfig(style=style), sleep=clock.sleep)
    def delay(cfg, hint):
        delays.append((cfg.style, hint))
        return 73
    monkeypatch.setattr(base_module, "after_delay_ms", delay)
    monkeypatch.setattr(source_module, "randint", forbidden)
    result = Runner(workflow(swipe_action()), controller, clock=clock,
                    max_actions=2, max_seconds=5).run()
    assert result.status == "success", result.summary()
    assert device.inputs == [("swipe" if style == "oas" else "assttyys_swipe", START, END, DURATION)]
    assert delays == [(style, 901)] and clock.ms == 73
    assert controller.ops == [{"op": "swipe", "from": list(START), "to": list(END),
                               "duration_ms": DURATION, "observe": False}]


def test_ordinary_assttyys_swipe_still_uses_normal_biased_delay(samples, monkeypatch):
    device, sleeps, normal = RecordingDevice(), [], []
    cfg = HumanizeConfig(style="assttyys", device_id="TARGET", base_sleep_ms=13, random_sleep_ms=40)
    def normal_sample(bounds, mean):
        normal.append((bounds, mean))
        return 933
    monkeypatch.setattr(humanize_module, "get_normal_random", normal_sample)
    monkeypatch.setattr(source_module, "randint", forbidden)
    controller = Controller(device, cfg, sleep=sleeps.append)
    controller.swipe(START_RECT, END_RECT, delay_ms=901, duration_ms=(137, 137))
    assert normal == [((914, 954), humanize_module.str_hash_to_num("TARGET", 914, 954))]
    assert sleeps == [0.933] and "assttyys_source" not in controller.ops[0]
