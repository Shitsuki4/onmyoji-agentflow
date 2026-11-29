"""Isolated overlay checks; inert source reads and synthetic ReplayDevice only.

Reuse the repository's real matching/RNG fixtures and Runner. No U module is
imported or executed. The optional legacy comparison requires an explicit
OAF_LOGIN_RED_CLOSE_BASELINE_ROOT and loads only the three raw-hash-verified
native baseline modules, never upstream source modules.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import os
from pathlib import Path

import numpy as np
import pytest

from helpers import FakeClock, blank
from test_navigation_family import converted, inert_source  # noqa: F401 -- shared pytest fixtures
from test_oas_source_click import (
    IMAGE, LegacyOnly, forbidden, image_case, lower_samples, no_common_sampling,
)  # noqa: F401 -- reuse existing input fixtures, not a runtime reconstruction
from onmyoji_agentflow.convert import navigation_family as family
from onmyoji_agentflow.convert import oas_goto_main as goto_main
from onmyoji_agentflow.convert import oas_pets as pets
from onmyoji_agentflow.convert.oas import convert_task
from onmyoji_agentflow.device.base import Controller
from onmyoji_agentflow.device.replay import ReplayDevice
from onmyoji_agentflow.workflow.engine import Runner
from onmyoji_agentflow.workflow.schema import load_workflow


OPTION = "oas_source_login_red_close"
LOGIN_PREFIX = "binding_login"
LEAF_ID = LOGIN_PREFIX + "_login_red_close"
TARGET = "Restart::I_LOGIN_RED_CLOSE"
INTERVAL = LOGIN_PREFIX + "_interval_Restart_i_login_red_close"
STALL_MS = LOGIN_PREFIX + "_stall_ms"
STALL_CAPTURES = LOGIN_PREFIX + "_stall_captures"
STALL_LONG = LOGIN_PREFIX + "_stall_long"
BASELINE_SHA256 = {
    "navigation_family": "8431ed8755914833ae0aac49fb400f31b1ba37562c1dece44d080acbf21832bb",
    "oas_goto_main": "de80323813fd4b4f719a650189b6c959e0e4ff3c096b1392f19fe20ef3dd4245",
    "oas_pets": "0cbcb8623c3f73a7ebd5d16a4b12f55918aa94c15300985a87e36af18a426d2c",
}


def _leaf(raw, state_id=LEAF_ID):
    found = [state for state in raw["states"] if state["id"] == state_id]
    assert len(found) == 1
    return found[0]


def _source_actions(raw):
    return [(state["id"], index, action["oas_source"])
            for state in raw["states"] for index, action in enumerate(state["do"])
            if "oas_source" in action]


def _without_opt_in(packet, state_id):
    plain = copy.deepcopy(packet)
    raw = plain["workflow"]
    contract = raw["navigation_family_contract"].pop(OPTION)
    assert contract["state_id"] == state_id and contract["action_index"] == 0
    assert contract["opt_in"] is True and contract["oas_source"] == IMAGE
    assert contract["source_pins"] == family.EXPECTED_LOGIN_RED_CLOSE_SOURCE_SHA256
    assert _source_actions(raw) == [(state_id, 0, IMAGE)]
    assert _leaf(raw, state_id)["do"][0].pop("oas_source") == IMAGE
    return plain


@pytest.fixture(scope="module")
def baseline_modules():
    # Optional and explicit: never probe R, the current checkout or another
    # machine-local fallback. Only tests requesting this fixture may skip.
    configured_root = os.environ.get("OAF_LOGIN_RED_CLOSE_BASELINE_ROOT")
    if configured_root is None:
        pytest.skip("optional legacy comparison NOT performed: explicitly set "
                    "OAF_LOGIN_RED_CLOSE_BASELINE_ROOT to a pristine native baseline")
    if not configured_root.strip():
        pytest.fail("OAF_LOGIN_RED_CLOSE_BASELINE_ROOT is configured but empty", pytrace=False)
    root = Path(configured_root)
    paths = {stem: root / "src/onmyoji_agentflow/convert" / (stem + ".py")
             for stem in BASELINE_SHA256}
    missing = [str(path) for path in paths.values() if not path.is_file()]
    if missing:
        pytest.fail("explicit native baseline is missing required files: " + ", ".join(missing), pytrace=False)
    verified_sources = {}
    for stem, path in paths.items():
        source = path.read_bytes()
        assert hashlib.sha256(source).hexdigest() == BASELINE_SHA256[stem], (
            "baseline drift; provide the pristine coordinator baseline: " + str(path))
        verified_sources[stem] = source
    modules = {}
    for stem, path in paths.items():
        spec = importlib.util.spec_from_file_location(
            "onmyoji_agentflow.convert._login_red_close_baseline_" + stem, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        # Execute only the already-verified native bytes in memory. Do not use
        # loader.exec_module(), which can write __pycache__ into the baseline.
        exec(compile(verified_sources[stem], str(path), "exec", dont_inherit=True), module.__dict__)
        modules[stem] = module
    # Preserve the old entry wrappers' reference to the OLD family compiler.
    # Relative imports alone would otherwise accidentally compare new vs new.
    for stem in ("oas_goto_main", "oas_pets"):
        modules[stem].compile_navigation_family = modules["navigation_family"].compile_navigation_family
    return modules


@pytest.fixture(scope="module")
def entry_resources(inert_source, converted):
    stage, folder = converted
    for task, relative in (("Pets", "Pets"), ("Component_Costume", "Component/Costume")):
        convert_task(inert_source / "tasks" / relative, folder, task)
    return stage, folder


@pytest.fixture(scope="module")
def compiled_login(inert_source, converted):
    return family.compile_android_login(inert_source, converted[1], prefix=LOGIN_PREFIX)


@pytest.mark.parametrize("compiler,kwargs", [
    (family.compile_navigation_family, {"battle_config": "missing", "android_login": True}),
    (goto_main.compile_goto_main_candidate, {}),
    (pets.compile_pets_candidate, {}),
])
@pytest.mark.parametrize("value", [None, 0, 1, "true", [], {}, np.bool_(True)])
def test_all_public_entries_reject_non_bool_before_source_io(tmp_path, compiler, kwargs, value):
    with pytest.raises(ValueError, match="oas_source_login_red_close.*strict bool"):
        compiler(tmp_path / "missing-source", tmp_path / "missing-resources", **kwargs, **{OPTION: value})


def test_opt_in_requires_explicit_android_login_before_source_io(tmp_path):
    for kwargs in ({}, {"android_login": False}):
        with pytest.raises(ValueError, match="requires android_login=True"):
            family.compile_navigation_family(tmp_path, tmp_path, battle_config="missing", **kwargs,
                                             **{OPTION: True})


@pytest.mark.parametrize("battle,android,local_defaults", [
    ("task", False, False), ("default", False, False), ("missing", False, False),
    ("task", True, False), ("default", True, False), ("missing", True, False),
    ("default", True, True),
])
def test_default_and_explicit_false_match_pristine_family_output(
        inert_source, converted, baseline_modules, monkeypatch, battle, android, local_defaults):
    kwargs = dict(prefix="binding", battle_config=battle, android_login=android,
                  separate_battle_defaults=local_defaults)
    expected = baseline_modules["navigation_family"].compile_navigation_family(
        inert_source, converted[1], **kwargs)
    monkeypatch.setattr(family, "_check_login_red_close_source", forbidden)
    monkeypatch.setattr(family, "_bind_login_red_close_source", forbidden)
    for option in ({}, {OPTION: False}):
        actual = family.compile_navigation_family(inert_source, converted[1], **kwargs, **option)
        assert actual == expected
        assert OPTION not in actual["workflow"]["navigation_family_contract"]
        assert _source_actions(actual["workflow"]) == []


@pytest.mark.parametrize("battle,local_defaults", [
    ("task", False), ("default", False), ("missing", False), ("default", True),
])
def test_enabled_family_changes_exactly_one_action_and_one_contract(
        inert_source, converted, battle, local_defaults):
    kwargs = dict(prefix="binding", battle_config=battle, android_login=True,
                  separate_battle_defaults=local_defaults)
    plain = family.compile_navigation_family(inert_source, converted[1], **kwargs)
    enabled = family.compile_navigation_family(inert_source, converted[1], **kwargs, **{OPTION: True})
    assert _without_opt_in(enabled, LEAF_ID) == plain
    load_workflow(enabled["workflow"], [converted[0] / "resources"])
    assert enabled["source_obligations"] == plain["source_obligations"]
    assert enabled["unsupported"] == plain["unsupported"]
    assert enabled["complete"] is enabled["original_task_complete"] is False


@pytest.mark.parametrize("stem,function,prefix", [
    ("oas_goto_main", goto_main.compile_goto_main_candidate, "gm_nav"),
    ("oas_pets", pets.compile_pets_candidate, "pet_nav"),
])
def test_entries_forward_flag_preserve_legacy_output_obligations_and_costume(
        inert_source, entry_resources, baseline_modules, monkeypatch, stem, function, prefix):
    folder = entry_resources[1]
    kwargs = {"courtyard_costume": 17}
    legacy = getattr(baseline_modules[stem], function.__name__)(inert_source, folder, **kwargs)
    with monkeypatch.context() as check_default:
        check_default.setattr(family, "_check_login_red_close_source", forbidden)
        for option in ({}, {OPTION: False}):
            actual = function(inert_source, folder, **kwargs, **option)
            assert actual == legacy
            assert OPTION not in actual["workflow"]["navigation_family_contract"]
            assert _source_actions(actual["workflow"]) == []
    enabled = function(inert_source, folder, **kwargs, **{OPTION: True})
    assert _without_opt_in(enabled, prefix + "_login_login_red_close") == legacy
    assert enabled["workflow"]["oas_courtyard_costume_contract"]["configured_costume"] == 17
    assert enabled["source_obligations"] == legacy["source_obligations"]
    assert enabled["complete"] is enabled["original_task_complete"] is False
    if stem == "oas_pets":
        # Do not silently opt in Pets' unrelated fixed-front/1000ms clicks.
        for state in enabled["workflow"]["states"]:
            if state["id"].startswith("pet_") and not state["id"].startswith("pet_nav_"):
                for action in state["do"]:
                    assert "oas_source" not in action
                    if "click" in action:
                        assert action["delay"] == 1000
        feed = _leaf(enabled["workflow"], "pet_feed_once")
        assert feed["do"][0]["attempt_var"] == "pet_feed_attempted"


@pytest.fixture
def pinned_text_copy(inert_source, tmp_path):
    root = tmp_path / "inert-input-chain"
    assert len(family.EXPECTED_LOGIN_RED_CLOSE_SOURCE_SHA256) == 10
    for relative in family.EXPECTED_LOGIN_RED_CLOSE_SOURCE_SHA256:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((inert_source / relative).read_bytes())
    return root


def test_finite_pins_accept_bom_and_universal_newline_normalization(pinned_text_copy):
    family._check_login_red_close_source(pinned_text_copy)
    for relative in family.EXPECTED_LOGIN_RED_CLOSE_SOURCE_SHA256:
        path = pinned_text_copy / relative
        text = path.read_text(encoding="utf-8-sig")
        path.write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))
    family._check_login_red_close_source(pinned_text_copy)


@pytest.mark.parametrize("relative", tuple(family.EXPECTED_LOGIN_RED_CLOSE_SOURCE_SHA256))
def test_each_source_text_pin_rejects_drift_without_executing_it(pinned_text_copy, tmp_path, relative):
    path = pinned_text_copy / relative
    sentinel = tmp_path / "UPSTREAM_WAS_EXECUTED"
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(f"\nfrom pathlib import Path\nPath({str(sentinel)!r}).touch()\n")
    # The public opt-in checks pins before needing a graph or any resources.
    with pytest.raises(ValueError, match="login_red_close source fingerprint mismatch") as error:
        family.compile_navigation_family(pinned_text_copy, tmp_path / "no-resources",
                                         battle_config="missing", android_login=True, **{OPTION: True})
    assert relative in str(error.value)
    assert not sentinel.exists()


def test_missing_source_pin_is_not_silently_accepted(pinned_text_copy):
    relative = "module/device/method/adb.py"
    (pinned_text_copy / relative).unlink()
    with pytest.raises(ValueError, match="login_red_close source unavailable") as error:
        family._check_login_red_close_source(pinned_text_copy)
    assert relative in str(error.value)


# Every mutation targets a property the binder must check BEFORE modifying the
# action, including the final positive target, record order and bool/int drift.
@pytest.mark.parametrize("path,value", [
    (("when", "all", 0, "expr"), f"{LOGIN_PREFIX}_phase == 'harvest'"),
    (("when", "all", 1, "screen_size"), [1920, 1080]),
    (("when", "all", 1, "screen_size", 0), 1280.0),
    (("when", "all", 2, "expr"), f"elapsed_ms - {INTERVAL} >= 600"),
    (("when", "all", 3), {"not": {"res": TARGET}}),
    (("when", "all", 3, "res"), "Restart::I_LOGIN_YELLOW_CLOSE"),
    (("do", 0, "click_found"), 1),
    (("do", 0, "use_match_size"), False),
    (("do", 0, "recheck"), False),
    (("do", 0, "recheck"), 1),
    (("do", 0, "delay"), 600),
    (("do", 0, "delay"), False),
    (("do", 0, "tap_id"), "Restart::I_LOGIN_YELLOW_CLOSE"),
    (("do", 1, "set", INTERVAL), "elapsed_ms + 600"),
    (("do", 2, "set", STALL_MS), "0"),
    (("do", 2, "set", STALL_CAPTURES), "0"),
    (("do", 2, "set", STALL_LONG), True),
    (("do", 2, "set", STALL_LONG), 0),
    (("source", "start_line"), 119),
])
def test_binding_property_drift_rejects_without_mutation(compiled_login, path, value):
    login = copy.deepcopy(compiled_login)
    cursor = _leaf(login)
    for key in path[:-1]:
        cursor = cursor[key]
    cursor[path[-1]] = value
    before = copy.deepcopy(login)
    with pytest.raises(ValueError, match="binding structure mismatch"):
        family._bind_login_red_close_source(login, LOGIN_PREFIX)
    assert login == before


@pytest.mark.parametrize("kind", [
    "missing", "duplicate", "reorder", "extra_positive", "fixed_click", "prebound", "initial_interval", "initial_stall",
])
def test_binding_topology_and_initial_record_drift_reject_without_mutation(compiled_login, kind):
    login = copy.deepcopy(compiled_login)
    state = _leaf(login)
    if kind == "missing":
        login["states"].remove(state)
    elif kind == "duplicate":
        login["states"].append(copy.deepcopy(state))
    elif kind == "reorder":
        state["do"][1], state["do"][2] = state["do"][2], state["do"][1]
    elif kind == "extra_positive":
        state["when"]["all"].append({"res": "Restart::I_LOGIN_YELLOW_CLOSE"})
    elif kind == "fixed_click":
        state["do"][0]["click"] = [800, 0, 1280, 290]
    elif kind == "prebound":
        state["do"][0]["oas_source"] = dict(IMAGE)
    elif kind == "initial_interval":
        login["vars"][INTERVAL] = 0
    elif kind == "initial_stall":
        login["vars"][STALL_LONG] = 0
    before = copy.deepcopy(login)
    with pytest.raises(ValueError, match="binding structure mismatch"):
        family._bind_login_red_close_source(login, LOGIN_PREFIX)
    assert login == before


def test_public_compile_rejects_drifted_login_builder(inert_source, converted, monkeypatch):
    original = family.compile_android_login

    def drifted(*args, **kwargs):
        login = original(*args, **kwargs)
        state_id = kwargs["prefix"] + "_login_red_close"
        _leaf(login, state_id)["do"][0]["delay"] = 600
        return login

    monkeypatch.setattr(family, "compile_android_login", drifted)
    with pytest.raises(ValueError, match="binding structure mismatch"):
        family.compile_navigation_family(inert_source, converted[1], battle_config="missing",
                                         android_login=True, **{OPTION: True})


def _runtime_case(tmp_path, compiled_login):
    login = copy.deepcopy(compiled_login)
    family._bind_login_red_close_source(login, LOGIN_PREFIX)
    leaf = copy.deepcopy(_leaf(login))
    # Reuse the existing nondegenerate 9x7 template and moving-match frames.
    # Only its synthetic resource replaces the asset; the compiled phase,
    # geometry guard, cooldown, recheck, tap_id and reset actions remain intact.
    raw, first, fresh = image_case(tmp_path, leaf["do"][0])
    raw["inline_resources"] = {TARGET: raw["inline_resources"]["mark"]}
    raw["resource_namespaces"] = True
    raw["vars"] = copy.deepcopy(login["vars"])
    raw["vars"].update({LOGIN_PREFIX + "_phase": "login", STALL_MS: -500,
                        STALL_CAPTURES: -3, STALL_LONG: True})
    leaf["do"].append({"stop": "isolated leaf harness completed"})
    raw["states"] = [leaf]
    return raw, first, fresh


def test_real_runner_bound_leaf_uses_fresh_moving_box_and_retains_records(
        tmp_path, compiled_login, lower_samples, no_common_sampling, monkeypatch):
    raw, first, fresh = _runtime_case(tmp_path, compiled_login)
    initial = copy.deepcopy(raw["vars"])
    device, waits = ReplayDevice([first, fresh]), []
    monkeypatch.setattr(device, "tap", forbidden)
    controller = Controller(device, sleep=waits.append)
    runner = Runner(load_workflow(raw), controller, clock=FakeClock())
    reset_steps = []
    do_action = runner._do

    def record_reset(state, action):
        # Delegate once to the real engine. Each _do refreshes elapsed_ms at
        # its action boundary; each set then evaluates one _env snapshot.
        # Read the completed action's values without calling the clock or
        # _action_boundary again, so observation does not advance FakeClock.
        outcome = do_action(state, action)
        if "set" in action:
            reset_steps.append({
                "set": copy.deepcopy(action["set"]),
                "elapsed_ms": runner.vars["elapsed_ms"],
                "values": {key: runner.vars[key]
                           for key in (INTERVAL, STALL_MS, STALL_CAPTURES, STALL_LONG)},
                "screen_captures": runner._screen_captures,
                "recent_taps": list(runner._recent_taps),
            })
        return outcome

    monkeypatch.setattr(runner, "_do", record_reset)
    result = runner.run()
    assert result.status == "success", result.summary()
    assert result.actions == 1
    assert device.inputs == [("oas_click_adb", 700, 300)]
    assert controller.ops[0]["rect"] == [700, 300, 709, 307]
    assert controller.ops[0]["oas_source"] == IMAGE
    assert controller.ops[0]["business_delay_ms"] == 0
    assert lower_samples == [(0, 9, 3), (0, 7, 3)]
    assert waits == []  # 600ms is a cooldown, NOT a business sleep.
    assert list(runner._recent_taps) == [TARGET]
    assert [step["set"] for step in reset_steps] == [
        {INTERVAL: "elapsed_ms"},
        {STALL_MS: "elapsed_ms", STALL_CAPTURES: "screen_captures", STALL_LONG: False},
    ]
    cooldown, stall = reset_steps
    # FakeClock advances 0.5s per call, not per sleep: these are ordered,
    # separate action times, not two names for one atomic timestamp.
    assert 0 <= cooldown["elapsed_ms"] < stall["elapsed_ms"]
    assert cooldown["values"] == {
        INTERVAL: cooldown["elapsed_ms"],
        **{key: initial[key] for key in (STALL_MS, STALL_CAPTURES, STALL_LONG)},
    }
    assert stall["values"] == {
        INTERVAL: cooldown["elapsed_ms"],
        STALL_MS: stall["elapsed_ms"],
        STALL_CAPTURES: stall["screen_captures"],
        STALL_LONG: False,
    }
    # Tap recording precedes both resets; the second reset must not rewrite
    # the cooldown time, and the final variables must retain both snapshots.
    assert cooldown["recent_taps"] == stall["recent_taps"] == [TARGET]
    assert {key: result.variables[key] for key in stall["values"]} == stall["values"]
    assert result.variables[STALL_CAPTURES] == runner._screen_captures
    assert result.variables[STALL_CAPTURES] > -3
    assert result.variables[STALL_LONG] is False


def test_real_runner_disappearing_target_gives_zero_input_and_no_record_reset(
        tmp_path, compiled_login, monkeypatch, no_common_sampling):
    raw, first, _ = _runtime_case(tmp_path, compiled_login)
    initial = copy.deepcopy(raw["vars"])
    monkeypatch.setattr(np.random, "randint", forbidden)
    device = ReplayDevice([first, blank()])
    monkeypatch.setattr(device, "tap", forbidden)
    waits = []
    controller = Controller(device, sleep=waits.append)
    runner = Runner(load_workflow(raw), controller, clock=FakeClock())
    result = runner.run()
    assert result.failure_kind == "recognition", result.summary()
    assert controller.ops == device.inputs == waits == []
    assert result.actions == 0 and list(runner._recent_taps) == []
    for key in (INTERVAL, STALL_MS, STALL_CAPTURES, STALL_LONG):
        assert result.variables[key] == initial[key]


@pytest.mark.parametrize("observe", [False, True])
def test_bound_metadata_never_grants_a_legacy_backend_adb_capability(
        tmp_path, compiled_login, monkeypatch, observe, no_common_sampling):
    raw, _, fresh = _runtime_case(tmp_path, compiled_login)
    action = raw["states"][0]["do"][0]
    device, waits = LegacyOnly(), []
    monkeypatch.setattr(device, "screenshot", lambda: fresh)
    monkeypatch.setattr(device, "tap", forbidden)
    monkeypatch.setattr(np.random, "randint", forbidden)
    controller = Controller(device, observe=observe, sleep=waits.append)
    controller.screenshot()
    with pytest.raises(NotImplementedError, match="explicit OAS ADB click"):
        controller.oas_click([700, 300, 709, 307], action["oas_source"], delay_ms=action["delay"])
    assert controller.device is device
    assert controller.ops == device.inputs == waits == []
