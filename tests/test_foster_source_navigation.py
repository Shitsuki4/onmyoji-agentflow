"""Two finite production compiler leaves, not a navigation-loop/device replay.

OAS stays inert. Real-source conversion verifies the compiler; small synthetic
frames exercise the existing Runner, matcher, Controller and ADB primitive.
"""
from __future__ import annotations

import ast
import copy
import importlib.util
import inspect
import math
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from helpers import FakeClock
from onmyoji_agentflow.convert import oas_kekkai_utilize as kekkai
from onmyoji_agentflow.convert.oas import convert_task
from onmyoji_agentflow.device import adb as adb_module
from onmyoji_agentflow.device.adb import AdbDevice
from onmyoji_agentflow.device.base import Controller
from onmyoji_agentflow.device.humanize import HumanizeConfig
from onmyoji_agentflow.vision import template as matching
from onmyoji_agentflow.workflow.engine import Runner
from onmyoji_agentflow.workflow.schema import load_workflow
from onmyoji_agentflow.yamlio import dump_yaml
from test_navigation_family import converted, inert_source
from test_oas_source_click import lower_samples, no_common_sampling  # noqa: F401


FLAG = "oas_source_foster_navigation"
IMAGE = {"backend": "adb", "target": "rule_image"}
LEAVES = ("ku_enter_growth", "ku_friend_list_open")
ENTER = "KekkaiUtilize::I_U_ENTER_REALM"
FRIEND_VETO = {"not": {"res": ENTER}}


def state(raw, name):
    return next(item for item in raw["states"] if item["id"] == name)


@pytest.fixture(scope="module")
def fragments(inert_source, converted):
    stage, folder = converted
    for namespace in ("KekkaiUtilize", kekkai.GROWTH_ASSETS):
        relative = namespace.replace("Component_", "Component/", 1)
        convert_task(inert_source / "tasks" / relative, folder, namespace)
    return SimpleNamespace(stage=stage, folder=folder,
        plain=kekkai.compile_kekkai_foster_check(inert_source, folder),
        source=kekkai.compile_kekkai_foster_check(inert_source, folder, oas_source_foster_navigation=True))


@pytest.fixture(scope="module")
def frozen():
    root = os.environ.get("OAF_FOSTER_NAV_BASELINE_ROOT")
    if not root:
        pytest.skip("set OAF_FOSTER_NAV_BASELINE_ROOT to frozen G for old-default equivalence")
    path = Path(root) / "src/onmyoji_agentflow/convert/oas_kekkai_utilize.py"
    assert path.is_file(), f"frozen converter missing: {path}"
    name = "onmyoji_agentflow.convert._frozen_foster_navigation"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        # Trusted frozen converter only. Never import/execute the OAS source root.
        spec.loader.exec_module(module)
        for function in (module.compile_kekkai_foster_check, module.compile_kekkai_occupied_candidate):
            assert FLAG not in inspect.signature(function).parameters, "baseline is not frozen pre-overlay G"
        yield module
    finally:
        sys.modules.pop(name, None)


@pytest.fixture(scope="module")
def frozen_j():
    root = os.environ.get("OAF_FRIEND_VETO_BASELINE_ROOT")
    if not root:
        pytest.skip("set OAF_FRIEND_VETO_BASELINE_ROOT to frozen J for friend-veto equivalence")
    path = Path(root) / "src/onmyoji_agentflow/convert/oas_kekkai_utilize.py"
    assert path.is_file(), f"frozen J converter missing: {path}"
    assert path.resolve() != Path(kekkai.__file__).resolve(), "J must not be the modified review worktree"
    name = "onmyoji_agentflow.convert._frozen_friend_veto_baseline"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        # Trusted frozen J converter only; U remains text/AST/image data.
        spec.loader.exec_module(module)
        for function in (module.compile_kekkai_foster_check, module.compile_kekkai_occupied_candidate):
            assert inspect.signature(function).parameters[FLAG].default is False
        yield module
    finally:
        sys.modules.pop(name, None)


