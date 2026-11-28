"""Offline source-literal converter bindings; no upstream import or device execution.

Requires the frozen Bezier-Shell runtime patch plus this converter follow-up.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path

import pytest

from onmyoji_agentflow.convert import assttyys_schemes as schemes_module
from onmyoji_agentflow.convert import team_handlers as team
from onmyoji_agentflow.convert.handlers import UnsupportedHandler
from onmyoji_agentflow.convert.jsliteral import extract_literal_after, find_consts, parse
from onmyoji_agentflow.convert.scheme_lifecycle import bind_named_schemes
from onmyoji_agentflow.workflow.schema import load_workflow
from onmyoji_agentflow.yamlio import dump_yaml
from test_team_handlers import build


FIXTURES = Path(__file__).parent / "fixtures"
EXPECTED = {
    "swipe_快": (14, 200, [200, 400]),
    "swipe_中": (14, 200, [500, 700]),
    "swipe_慢": (14, 200, [800, 1200]),
    "narrow_scroll_shrine": (600, 1000, [1200, 1500]),
}


def packet(fid):
    if fid == 14:
        data = json.loads((FIXTURES / "exploration_handler.json").read_text(encoding="utf-8"))
        text, colors = data["source"], data["resources"]
    else:
        data = json.loads((FIXTURES / "guild_launcher_handlers.json").read_text(encoding="utf-8"))
        text, colors = data["source_600"], data["colors"]
    literal, _ = extract_literal_after(text, r"operator\s*:\s*IFuncOperatorOrigin\[\]\s*=")
    operators = parse(literal, find_consts(text))
    endpoints = ((operators[0]["oper"][1][3:7], operators[0]["oper"][2][3:7]) if fid == 14 else
                 (operators[13]["oper"][1][3:7], operators[13]["oper"][0][3:7]))
    return team.compile_team_handler(text, copy.deepcopy(colors)), endpoints


def compile_packet(fid, *, base=0, jitter=200, mode=2, **options):
    model, endpoints = packet(fid)
    before = copy.deepcopy(model)
    scheme = {"list": [fid], "commonConfig": {
        "afterClickDelayBase": base, "afterClickDelayRandom": jitter}}
    result = team.team_workflow("source_binding", [model], scheme=scheme, source_tap_type=mode, **options)
    assert model == before  # Compiling one owning scheme must not poison cached definitions.
    return result, endpoints


def selected_actions(raw):
    out = []
    for state in raw["states"]:
        for action in state["do"]:
            if "assttyys_source" in action:
                out.append((state, action))
    return out


@pytest.mark.parametrize("fid", [14, 600])
@pytest.mark.parametrize("base,jitter", [(0, 200), (1501, 17), (2001, 0)])
def test_explicit_binding_uses_own_scheme_common_and_source_arguments(fid, base, jitter):
    result, endpoints = compile_packet(fid, base=base, jitter=jitter)
    bound = selected_actions(result["workflow"])
    assert len(bound) == (3 if fid == 14 else 1)
    for state, action in bound:
        case = state["id"].removeprefix("h0_")
        owner, source_base, duration = EXPECTED[case]
        assert owner == fid
        assert action["swipe"] == {"from": endpoints[0], "to": endpoints[1]}
        assert action["duration_ms"] == duration
        assert action["delay"] == source_base  # Not minus common; opt-in runtime ignores caller delay.
        assert action["assttyys_source"] == {
            "helper": "regionBezierSwipe", "tap_type": 2, "base_sleep_ms": source_base,
            "common_base_sleep_ms": base, "common_random_sleep_ms": jitter,
        }
        assert "random_sleep_ms" not in action["assttyys_source"]  # Truly omitted source argument.
    assert result["complete"] is False and result["original_task_complete"] is False
    assert result["workflow"]["team_handler_contract"]["source_complete"] is False
    load_workflow(result["workflow"])


def test_legitimate_common_override_is_copied_from_this_compiled_stage_not_raw_defaults():
    result, _endpoints = compile_packet(14, base=13, jitter=21, common_overrides={
        "afterClickDelayBase": 1900, "afterClickDelayRandom": 37})
    for _state, action in selected_actions(result["workflow"]):
        assert action["assttyys_source"]["common_base_sleep_ms"] == 1900
        assert action["assttyys_source"]["common_random_sleep_ms"] == 37


@pytest.mark.parametrize("fid", [14, 600])
def test_absent_and_none_mode_preserve_legacy_bytes_delay_gate_and_all_actions(fid):
    definition, _endpoints = packet(fid)
    scheme = {"list": [fid], "commonConfig": {"afterClickDelayBase": 75, "afterClickDelayRandom": 17}}
    implicit = team.team_workflow("legacy", [definition], scheme=scheme)
    explicit_none = team.team_workflow("legacy", [definition], scheme=scheme, source_tap_type=None)
    assert dump_yaml(implicit["workflow"]) == dump_yaml(explicit_none["workflow"])
    assert implicit == explicit_none and selected_actions(implicit["workflow"]) == []
    for case, (owner, source_base, duration) in EXPECTED.items():
        if owner != fid:
            continue
        state = next(s for s in implicit["workflow"]["states"] if s["id"] == "h0_" + case)
        native = next(a for a in state["do"] if "swipe" in a)
        expected = copy.deepcopy(definition["handler"]["proof"]["source_native_lowerings"][case]["native_intent"])
        expected["delay"] -= 75
        assert native == expected and native["duration_ms"] == duration
    high, _endpoints = compile_packet(fid, base=2001, jitter=17, mode=None)
    assert selected_actions(high["workflow"]) == []
    for case, (owner, _source_base, _duration) in EXPECTED.items():
        if owner == fid:
            state = next(s for s in high["workflow"]["states"] if s["id"] == "h0_" + case)
            assert any("fail" in a for a in state["do"]) and not any("swipe" in a for a in state["do"])


def test_opt_in_does_not_change_ordinary_regionswipe_or_other_bezier_calls():
    # 050 ordinary regionSwipe is not opted in merely because source_tap_type=2.
    ordinary = build(50)
    # 027 has different regionBezierSwipe callsites: this package must not tag them either.
    data = json.loads((FIXTURES / "create_team_handler.json").read_text(encoding="utf-8"))
    other_bezier = team.compile_team_handler(data["source"], data["resources"])
    for definition in (ordinary, other_bezier):
        old = team.team_workflow("not_selected", [definition])
        opt = team.team_workflow("not_selected", [definition], source_tap_type=2)
        assert old == opt and dump_yaml(old["workflow"]) == dump_yaml(opt["workflow"])
        assert selected_actions(opt["workflow"]) == []


@pytest.mark.parametrize("invalid", [True, False, 0, 1, 3, 2.0, "2", {}, []])
def test_bad_modes_reject_before_catalog_read_or_core_lowering(invalid, monkeypatch):
    calls = []
    def forbidden(*_args, **_kwargs):
        calls.append("unexpected source read or lowering")
        raise AssertionError(calls[-1])
    monkeypatch.setattr(schemes_module, "Path", forbidden)
    monkeypatch.setattr(team, "core_workflow", forbidden)
    with pytest.raises(UnsupportedHandler, match="source_tap_type"):
        schemes_module.compile_assttyys_scheme("TARGET", "TARGET", source_tap_type=invalid)
    with pytest.raises(UnsupportedHandler, match="source_tap_type"):
        team.team_workflow("TARGET", [], source_tap_type=invalid)
    assert calls == []


@pytest.mark.parametrize("damage", ["source_path", "source_sha256", "helper_pins", "missing_case"])
def test_unknown_source_context_refuses_before_lowering(damage, monkeypatch):
    model, _endpoints = packet(14)
    proof = model["handler"]["proof"]
    if damage == "missing_case":
        del proof["source_native_lowerings"]["swipe_快"]
    else:
        proof[damage] = {} if damage == "helper_pins" else "unknown"
    def forbidden(*_args, **_kwargs):
        raise AssertionError("unknown context reached lowering")
    monkeypatch.setattr(team, "core_workflow", forbidden)
    with pytest.raises(UnsupportedHandler, match="reviewed source/helper context"):
        team.team_workflow("unknown", [model], source_tap_type=2)


@pytest.mark.parametrize("base,jitter", [(True, 20), (1.5, 20), (-1, 20), (0, True),
                                         (0, 1.5), (0, -1), (0, 2_147_483_647)])
def test_invalid_effective_common_is_not_coerced_or_silently_bound(base, jitter):
    with pytest.raises(UnsupportedHandler):
        compile_packet(14, base=base, jitter=jitter)


@pytest.mark.parametrize("common", [(0, 200), (1501, 17), (2001, 0)])
def test_linked_phase_copies_keep_each_owning_call_and_common(common):
    base, jitter = common
    exploration, _ = compile_packet(14, base=base, jitter=jitter)
    shrine, _ = compile_packet(600, base=base, jitter=jitter)
    stages = {"TARGET_EXPLORE": exploration["workflow"], "TARGET_SHRINE": shrine["workflow"]}
    before = copy.deepcopy(stages)
    linked = bind_named_schemes("linked", "TARGET_EXPLORE", stages)
    assert stages == before
    bound = selected_actions(linked)
    assert len(bound) == 4
    for state, action in bound:
        source = action["assttyys_source"]
        assert source["common_base_sleep_ms"] == base and source["common_random_sleep_ms"] == jitter
        assert source["base_sleep_ms"] == (200 if state["source_scheme"] == "TARGET_EXPLORE" else 1000)
    load_workflow(linked)


def test_different_linked_common_is_explicitly_rejected_not_flattened_to_root():
    exploration, _ = compile_packet(14, base=1501, jitter=17)
    shrine, _ = compile_packet(600, base=2501, jitter=41)
    stages = {"TARGET_EXPLORE": exploration["workflow"], "TARGET_SHRINE": shrine["workflow"]}
    for label, raw in stages.items():
        expected = (1501, 17) if label == "TARGET_EXPLORE" else (2501, 41)
        assert all((a["assttyys_source"]["common_base_sleep_ms"],
                    a["assttyys_source"]["common_random_sleep_ms"]) == expected
                   for _s, a in selected_actions(raw))
    with pytest.raises(UnsupportedHandler, match="incompatible native contracts"):
        bind_named_schemes("linked", "TARGET_EXPLORE", stages)


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_changed_shell_backend_rejects_before_other_sources_lowering_or_schema(tmp_path, monkeypatch, newline):
    source = tmp_path / "resources/upstream/assttyys/programs/src"
    backend = source / "src/system/MyAutomator.ts.txt"
    backend.parent.mkdir(parents=True)
    backend.write_bytes(newline.join([
        b"// changed Shell backend", b"sleep(time + 201 + random(0, randomSleep));", b""]))
    reads, later_calls = [], []
    read_bytes = Path.read_bytes

    def observe_read(path):
        reads.append(path)
        return read_bytes(path)

    def forbidden(*_args, **_kwargs):
        later_calls.append("parser/lowering/schema")
        raise AssertionError("backend mismatch must reject before candidate generation")

    monkeypatch.setattr(Path, "read_bytes", observe_read)
    monkeypatch.setattr(schemes_module, "scheme_definitions", forbidden)
    monkeypatch.setattr(team, "team_workflow", forbidden)
    monkeypatch.setattr(schemes_module, "load_workflow", forbidden)
    with pytest.raises(UnsupportedHandler, match=r"snapshot fingerprint mismatch: src/system/MyAutomator\.ts"):
        schemes_module.compile_assttyys_scheme(tmp_path, "TARGET", source_tap_type=2)
    assert reads == [backend.resolve()] and later_calls == []

    # A legacy call must still read schemeList first, not depend on the backend.
    # This deliberately partial stage has no schemeList: no parser can be reached.
    for options in ({}, {"source_tap_type": None}):
        reads.clear()
        with pytest.raises(FileNotFoundError):
            schemes_module.compile_assttyys_scheme(tmp_path, "TARGET", **options)
        assert reads == [(source / "src/common/schemeList.ts.txt").resolve()]
        assert later_calls == []


@pytest.mark.parametrize("source_format", ["raw", "lf"])
@pytest.mark.parametrize("title", ["个人探索", "寮活动启动器"])
def test_staged_shell_backend_preserves_valid_defaults_and_rejects_opt_in_wait_change(
        staged_snapshot, title, source_format, monkeypatch):
    backend = (staged_snapshot / "resources/upstream/assttyys/programs/src/src/system/MyAutomator.ts.txt").resolve()
    original = backend.read_bytes()
    raw = original if source_format == "raw" else original.replace(b"\r\n", b"\n")
    expected_pin = "e4b5e1ff7ff3d4ad5bb6d0b1f7cfec68c73b89ab52bceb90c58b112e5a94089f"
    assert schemes_module._SOURCE_SHELL_BACKEND_PIN == expected_pin
    assert hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest() == expected_pin
    old_wait = b"sleep(time + 200 + random(0, randomSleep));"
    assert raw.count(old_wait) == 1
    changed = raw.replace(old_wait, b"sleep(time + 201 + random(0, randomSleep));", 1)
    legacy = schemes_module.compile_assttyys_scheme(staged_snapshot, title)
    backend_reads, later_calls = [], []
    read_bytes = Path.read_bytes
    backend_bytes = raw

    def selected_backend_read(path):
        if path == backend:
            backend_reads.append(path)
            return backend_bytes
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", selected_backend_read)
    # Unchanged raw/LF input preserves defaults. Existing catalog dependencies
    # may read the backend too; no claim is made about legacy read counts.
    for options in ({}, {"source_tap_type": None}):
        candidate = schemes_module.compile_assttyys_scheme(staged_snapshot, title, **options)
        assert candidate == legacy
        assert dump_yaml(candidate["workflow"]) == dump_yaml(legacy["workflow"])
    backend_reads.clear()
    pinned_candidate = schemes_module.compile_assttyys_scheme(staged_snapshot, title, source_tap_type=2)
    assert selected_actions(pinned_candidate["workflow"])
    assert backend_reads and all(path == backend for path in backend_reads)
    backend_reads.clear()
    backend_bytes = changed

    def forbidden(*_args, **_kwargs):
        later_calls.append("parser/lowering/schema")
        raise AssertionError("changed source wait must not reach candidate generation")

    monkeypatch.setattr(schemes_module, "scheme_definitions", forbidden)
    monkeypatch.setattr(team, "team_workflow", forbidden)
    monkeypatch.setattr(schemes_module, "load_workflow", forbidden)
    with pytest.raises(UnsupportedHandler, match=r"snapshot fingerprint mismatch: src/system/MyAutomator\.ts"):
        schemes_module.compile_assttyys_scheme(staged_snapshot, title, source_tap_type=2)
    assert backend_reads == [backend] and later_calls == []


@pytest.fixture
def staged_snapshot():
    location = os.environ.get("OAF_ASSTTYYS_STAGE_ROOT",
                              "C:/oaf-completion-20261125/continuation/assttyys-stage")
    stage = Path(location)
    if not (stage / "resources/upstream/assttyys/programs/index.yaml").is_file():
        pytest.skip("inert staged snapshot is unavailable; set OAF_ASSTTYYS_STAGE_ROOT")
    return stage


@pytest.mark.parametrize("title,fid,count", [("个人探索", 14, 3), ("寮活动启动器", 600, 1)])
def test_staged_compiler_forwards_selection_and_preserves_default_output(
        staged_snapshot, title, fid, count, monkeypatch):
    stage_calls, original_team_workflow = [], team.team_workflow
    def observe_stage(*args, **kwargs):
        result = original_team_workflow(*args, **kwargs)
        stage_calls.append((kwargs.get("source_tap_type"), copy.deepcopy(result)))
        return result
    monkeypatch.setattr(team, "team_workflow", observe_stage)
    common = {"afterClickDelayBase": 2001, "afterClickDelayRandom": 17}
    default = schemes_module.compile_assttyys_scheme(staged_snapshot, title, common_overrides=common)
    explicit_none = schemes_module.compile_assttyys_scheme(
        staged_snapshot, title, common_overrides=common, source_tap_type=None)
    assert default == explicit_none and dump_yaml(default["workflow"]) == dump_yaml(explicit_none["workflow"])
    assert selected_actions(default["workflow"]) == []
    stage_calls.clear()
    opt = schemes_module.compile_assttyys_scheme(staged_snapshot, title, common_overrides=common, source_tap_type=2)
    assert stage_calls and all(mode == 2 for mode, _packet in stage_calls)
    bound = selected_actions(opt["workflow"])
    owners = [(s, a) for s, a in bound if a["assttyys_source"]["base_sleep_ms"] == (200 if fid == 14 else 1000)]
    assert len(owners) >= count
    for _state, action in bound:
        assert action["assttyys_source"]["common_base_sleep_ms"] == 2001
        assert action["assttyys_source"]["common_random_sleep_ms"] == 17
    assert opt["complete"] is False and opt["original_task_complete"] is False
    load_workflow(opt["workflow"])
