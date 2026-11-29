"""Finite effective-image binding checks; no upstream imports or device runs.

Reuse the actual navigation-family conversion fixture. The older courtyard
checks live in test_oas_pets.py/test_navigation_family.py in the frozen baseline;
there is no test_oas_courtyard_costume.py there. Do not add an all-skin sweep.
"""
import ast
import copy
import importlib.util
import inspect
import os
from pathlib import Path
import sys

import pytest

from onmyoji_agentflow.convert import navigation_family as family
from onmyoji_agentflow.convert import oas_navigation_costume as costume
from onmyoji_agentflow.convert.oas import convert_task
from onmyoji_agentflow.convert.oas_goto_main import compile_goto_main_candidate
from onmyoji_agentflow.convert.oas_pets import compile_pets_candidate
from onmyoji_agentflow.convert.oas_switch_soul import bind_numbered_preset
from onmyoji_agentflow.workflow.schema import load_resource_file, load_workflow
from onmyoji_agentflow.yamlio import dump_yaml
from test_navigation_family import converted, inert_source


@pytest.fixture(scope="module")
def costume_resources(inert_source, converted):
    stage, folder = converted
    for namespace in ("Component_CostumeBattle", "Component_CostumeShikigami", "Pets"):
        relative = namespace.replace("Component_", "Component/", 1)
        # Like the existing fixture, conversion inventories the folder. Only
        # consumed selected images are validation gates, not every other skin.
        convert_task(inert_source / "tasks" / relative, folder, namespace)
    return stage, folder


def references(value):
    if isinstance(value, dict):
        if "res" in value:
            yield value["res"]
        for child in value.values():
            yield from references(child)
    elif isinstance(value, list):
        for child in value:
            yield from references(child)


def compile_family(source, folder, **kwargs):
    return family.compile_navigation_family(source, folder, battle_config="default", **kwargs)


def test_shikigami_replacement_is_the_actual_navigation_page_guard(inert_source, costume_resources):
    stage, folder = costume_resources
    packet = compile_family(inert_source, folder, shikigami_costume=13)
    raw = packet["workflow"]
    ref = "ConfiguredNavigationCostume::I_CHECK_RECORDS_13"
    assert raw["navigation"]["pages"]["page_shikigami_records"]["when"] == {"res": ref}
    assert "GameUi::I_CHECK_RECORDS" not in set(references(raw["navigation"]))
    workflow = load_workflow(raw, [stage / "resources"])
    spec = workflow.resources[ref]
    assert spec["front"] == [279, 87, 30, 35]
    assert spec["roi"] == [274, 82, 40, 45]
    assert Path(spec["path"]).read_bytes() == (
        inert_source / "tasks/Component/CostumeShikigami/sk13/sk13_check_records_13.png"
    ).read_bytes()
    # Only consumed GameUi assets, not the unrequested SwitchSoul/SoulsTidy set.
    assert set(raw["oas_navigation_costume_contract"]["source_assets"]) == {"GameUi::I_CHECK_RECORDS"}
    assert not any("I_SOUL_PRESET" in key or "I_SOU_SWITCH" in key for key in raw["inline_resources"])
    assert not packet["complete"] and not packet["original_task_complete"]


def test_battle_navigation_and_fresh_default_callback_share_effective_images(inert_source, costume_resources):
    stage, folder = costume_resources
    before = compile_family(inert_source, folder)
    packet = compile_family(inert_source, folder, battle_costume=8)
    raw, original = packet["workflow"], before["workflow"]
    call = raw["navigation"]["calls"]["nav_battle"]
    callback = [state for state in raw["states"] if state["id"] in call["states"]]
    nav_refs, body_refs = set(references(raw["navigation"]["pages"])), set(references(callback))
    loaded = load_workflow(raw, [stage / "resources"])
    for name in ("I_BATTLE_INFO", "I_WIN", "I_DE_WIN", "I_FALSE"):
        alias = "ConfiguredNavigationCostume::" + name + "_8"
        old = "Component_GeneralBattle::" + name
        assert alias in nav_refs and alias in body_refs
        assert old not in nav_refs and old not in body_refs
        spec = loaded.resources[alias]
        assert Path(spec["path"]).read_bytes() == Path(
            load_resource_file(folder / "Component_CostumeBattle.yaml")[name + "_8"]["path"]
        ).read_bytes()
    assert call == original["navigation"]["calls"]["nav_battle"]
    assert raw["params"] == original["params"] and raw["vars"] == original["vars"]
    assert [s["do"] for s in raw["states"]] == [s["do"] for s in original["states"]]
    assert packet["source_obligations"] == before["source_obligations"]
    assert raw["navigation_family_contract"]["disabled_battle_obligations"] == original[
        "navigation_family_contract"]["disabled_battle_obligations"]
    # An explicit call-site threshold survives the replacement unchanged.
    loss = next(state for state in callback if state["id"] == "nav_battle_result_loss_click_i_false")
    assert loss["when"]["all"][-1] == {"res": "ConfiguredNavigationCostume::I_FALSE_8", "threshold": 0.6}