@pytest.mark.parametrize("entry,kwargs", [
    ("compile_kekkai_foster_check", {}),
    ("compile_kekkai_occupied_candidate", {}),
    ("compile_kekkai_occupied_candidate", {"scan_friends": True, "retry_empty_friends": True,
                                           "inspect_friend_realm": True, "oas_source_foster_enter": True}),
])
def test_default_raw_yaml_bytes_equal_frozen_g(inert_source, fragments, frozen, entry, kwargs):
    old = getattr(frozen, entry)(inert_source, fragments.folder, **kwargs)
    current = getattr(kekkai, entry)
    omitted = current(inert_source, fragments.folder, **kwargs)
    explicit = current(inert_source, fragments.folder, oas_source_foster_navigation=False, **kwargs)
    assert dump_yaml(omitted).encode("utf-8") == dump_yaml(old).encode("utf-8")
    assert dump_yaml(explicit).encode("utf-8") == dump_yaml(old).encode("utf-8")
    assert FLAG not in omitted["oas_kekkai_foster_contract"]


@pytest.mark.parametrize("entry,kwargs", [
    ("compile_kekkai_foster_check", {}),
    ("compile_kekkai_occupied_candidate", {}),
    ("compile_kekkai_occupied_candidate", {"scan_friends": True}),
    ("compile_kekkai_occupied_candidate", {"scan_friends": True, "retry_empty_friends": True,
                                           "inspect_friend_realm": True, "oas_source_foster_enter": True}),
    ("compile_kekkai_occupied_candidate", {"scan_friends": True, "retry_empty_friends": True,
                                           "inspect_friend_realm": True, "place_friend_unit": True,
                                           "oas_source_foster_enter": True}),
])
def test_complete_output_differs_from_frozen_j_only_by_opt_in_friend_veto(
        inert_source, fragments, frozen_j, entry, kwargs):
    current = getattr(kekkai, entry)
    baseline = getattr(frozen_j, entry)
    old_default = baseline(inert_source, fragments.folder, **kwargs)
    for options in ({}, {FLAG: False}):
        actual = current(inert_source, fragments.folder, **kwargs, **options)
        assert dump_yaml(actual).encode("utf-8") == dump_yaml(old_default).encode("utf-8")
    old_source = baseline(inert_source, fragments.folder, **kwargs, **{FLAG: True})
    actual = current(inert_source, fragments.folder, **kwargs, **{FLAG: True})
    expected = copy.deepcopy(old_source)
    state(expected, "ku_friend_list_open")["when"]["all"].insert(3, copy.deepcopy(FRIEND_VETO))
    assert actual == expected
    assert dump_yaml(actual).encode("utf-8") == dump_yaml(expected).encode("utf-8")
    # In retry compositions, the old retry veto and bookkeeping remain intact.
    assert state(actual, "ku_friend_list_open")["do"] == state(old_source, "ku_friend_list_open")["do"]


def test_all_unrelated_owner_definitions_and_pins_are_ast_identical_to_g(frozen):
    allowed = {"compile_kekkai_foster_check", "compile_kekkai_occupied_candidate", "_bind_foster_navigation_source"}

    def untouched(path):
        tree = ast.parse(Path(path).read_text(encoding="utf-8-sig"))
        tree.body = [node for node in tree.body if getattr(node, "name", None) not in allowed]
        return ast.dump(tree, include_attributes=False)

    assert untouched(kekkai.__file__) == untouched(frozen.__file__)


def test_every_owner_definition_except_navigation_binder_is_ast_identical_to_j(frozen_j):
    def untouched(path):
        tree = ast.parse(Path(path).read_text(encoding="utf-8-sig"))
        tree.body = [node for node in tree.body
                     if getattr(node, "name", None) != "_bind_foster_navigation_source"]
        return ast.dump(tree, include_attributes=False)

    assert untouched(kekkai.__file__) == untouched(frozen_j.__file__)


