"""G1 composition only: real native compilers, synthetic leaf-only replay.

Reuse inert source/resource fixtures, never import or execute upstream Python.
Replay extracts the composed overflow states and seeds their harvest phase;
this is NOT navigation, initialization, feeding or whole-task acceptance.
"""
import copy
from pathlib import Path

import pytest

from helpers import FakeClock, blank
from test_navigation_family import converted, inert_source  # noqa: F401 -- pytest fixtures
from onmyoji_agentflow.convert import navigation_family as family
from onmyoji_agentflow.convert import oas_goto_main as goto_main
from onmyoji_agentflow.convert import oas_login as login
from onmyoji_agentflow.convert import oas_pets as pets
from onmyoji_agentflow.convert.oas import convert_task
from onmyoji_agentflow.device.base import Controller
from onmyoji_agentflow.device.replay import ReplayDevice
from onmyoji_agentflow.errors import WorkflowError
from onmyoji_agentflow.workflow import engine, schema
from onmyoji_agentflow.yamlio import dump_yaml


CONTEXT = "CallerConfirmedOverflow::SYNTHETIC_COMPOSITION_ONLY"
CONTEXT_RESOURCE = {
    "type": "colors", "points": [[9, 9, "#dc143c"]], "similarity": 100.0,
}
SMALL = "GlobalGame::I_UI_CONFIRM_SAMLL"
ORDINARY = "GlobalGame::I_UI_CONFIRM"
ZIDU = "Restart::I_HARVEST_ZIDU"


def reviewed_binding():
    return {
        "purpose": "soul_overflow", "context": {"res": CONTEXT}, "category": "分解",
        "detail": "SYNTHETIC TEST ONLY: caller reviewed this test disposition",
        "evidence_ref": "synthetic:test_login_overflow_composition",
    }


@pytest.fixture(scope="module")
def composition_assets(inert_source, converted):
    stage, folder = converted
    convert_task(inert_source / "tasks/Pets", folder, "Pets")
    return stage / "resources", folder


@pytest.fixture(params=[
    (pets.compile_pets_candidate, "pet_nav_login"),
    (goto_main.compile_goto_main_candidate, "gm_nav_login"),
], ids=["Pets", "GotoMain"])
def entry(request):
    return request.param


@pytest.fixture
def compose(entry, inert_source, composition_assets):
    compiler, _ = entry
    return lambda **kwargs: compiler(inert_source, composition_assets[1], **kwargs)


@pytest.fixture
def caller_workflow(monkeypatch):
    """Test-only caller resource adapter, NOT a validator or approval stub.

    Tasks schema-load before returning. Their binding is only a reference, not
    a resource declaration. Supply a separate synthetic resource to a COPY at
    that boundary, using the unmodified resolver and full schema validation.
    Keep the returned production packet unchanged; real resource packaging is
    deliberately not implemented by this G1 overlay.
    """
    def load_with_test_context(raw, *args, **kwargs):
        augmented = copy.deepcopy(raw)
        augmented.setdefault("inline_resources", {})[CONTEXT] = copy.deepcopy(CONTEXT_RESOURCE)
        return schema.load_workflow(augmented, *args, **kwargs)

    monkeypatch.setattr(pets, "load_workflow", load_with_test_context)
    monkeypatch.setattr(goto_main, "load_workflow", load_with_test_context)
    return load_with_test_context


@pytest.fixture
def bound_packet(compose, caller_workflow):
    return compose(soul_overflow=reviewed_binding())


def state(packet, state_id):
    return next(item for item in packet["workflow"]["states"] if item["id"] == state_id)


def yaml_bytes(packet):
    return dump_yaml(packet["workflow"]).encode("utf-8")


def overflow_slice(packet, prefix, resources, loader):
    """Use exact composed guards/actions; do not enter any other task path."""
    raw = copy.deepcopy(packet["workflow"])
    selected = {prefix + "_confirm_soul_overflow", prefix + "_soul_overflow"}
    raw["states"] = [item for item in raw["states"] if item["id"] in selected]
    assert raw["states"] and raw["states"][-1]["id"] == prefix + "_soul_overflow"
    raw.pop("navigation")  # No callback dispatch or initialization is replayed.
    raw["name"] += "_overflow_composition_slice"
    return loader(raw, [resources])