def test_local_keeps_original_back_roi_not_the_theme_front_or_back(inert_source, costume_resources):
    stage, folder = costume_resources
    raw = compile_family(inert_source, folder, battle_costume=14)["workflow"]
    spec = load_workflow(raw, [stage / "resources"]).resources["ConfiguredNavigationCostume::I_LOCAL_14"]
    original = load_resource_file(folder / "Component_GeneralBattle.yaml")["I_LOCAL"]
    theme = load_resource_file(folder / "Component_CostumeBattle.yaml")["I_LOCAL_14"]
    assert spec["front"] == theme["front"] == [117, 493, 28, 28]
    assert theme["roi"] == [66, 456, 110, 121]
    assert spec["roi"] == original["roi"] == [25, 563, 30, 34]
    assert spec["roi"] != theme["roi"] and spec["roi"] != theme["front"]
    assert spec["roi_expand"] == original["roi_expand"] == 2
    click = next(state for state in raw["states"] if state["id"] == "nav_battle_green_local_click_i_local")
    assert "ConfiguredNavigationCostume::I_LOCAL_14" in set(references(click["when"]))
    assert click["do"][0] == {
        "click_found": True, "use_match_size": True, "delay": 0, "recheck": True, "recheck_retry": True,
    }


def test_absent_optional_source_assets_skip_but_keep_old_navigation_and_callback(inert_source, costume_resources):
    stage, folder = costume_resources
    raw = compile_family(inert_source, folder, battle_costume=1)["workflow"]
    skipped = raw["oas_navigation_costume_contract"]["skipped_optional_assets"]
    for name in ("I_WIN", "I_DE_WIN", "I_FALSE"):
        assert {"resource": "Component_GeneralBattle::" + name, "missing_source_asset": name + "_1"} in skipped
        assert "Component_GeneralBattle::" + name in set(references(raw["navigation"]["pages"]))
        assert "Component_GeneralBattle::" + name in set(references(raw["states"]))
        assert "ConfiguredNavigationCostume::" + name + "_1" not in raw["inline_resources"]
    load_workflow(raw, [stage / "resources"])


@pytest.mark.parametrize("field", ["battle_costume", "shikigami_costume"])
@pytest.mark.parametrize("value", [True, False, "1", "0", 1.0, None, -1, 16, [], {}])
def test_invalid_values_fail_before_source_reads(tmp_path, field, value):
    with pytest.raises(ValueError, match=field + " must be a strict integer"):
        compile_family(tmp_path, tmp_path, **{field: value})


def test_shikigami_14_is_not_a_valid_battle_only_upper_value(tmp_path):
    with pytest.raises(ValueError, match="shikigami_costume"):
        compile_family(tmp_path, tmp_path, shikigami_costume=14)


@pytest.mark.parametrize("battle,shikigami", [(0, 0), (1, 1), (15, 13)])
def test_strict_integer_endpoints(battle, shikigami):
    costume.validate_effective_costumes(battle, shikigami)


@pytest.mark.parametrize("compiler,prefix", [
    (compile_pets_candidate, "pet_nav"), (compile_goto_main_candidate, "gm_nav"),
])
def test_callers_forward_both_selections_without_enabling_presets(inert_source, costume_resources, compiler, prefix):
    stage, folder = costume_resources
    before = compiler(inert_source, folder)
    packet = compiler(inert_source, folder, battle_costume=8, shikigami_costume=13)
    raw = packet["workflow"]
    load_workflow(raw, [stage / "resources"])
    assert raw["navigation"]["pages"]["page_shikigami_records"]["when"] == {
        "res": "ConfiguredNavigationCostume::I_CHECK_RECORDS_13"}
    assert raw["navigation"]["pages"]["page_battle"]["when"] == {
        "res": "ConfiguredNavigationCostume::I_BATTLE_INFO_8"}
    assert prefix + "_battle" in raw["navigation"]["calls"]
    assert prefix + "_login" in raw["navigation"]["calls"]
    assert raw["params"] == before["workflow"]["params"]
    assert raw["params"]["preset_enable"]["choices"] == [False]
    assert packet["source_obligations"] == before["source_obligations"]
    assert not packet["complete"] and not packet["original_task_complete"]