@pytest.mark.parametrize("composed", [False, True])
def test_only_two_actions_target_options_and_friend_veto_change(inert_source, fragments, composed):
    if composed:
        kwargs = {"scan_friends": True, "retry_empty_friends": True, "inspect_friend_realm": True,
                  "oas_source_foster_enter": True}
        before = kekkai.compile_kekkai_occupied_candidate(inert_source, fragments.folder, **kwargs)
        after = kekkai.compile_kekkai_occupied_candidate(
            inert_source, fragments.folder, oas_source_foster_navigation=True, **kwargs)
    else:
        before, after = fragments.plain, fragments.source
    restored = copy.deepcopy(after)
    contract = restored["oas_kekkai_foster_contract"].pop(FLAG)
    assert contract["source_pins"] == kekkai.EXPECTED_FOSTER_ENTER_SOURCE_SHA256
    assert not contract["repeat_intervals_bound"] and not contract["original_task_complete"]
    assert [leaf["source_repeat_interval_seconds"] for leaf in contract["leaves"]] == [1, 2]
    assert contract["remaining"] and contract["business_delay_ms"] == 0
    for name in LEAVES:
        old, new = state(before, name), state(restored, name)
        assert new["do"][0] == {"click_found": True, "use_match_size": True,
                                 "recheck": True, "delay": 0, "oas_source": IMAGE}
        assert new["when"]["all"][:2] == old["when"]["all"][:2]
        if name == "ku_enter_growth":
            assert new["when"]["all"][2] == {
                "res": "KekkaiUtilize::I_SHI_GROWN", "scale_range": [0.5, 1.2, 0.1]}
        else:
            assert new["when"]["all"][2] == {
                "res": "KekkaiUtilize::I_UTILIZE_ADD", "threshold": math.nextafter(.8, math.inf)}
            assert new["when"]["all"].pop(3) == FRIEND_VETO
        new["do"][0] = copy.deepcopy(old["do"][0])
        new["when"]["all"][2] = copy.deepcopy(old["when"]["all"][2])
    assert restored == before  # also protects every retry/identity/veto/placement/ENTER field
    load_workflow(after, [fragments.stage / "resources"])
    if composed:
        assert after["oas_kekkai_candidate_contract"]["oas_source_foster_enter"] == before[
            "oas_kekkai_candidate_contract"]["oas_source_foster_enter"]
        selector = state(after, "ku_friend_list_ready")["do"][0]["select_foster"]
        assert selector["enter_realm"]["oas_source"] == IMAGE
        assert selector["exhausted_var"] == "ku_foster_exhausted"
        opening = state(after, "ku_friend_list_open")
        assert opening["when"]["all"][-1] == {"not": {"res": "KekkaiUtilize::I_U_ENTER_REALM"}}
        assert opening["do"][1] == state(before, "ku_friend_list_open")["do"][1]


@pytest.mark.parametrize("kwargs", [{}, {FLAG: False}])
def test_default_candidate_calls_old_fragment_signature(inert_source, fragments, monkeypatch, kwargs):
    calls = []

    def old_signature(source, resources, *, calibrations=None):
        calls.append((source, resources, calibrations))
        return copy.deepcopy(fragments.plain)

    monkeypatch.setattr(kekkai, "compile_kekkai_foster_check", old_signature)
    kekkai.compile_kekkai_occupied_candidate(inert_source, fragments.folder, **kwargs)
    assert calls == [(inert_source, fragments.folder, None)]


@pytest.mark.parametrize("entry", ["compile_kekkai_foster_check", "compile_kekkai_occupied_candidate"])
@pytest.mark.parametrize("value", [0, 1, "true", None, []])
def test_opt_in_is_a_strict_bool_before_source_reads(tmp_path, entry, value):
    with pytest.raises(ValueError, match="oas_source_foster_navigation must be a strict bool"):
        getattr(kekkai, entry)(tmp_path, tmp_path, oas_source_foster_navigation=value)