@pytest.fixture
def screen(monkeypatch, composition_assets):
    """Independent color body plus symbolic source templates; no real UI claim."""
    presets = {}
    assets = schema.resolve_resources({
        "resource_namespaces": True,
        "resources": ["upstream/oas/GlobalGame.yaml", "upstream/oas/Restart.yaml"],
    }, None, [composition_assets[0]])
    names = {Path(assets[alias]["path"]).name: alias.rsplit("::", 1)[1]
             for alias in (SMALL, ORDINARY, ZIDU)}
    assert len(names) == 3

    def match(image, path, *_args, **_kwargs):
        filename = Path(path).name
        assert filename in names, "leaf slice unexpectedly attempted unrelated recognition"
        present = names[filename] in presets[int(image[0, 0, 0])]
        return present, 1.0 if present else 0.0, (200, 100, 40, 32)

    monkeypatch.setattr(engine, "match_template", match)

    def frame(*, small=True, identified=True, ordinary=False, zidu=False):
        code = 40 + len(presets)
        presets[code] = {alias.rsplit("::", 1)[1] for alias, enabled in (
            (SMALL, small), (ORDINARY, ordinary), (ZIDU, zidu)) if enabled}
        image = blank(code)
        if identified:
            image[9, 9] = (60, 20, 220)  # BGR for the separate #dc143c body.
        return image

    return frame


def replay(workflow, prefix, frames, *, purpose="soul_overflow", confirm=None, on_confirm=None):
    device = ReplayDevice(frames, advance_on_input=True)
    approvals = []

    def callback(category, detail):
        approvals.append((category, detail))
        assert not device.inputs and runner.vars[prefix + "_skip_default"] is False
        if on_confirm:
            on_confirm(device)
        return confirm

    runner = engine.Runner(
        workflow, Controller(device, sleep=lambda _: None),
        {"soul_overflow_purpose": purpose},
        initial_vars={prefix + "_phase": "harvest"},
        confirm=None if confirm is None else callback,
        clock=FakeClock(.05), max_actions=1, max_seconds=10,
    )
    return runner.run(), device.inputs, approvals


def assert_blocked(result, inputs, prefix):
    assert not inputs and result.actions == 0
    assert result.variables[prefix + "_skip_default"] is False
    assert result.variables[prefix + "_idle_since"] == -1


def test_task_omitted_and_explicit_none_generate_identical_bytes(compose):
    omitted = compose()
    explicit = compose(soul_overflow=None)
    assert omitted == explicit
    assert yaml_bytes(omitted) == yaml_bytes(explicit)
    assert omitted["complete"] is False and omitted["original_task_complete"] is False


@pytest.mark.parametrize("android", [False, True])
def test_family_omitted_and_explicit_none_generate_identical_bytes(inert_source, composition_assets, android):
    kwargs = {"battle_config": "default", "android_login": android}
    omitted = family.compile_navigation_family(inert_source, composition_assets[1], **kwargs)
    explicit = family.compile_navigation_family(inert_source, composition_assets[1], soul_overflow=None, **kwargs)
    assert omitted == explicit
    assert yaml_bytes(omitted) == yaml_bytes(explicit)


@pytest.mark.parametrize("binding", [reviewed_binding(), {}, False, 0, [], ""],
                         ids=["reviewed", "empty-dict", "false", "zero", "empty-list", "empty-string"])
def test_non_android_rejects_every_non_none_binding_before_source_io(tmp_path, binding):
    with pytest.raises(ValueError, match="soul_overflow requires android_login=True"):
        family.compile_navigation_family(
            tmp_path / "MUST_NOT_READ_SOURCE", tmp_path / "MUST_NOT_READ_RESOURCES",
            battle_config="default", android_login=False, soul_overflow=binding,
        )