@pytest.mark.parametrize("compiler", [compile_pets_candidate, compile_goto_main_candidate])
@pytest.mark.parametrize("kwargs", [{"battle_costume": True}, {"shikigami_costume": "13"}])
def test_callers_reject_non_integer_selections(inert_source, costume_resources, compiler, kwargs):
    with pytest.raises(ValueError, match="must be a strict integer"):
        compiler(inert_source, costume_resources[1], **kwargs)


def test_existing_numbered_helper_captures_effective_records_guard_without_new_capabilities(inert_source, costume_resources):
    raw = compile_family(inert_source, costume_resources[1], shikigami_costume=13)["workflow"]
    params = copy.deepcopy(raw["params"])
    guards = {}

    def state(name, phase, actions, *conditions):
        guards[name] = list(conditions)

    # Only inspect this existing builder's guard reuse; no runner/callback replay,
    # and no preset fields are enabled on either production caller.
    bind_numbered_preset(raw, state, lambda phase: {"set": {"test_phase": repr(phase)}},
                         lambda ref: {"click": ref}, lambda name: "Component_SwitchSoul::" + name,
                         prefix="existing", group="group", team="team", resume="entry", category="existing")
    assert {"res": "ConfiguredNavigationCostume::I_CHECK_RECORDS_13"} in guards["soul_records_arrived"]
    assert {"res": "ConfiguredNavigationCostume::I_CHECK_RECORDS_13"} in guards["soul_panel_open"]
    assert raw["params"] == params


@pytest.mark.parametrize("filename", list(costume.PINS))
def test_constructor_config_and_check_costume_pins_fail_closed_without_execution(inert_source, tmp_path, filename):
    for relative in costume.PINS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((inert_source / relative).read_bytes())
    target = tmp_path / filename
    sentinel = tmp_path / "upstream-was-executed"
    target.write_text(target.read_text(encoding="utf-8-sig") +
                      f"\nfrom pathlib import Path\nPath({str(sentinel)!r}).touch()\n", encoding="utf-8")
    with pytest.raises(ValueError, match="source fingerprint mismatch"):
        costume.bind_navigation_costumes(tmp_path, tmp_path, {}, battle_costume=8)
    assert not sentinel.exists()


def test_generated_costume_owner_cannot_gain_an_inherited_dynamic_fallback(inert_source, costume_resources, monkeypatch):
    original_node = costume._Sources.node

    def changed(self, relative, selector):
        node = original_node(self, relative, selector)
        if selector == "CostumeShikigamiAssets":
            node = copy.deepcopy(node)
            node.bases = [ast.Name(id="DynamicAssets", ctx=ast.Load())]
        return node

    monkeypatch.setattr(costume._Sources, "node", changed)
    with pytest.raises(ValueError, match="asset ownership changed"):
        compile_family(inert_source, costume_resources[1], shikigami_costume=13)


def test_source_literal_and_converted_resource_must_agree(inert_source, costume_resources, monkeypatch):
    original_asset = costume._Sources.asset

    def changed(self, path, cls, name):
        kind, literal, location = original_asset(self, path, cls, name)
        if cls == "CostumeShikigamiAssets" and name == "I_CHECK_RECORDS_13":
            literal = {**literal, "roi_back": (1, 2, 3, 4)}
        return kind, literal, location

    monkeypatch.setattr(costume._Sources, "asset", changed)
    with pytest.raises(ValueError, match="resource drift"):
        compile_family(inert_source, costume_resources[1], shikigami_costume=13)


@pytest.mark.parametrize("missing", ["declaration_yaml", "image_bytes"])
def test_declared_optional_asset_is_not_silently_skipped_when_conversion_is_broken(
        inert_source, costume_resources, monkeypatch, tmp_path, missing):
    original_loader = costume.load_resource_file

    def changed(path):
        document = original_loader(path)
        if Path(path).stem == "Component_CostumeBattle":
            if missing == "declaration_yaml":
                del document["I_WIN_8"]
            else:
                document["I_WIN_8"]["path"] = str(tmp_path / "missing.png")
        return document

    monkeypatch.setattr(costume, "load_resource_file", changed)
    with pytest.raises(ValueError, match="resource drift|image identity mismatch"):
        compile_family(inert_source, costume_resources[1], battle_costume=8)


def test_disjoint_asset_overrides_are_kept_but_dual_theme_bindings_fail_closed(inert_source, costume_resources):
    folder = costume_resources[1]
    raw = compile_family(inert_source, folder, shikigami_costume=13,
                         asset_overrides={("GameUi", "I_CHECK_MAIN"): ("GameUi", "I_CHECK_ONMYODO")})["workflow"]
    assert raw["navigation"]["pages"]["page_main"]["when"] == {"res": "GameUi::I_CHECK_ONMYODO"}
    with pytest.raises(ValueError, match="conflicts with asset_overrides"):
        compile_family(inert_source, folder, shikigami_costume=13,
                       asset_overrides={("GameUi", "I_CHECK_RECORDS"): ("GameUi", "I_CHECK_ONMYODO")})