@pytest.mark.parametrize("change", ["missing", "duplicate", "guard", "action", "initial"])
def test_drift_in_either_leaf_rejects_before_either_is_mutated(inert_source, fragments, change):
    raw = copy.deepcopy(fragments.plain)
    friend = state(raw, "ku_friend_list_open")
    if change == "missing":
        raw["states"].remove(friend)
    elif change == "duplicate":
        raw["states"].append(copy.deepcopy(friend))
    elif change == "guard":
        friend["when"]["all"].pop(1)
    elif change == "action":
        friend["do"][0]["delay"] = 1500
    else:
        raw["vars"]["ku_seconds"] = -1.0
    before = copy.deepcopy(raw)
    with pytest.raises(ValueError, match="binding structure mismatch"):
        kekkai._bind_foster_navigation_source(raw, inert_source, fragments.folder)
    assert raw == before


def test_changed_generated_target_is_not_accepted_or_repaired(inert_source, fragments, monkeypatch):
    loader = kekkai.load_yaml

    def changed(path):
        document = loader(path)
        if Path(path).name == "KekkaiUtilize.yaml":
            document["resources"]["I_UTILIZE_ADD"]["roi"][0] += 1
        return document

    raw = copy.deepcopy(fragments.plain)
    before = copy.deepcopy(raw)
    monkeypatch.setattr(kekkai, "load_yaml", changed)
    with pytest.raises(ValueError, match="generated resource identity mismatch"):
        kekkai._bind_foster_navigation_source(raw, inert_source, fragments.folder)
    assert raw == before


def test_wrong_converted_target_bytes_reject_before_pair_mutation(inert_source, fragments, monkeypatch):
    document = kekkai.load_yaml(fragments.folder / "KekkaiUtilize.yaml")["resources"]
    target = (fragments.folder / document["I_UTILIZE_ADD"]["file"]).resolve()
    read_bytes = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda path: b"wrong-template" if path.resolve() == target else read_bytes(path))
    raw = copy.deepcopy(fragments.plain)
    before = copy.deepcopy(raw)
    with pytest.raises(ValueError, match="source/converted image identity mismatch"):
        kekkai._bind_foster_navigation_source(raw, inert_source, fragments.folder)
    assert raw == before


def test_unrepresentable_ordinary_roi_returns_a_specific_blocker(inert_source, fragments, monkeypatch):
    load_image = matching.load_image
    document = kekkai.load_yaml(fragments.folder / "KekkaiUtilize.yaml")["resources"]
    target = (fragments.folder / document["I_UTILIZE_ADD"]["file"]).resolve()
    monkeypatch.setattr(matching, "load_image", lambda path: np.zeros((200, 200, 3), np.uint8)
                        if Path(path).resolve() == target else load_image(path))
    raw = copy.deepcopy(fragments.plain)
    before = copy.deepcopy(raw)
    with pytest.raises(ValueError, match="blocker: exact source ROI/template cannot be represented"):
        kekkai._bind_foster_navigation_source(raw, inert_source, fragments.folder)
    assert raw == before


def test_existing_approved_pin_gate_covers_base_task_without_running_it(inert_source, tmp_path):
    for relative in {**kekkai.PINS, **kekkai.EXPECTED_FOSTER_ENTER_SOURCE_SHA256}:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((inert_source / relative).read_bytes())
    target = tmp_path / "tasks/base_task.py"
    sentinel = tmp_path / "source-executed"
    target.write_text(target.read_text(encoding="utf-8-sig") +
                      f"\nfrom pathlib import Path\nPath({str(sentinel)!r}).touch()\n", encoding="utf-8")
    with pytest.raises(ValueError, match="source fingerprint mismatch: tasks/base_task.py"):
        kekkai.compile_kekkai_foster_check(tmp_path, tmp_path, oas_source_foster_navigation=True)
    assert not sentinel.exists()