def test_reviewed_binding_reaches_real_leaf_and_preserves_its_body(
        compose, entry, caller_workflow, monkeypatch):
    calls = []

    def observe_leaf(*args, **kwargs):
        body = login.compile_android_login(*args, **kwargs)  # Real strict validator.
        calls.append((kwargs, copy.deepcopy(body)))
        return body

    monkeypatch.setattr(family, "compile_android_login", observe_leaf)
    binding = reviewed_binding()
    before = copy.deepcopy(binding)
    packet = compose(soul_overflow=binding)
    assert len(calls) == 1 and calls[0][0]["soul_overflow"] is binding
    assert binding == before
    prefix = entry[1]
    expected = calls[0][1]
    assert calls[0][0]["prefix"] == prefix
    raw = packet["workflow"]
    callback = raw["navigation"]["calls"][prefix]
    assert callback["initial_vars"] == expected["vars"]
    for item in expected["states"]:
        item["do"] = [{"navigation_return": prefix} if "stop" in action else action
                      for action in item["do"]]
    assert [item for item in raw["states"] if item["id"] in callback["states"]] == expected["states"]
    contract = raw["navigation_family_contract"]["login_contract"]
    assert contract == expected["harvest_contract"]
    assert contract["soul_overflow"]["caller_binding"] == binding
    assert contract["soul_overflow"]["default_enabled"] is False
    assert contract["soul_overflow"]["source_obligation_retained"] is True
    assert raw["params"]["soul_overflow_purpose"] == {"default": ""}
    assert CONTEXT not in raw.get("inline_resources", {})  # Adapter did not alter production output.
    assert packet["complete"] is False and packet["original_task_complete"] is False
    overflow_id = prefix + "_soul_overflow"
    leaf_obligations = contract["source_obligations"]
    leaf_overflow = [item for item in leaf_obligations
                     if isinstance(item, dict) and item.get("id") == overflow_id]
    assert len(leaf_overflow) == 1
    overflow_obligation = leaf_overflow[0]
    assert set(overflow_obligation) == {"id", "source", "requirement", "blocking"}
    assert overflow_obligation["requirement"] == (
        "Soul overflow requires an identified dialog and an explicit disposition")
    assert overflow_obligation["blocking"] is True
    aggregate_overflow = [item for item in packet["source_obligations"]
                          if isinstance(item, dict) and item.get("id") == overflow_id]
    assert aggregate_overflow == [overflow_obligation]
    overflow_block = state(packet, overflow_id)
    assert overflow_block["do"] == [{"fail": overflow_obligation["requirement"]}]
    plain = compose()
    assert packet["source_obligations"] == plain["source_obligations"]
    assert state(packet, prefix + "_soul_overflow") == state(plain, prefix + "_soul_overflow")


@pytest.mark.parametrize("binding", [
    {}, False,
    {**reviewed_binding(), "purpose": "mail"},
    {**reviewed_binding(), "context": {"res": SMALL}},
], ids=["empty-dict", "false", "wrong-binding-purpose", "source-button-is-not-independent-context"])
def test_invalid_binding_is_forwarded_to_existing_strict_leaf(compose, monkeypatch, binding):
    seen = []

    def observe_leaf(*args, **kwargs):
        seen.append(kwargs["soul_overflow"])
        return login.compile_android_login(*args, **kwargs)

    monkeypatch.setattr(family, "compile_android_login", observe_leaf)
    with pytest.raises(ValueError, match="soul_overflow needs"):
        compose(soul_overflow=binding)
    assert len(seen) == 1 and seen[0] is binding  # No falsey drop or local permissive validator.


def test_binding_reference_does_not_declare_or_fabricate_a_resource(compose):
    # No caller_workflow fixture here: keep the real task schema boundary.
    with pytest.raises(WorkflowError, match=CONTEXT):
        compose(soul_overflow=reviewed_binding())


def test_missing_binding_keeps_original_default_block(
        compose, entry, composition_assets, screen):
    packet = compose()
    prefix = entry[1]
    assert all(item["id"] != prefix + "_confirm_soul_overflow" for item in packet["workflow"]["states"])
    workflow = overflow_slice(packet, prefix, composition_assets[0], schema.load_workflow)
    result, inputs, approvals = replay(workflow, prefix, [screen()], confirm=True)
    assert_blocked(result, inputs, prefix)
    assert result.status == "failed" and result.history[-1][1] == prefix + "_soul_overflow"
    assert not approvals