def test_unconsumed_overrides_and_missing_optional_theme_do_not_create_conflicts(inert_source, costume_resources):
    raw = compile_family(inert_source, costume_resources[1], battle_costume=1, asset_overrides={
        ("Component_GeneralBattle", "I_EXIT"): ("Component_GeneralBattle", "I_REWARD"),
        ("Component_GeneralBattle", "I_WIN"): ("Component_GeneralBattle", "I_REWARD"),
    })["workflow"]
    assert "ConfiguredNavigationCostume::I_EXIT_1" not in raw["inline_resources"]
    assert "Component_GeneralBattle::I_WIN" in set(references(raw["states"]))
    assert "ConfiguredNavigationCostume::I_WIN_1" not in raw["inline_resources"]


def test_changed_converted_png_bytes_fail_even_with_matching_geometry(inert_source, costume_resources, monkeypatch):
    folder = costume_resources[1]
    target = Path(load_resource_file(folder / "Component_CostumeShikigami.yaml")["I_CHECK_RECORDS_13"]["path"])
    read_bytes = Path.read_bytes

    def changed(path):
        return b"not-the-source-template" if path.resolve() == target.resolve() else read_bytes(path)

    # Do not damage the shared converted fixture, and never write to upstream.
    monkeypatch.setattr(Path, "read_bytes", changed)
    with pytest.raises(ValueError, match="image identity mismatch"):
        compile_family(inert_source, folder, shikigami_costume=13)


def test_zero_helper_does_not_read_source_or_add_metadata(tmp_path):
    raw = {"sentinel": ["exact", "no-op"]}
    before = copy.deepcopy(raw)
    costume.bind_navigation_costumes(tmp_path / "absent", tmp_path / "absent", raw)
    assert raw == before


@pytest.fixture(scope="module")
def frozen_compilers():
    """Compare against the actual unmodified W files, not two new-code calls.

    Only trusted converter Python is loaded. OAS is still parsed/read as data.
    Set OAF_COSTUME_BASELINE_ROOT to the frozen repo; the README command does so.
    """
    value = os.environ.get("OAF_COSTUME_BASELINE_ROOT")
    if not value:
        pytest.skip("set OAF_COSTUME_BASELINE_ROOT for frozen pre-overlay YAML equivalence")
    root = Path(value) / "src/onmyoji_agentflow/convert"
    modules, registered = {}, []
    try:
        for name in ("navigation_family", "oas_pets", "oas_goto_main"):
            path = root / (name + ".py")
            assert path.is_file(), f"frozen baseline source unavailable: {path}"
            module_name = "onmyoji_agentflow.convert._costume_baseline_" + name
            spec = importlib.util.spec_from_file_location(module_name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            registered.append(module_name)
            spec.loader.exec_module(module)
            modules[name] = module
        legacy_family = modules["navigation_family"].compile_navigation_family
        # The old callers' relative imports otherwise point to the new module.
        for name in ("oas_pets", "oas_goto_main"):
            modules[name].compile_navigation_family = legacy_family
        compilers = (legacy_family, modules["oas_pets"].compile_pets_candidate,
                     modules["oas_goto_main"].compile_goto_main_candidate)
        for compiler in compilers:
            assert {"battle_costume", "shikigami_costume"}.isdisjoint(inspect.signature(compiler).parameters), (
                "baseline must be the frozen pre-overlay worktree, not the modified review worktree")
        yield compilers
    finally:
        for name in registered:
            sys.modules.pop(name, None)


@pytest.mark.parametrize("index", [0, 1, 2])
def test_default_serialized_yaml_matches_frozen_pre_overlay_files(
        inert_source, costume_resources, frozen_compilers, index):
    folder = costume_resources[1]
    current = (family.compile_navigation_family, compile_pets_candidate, compile_goto_main_candidate)[index]
    kwargs = {"battle_config": "default", "android_login": True} if index == 0 else {}
    frozen = frozen_compilers[index](inert_source, folder, **kwargs)
    omitted = current(inert_source, folder, **kwargs)
    zero = current(inert_source, folder, battle_costume=0, shikigami_costume=0, **kwargs)
    assert dump_yaml(omitted["workflow"]) == dump_yaml(frozen["workflow"])
    assert dump_yaml(zero["workflow"]) == dump_yaml(frozen["workflow"])
    assert "oas_navigation_costume_contract" not in omitted["workflow"]