@pytest.fixture
def leaf_case(tmp_path, fragments, monkeypatch):
    def build(name, *, changed=None, omit_friend_veto=False):
        compiled = state(fragments.source, name)
        target = copy.deepcopy(compiled["when"]["all"][2])
        extra_guards = copy.deepcopy(compiled["when"]["all"][3:])
        if omit_friend_veto:
            # Test-only ablation: remove just the new guard from an independent copy.
            assert name == "ku_friend_list_open" and extra_guards == [FRIEND_VETO]
            extra_guards.pop(0)
        alias = target["res"]
        rng = np.random.default_rng(901)
        patches = {key: rng.integers(20, 230, size=shape, dtype=np.uint8) for key, shape in (
            (alias, (30, 40, 3)), ("OWNER", (11, 13, 3)), ("VETO", (13, 17, 3)),
            (ENTER, (17, 19, 3)))}
        resources = {}
        for key, patch in patches.items():
            path = tmp_path / ("TARGET.png" if key == alias else key.rsplit("::", 1)[-1] + ".png")
            assert cv2.imwrite(str(path), patch)
            resources[key] = {"type": "image", "path": str(path), "threshold": .999,
                              "roi": [300, 180, 800, 450] if key == alias else [0, 0, 180, 100]}
        resources[alias].update(threshold=.6 if name == "ku_enter_growth" else .8,
                                front=[1, 2, 999, 999])  # never a legal fresh click box
        frames = []
        fresh_size = (20, 15) if name == "ku_enter_growth" else (40, 30)
        for index in (0, 1):
            frame = np.full((720, 1280, 3), 240, dtype=np.uint8)
            if not (index == 1 and changed == "owner"):
                frame[20:31, 20:33] = patches["OWNER"]
            if index == 1 and changed == "veto":
                frame[40:53, 60:77] = patches["VETO"]
            if index == 1 and changed == "enter_realm":
                frame[60:77, 100:119] = patches[ENTER]
            if not (index == 1 and changed == "target"):
                patch = cv2.resize(patches[alias], fresh_size) if index else patches[alias]
                x, y = (880, 380) if index else (400, 270)
                h, w = patch.shape[:2]
                frame[y:y + h, x:x + w] = patch
            frames.append(frame)
        commands, legacy, screens, waits, backend_waits = [], [], [], [], []
        device = object.__new__(AdbDevice)

        def screenshot():
            assert len(screens) < 2, "unexpected loop/retry beyond the single leaf"
            screens.append(len(screens) + 1)
            return frames[len(screens) - 1].copy()

        device.screenshot = screenshot
        device._run = lambda command, *args, **kwargs: commands.append(list(command)) or ""
        device.tap = lambda *args, **kwargs: legacy.append((args, kwargs))
        monkeypatch.setattr(adb_module.time, "time", lambda: 0.0)
        monkeypatch.setattr(adb_module.time, "sleep", backend_waits.append)
        controller = Controller(device, HumanizeConfig(style="oas", base_sleep_ms=37, random_sleep_ms=61), sleep=waits.append)
        raw = {"format": 1, "name": "single-foster-navigation-leaf", "resources": [],
               "inline_resources": resources, "vars": {"phase": "ready"}, "loop_delay_ms": 0,
               "states": [{"id": name, "when": {"all": [
                   {"expr": "phase == 'ready'"}, {"res": "OWNER"}, {"not": {"res": "VETO"}},
                   target, *extra_guards]},
                   "do": [copy.deepcopy(compiled["do"][0]), {"stop": "single synthetic leaf finished"}]}]}
        runner = Runner(load_workflow(raw), controller, clock=FakeClock(.01), max_seconds=2)
        return SimpleNamespace(runner=runner, controller=controller, commands=commands, legacy=legacy,
                               screens=screens, waits=waits, backend_waits=backend_waits, size=fresh_size,
                               frames=frames, target=target, extra_guards=extra_guards)
    return build


@pytest.mark.parametrize("name", LEAVES)
def test_existing_primitive_uses_full_fresh_runtime_box_and_relative_axes(
        leaf_case, no_common_sampling, lower_samples, name):
    case = leaf_case(name)
    result = case.runner.run()
    width, height = case.size
    assert result.status == "success", result.summary()
    assert result.actions == 1 and case.screens == [1, 2]
    assert case.commands == [["shell", "input", "tap", 880, 380]] and case.legacy == []
    assert lower_samples == [(0, width, 3), (0, height, 3)]
    assert case.controller.ops == [{
        "op": "click", "oas_source": IMAGE, "rect": [880, 380, 880 + width, 380 + height],
        "point": [880, 380], "command_kind": "input tap", "duration_encoded": False,
        "business_delay_ms": 0, "observe": False}]
    assert case.waits == [] and case.backend_waits == [.05]
    # For growth the final winner is 0.5x, outside the old 0.8..1.2 range.
    if name == "ku_enter_growth":
        assert case.size == (20, 15)