@pytest.mark.parametrize("purpose", ["", "mail"])
def test_wrong_runtime_purpose_is_zero_input_after_task_composition(
        bound_packet, entry, composition_assets, caller_workflow, screen, purpose):
    prefix = entry[1]
    workflow = overflow_slice(bound_packet, prefix, composition_assets[0], caller_workflow)
    result, inputs, approvals = replay(workflow, prefix, [screen()], purpose=purpose, confirm=True)
    assert_blocked(result, inputs, prefix)
    assert result.status == "failed" and result.history[-1][1] == prefix + "_soul_overflow"
    assert not approvals


@pytest.mark.parametrize("missing", ["source-button", "caller-body"])
def test_source_button_and_independent_body_are_both_required(
        bound_packet, entry, composition_assets, caller_workflow, screen, missing):
    prefix = entry[1]
    workflow = overflow_slice(bound_packet, prefix, composition_assets[0], caller_workflow)
    frame = screen(small=missing != "source-button", identified=missing != "caller-body")
    result, inputs, approvals = replay(workflow, prefix, [frame], confirm=True)
    assert_blocked(result, inputs, prefix)
    assert result.status in ("failed", "limit") and not approvals


def test_composed_leaf_requires_and_uses_only_synthetic_explicit_approval(
        bound_packet, entry, composition_assets, caller_workflow, screen):
    prefix = entry[1]
    workflow = overflow_slice(bound_packet, prefix, composition_assets[0], caller_workflow)
    result, inputs, approvals = replay(workflow, prefix, [screen()], confirm=True)
    assert result.status == "limit" and result.actions == 1  # Bounded leaf, NOT task success.
    assert len(inputs) == 1 and inputs[0][0] == "tap"
    assert len(approvals) == 1 and approvals[0][0] == "分解"
    assert "purpose=soul_overflow" in approvals[0][1]
    assert reviewed_binding()["evidence_ref"] in approvals[0][1]
    assert result.variables[prefix + "_skip_default"] is True


@pytest.mark.parametrize("confirmation", [None, False], ids=["missing-user-callback", "user-denied"])
def test_composed_leaf_cannot_bypass_runtime_user_confirmation(
        bound_packet, entry, composition_assets, caller_workflow, screen, confirmation):
    prefix = entry[1]
    workflow = overflow_slice(bound_packet, prefix, composition_assets[0], caller_workflow)
    result, inputs, approvals = replay(workflow, prefix, [screen()], confirm=confirmation)
    assert_blocked(result, inputs, prefix)
    assert result.failure_kind == "confirm_denied"
    assert len(approvals) == (0 if confirmation is None else 1)


@pytest.mark.parametrize("changed", ["caller-body", "source-button", "zidu"])
def test_composed_leaf_rechecks_whole_guard_after_pending_confirmation(
        bound_packet, entry, composition_assets, caller_workflow, screen, changed):
    prefix = entry[1]
    workflow = overflow_slice(bound_packet, prefix, composition_assets[0], caller_workflow)
    before = screen()
    after = screen(small=changed != "source-button", identified=changed != "caller-body", zidu=changed == "zidu")
    result, inputs, approvals = replay(
        workflow, prefix, [before, after], confirm=True,
        on_confirm=lambda device: setattr(device, "index", 1),
    )
    assert_blocked(result, inputs, prefix)
    assert result.failure_kind == "recognition" and len(approvals) == 1


def test_overflow_binding_and_red_close_opt_in_do_not_overwrite_each_other(
        compose, entry, caller_workflow):
    binding = reviewed_binding()
    plain = compose(soul_overflow=binding)
    opted = compose(soul_overflow=binding, oas_source_login_red_close=True)
    prefix = entry[1]
    red_id = prefix + "_login_red_close"
    red = state(opted, red_id)
    assert red["do"][0] == {
        **state(plain, red_id)["do"][0], "oas_source": {"backend": "adb", "target": "rule_image"},
    }
    overflow_id = prefix + "_confirm_soul_overflow"
    assert state(opted, overflow_id) == state(plain, overflow_id)
    assert not any("oas_source" in action for action in state(opted, overflow_id)["do"])
    normalized = copy.deepcopy(opted)
    state(normalized, red_id)["do"][0].pop("oas_source")
    normalized["workflow"]["navigation_family_contract"].pop("oas_source_login_red_close")
    assert normalized == plain  # All other guards/actions/contracts/obligations unchanged.