@pytest.mark.parametrize("name,changed", [
    ("ku_enter_growth", "target"), ("ku_friend_list_open", "target"),
    ("ku_friend_list_open", "owner"), ("ku_friend_list_open", "veto"),
])
def test_lost_fresh_target_or_identity_veto_produces_zero_input(
        leaf_case, no_common_sampling, lower_samples, name, changed):
    case = leaf_case(name, changed=changed)
    result = case.runner.run()
    assert result.status == "failed" and result.failure_kind == "recognition", result.summary()
    assert result.actions == 0 and case.screens == [1, 2]
    assert case.commands == case.legacy == case.controller.ops == lower_samples == []
    assert case.waits == case.backend_waits == []


@pytest.mark.parametrize("omit_veto", [False, True], ids=["guarded-zero-input", "ablation-background-click"])
def test_friend_enter_veto_is_necessary_when_fresh_owner_and_add_still_match(
        leaf_case, fragments, no_common_sampling, lower_samples, omit_veto):
    original = copy.deepcopy(state(fragments.source, "ku_friend_list_open"))
    assert original["when"]["all"][3:] == [FRIEND_VETO]
    case = leaf_case("ku_friend_list_open", changed="enter_realm", omit_friend_veto=omit_veto)
    assert case.extra_guards == ([] if omit_veto else [FRIEND_VETO])
    # Real matching, identical seeded frames in both cases; no invented match bools.
    assert not case.runner._match({"res": ENTER}, case.frames[0])
    for condition in ({"res": "OWNER"}, case.target, {"res": ENTER}):
        assert case.runner._match(condition, case.frames[1])
    assert not case.runner._match({"res": "VETO"}, case.frames[1])
    result = case.runner.run()
    assert case.screens == [1, 2] and case.legacy == []
    if omit_veto:
        # Counterfactual only: without this guard the unchanged background ADD is clickable.
        assert result.status == "success" and result.actions == 1, result.summary()
        assert case.commands == [["shell", "input", "tap", 880, 380]]
        assert lower_samples == [(0, 40, 3), (0, 30, 3)]
        assert case.controller.ops == [{
            "op": "click", "oas_source": IMAGE, "rect": [880, 380, 920, 410],
            "point": [880, 380], "command_kind": "input tap", "duration_encoded": False,
            "business_delay_ms": 0, "observe": False}]
        assert case.waits == [] and case.backend_waits == [.05]
    else:
        assert result.status == "failed" and result.failure_kind == "recognition", result.summary()
        assert result.actions == 0
        assert case.commands == case.controller.ops == lower_samples == []
        assert case.waits == case.backend_waits == []
    assert state(fragments.source, "ku_friend_list_open") == original


@pytest.mark.parametrize("name,threshold", [("ku_enter_growth", .6), ("ku_friend_list_open", .8)])
def test_source_strict_threshold_is_exact_not_an_epsilon_heuristic(fragments, monkeypatch, name, threshold):
    condition = state(fragments.source, name)["when"]["all"][2]
    patch = np.random.default_rng(913).integers(20, 230, (30, 40, 3), dtype=np.uint8)
    frame = np.full((120, 120, 3), 240, dtype=np.uint8)
    for score in (threshold, math.nextafter(threshold, math.inf)):
        monkeypatch.setattr(matching, "_best_match", lambda *_args, score=score, **_kwargs: (score, (1, 1)))
        result = matching.match_template(frame, patch, [0, 0, 120, 120],
            condition.get("threshold", threshold),
            method="Multi-scale template matching" if "scale_range" in condition else "Template matching",
            **({"scale_range": condition["scale_range"]} if "scale_range" in condition else {}))
        assert result[0] == (score > threshold)
