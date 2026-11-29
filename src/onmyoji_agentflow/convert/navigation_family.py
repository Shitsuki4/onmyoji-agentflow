"""Compile navigation callbacks into visible native states, never nested runners.

This is a navigation invocation family, not a complete original OAS task. The
caller must resolve actual Config.general_battle_config behavior (including
None versus AttributeError), constructor/costume asset binding and surrounding
task lifecycle. No model, upstream import, eval or source callback is executed.
"""
from __future__ import annotations

import copy
import hashlib
import re
from pathlib import Path

from .astpins import source_node_hash
from .handlers import _condition, _expr
from .navigation import read_navigation
from .navigation_native import NavigationCompiler
from .oas import _asset_class_map
from .oas_battle import BATTLE, SOURCE_PINS, _Sources, compile_general_battle
from .oas_courtyard_costume import bind_courtyard_costume
from .oas_login import compile_android_login
from .oas_navigation_costume import bind_navigation_costumes, validate_effective_costumes


# Coordinator-approved, finite input-chain pins. These are NOT populated from
# compilation observations and do not certify the whole navigation graph.
LOGIN_RED_CLOSE_SOURCE_DESIGNATION = "48f34cb0d73304f290e5d653ad052f67da1ff4e6"
EXPECTED_LOGIN_RED_CLOSE_SOURCE_SHA256 = {
    "tasks/Restart/login.py": "6b3c533e7e18af586c415bfad758316c5860d9cddb4b9f0d5b009629e27e4513",
    "tasks/Restart/assets.py": "e0f9345c7c4ff075d970dcf3916332801ff0ee07d222738de865363d302922ff",
    "tasks/base_task.py": "6d8849bcfdb368a012b9e19e37d446ed3022dad39974ab6eb237c959c43b4c20",
    "module/atom/image.py": "2311bbbd10920ad545f7af526d4dcd57bfea933bf7bddd36538acb9ffe9afe63",
    "module/base/utils/utils.py": "2e1f8764a1de02439531001ce74ddd46bb1687ca5068869e06e09e13e76472d5",
    "module/base/timer.py": "8b4c54c89e03c4588619e5650df85f49bbf94ad3b69bb1da8f9c0a6bba2f14af",
    "module/device/device.py": "a257021ac90fa128c3a3e8aae8d686290b7ffced7d9a5259e99f534ddfa2a6dd",
    "module/device/control.py": "a95008ee71be0407cd6bbec9d7cf0ff3402005a903351ade3741977ca68d1e34",
    "module/device/connection.py": "eca42e08f8a72162ba20c865760e6adef78628e2c2188cebe09993e0ce402478",
    "module/device/method/adb.py": "cfd028b542e883ab7358d96248369ac4347d23533e79ec6563a330b1b63203c7",
}


def _check_login_red_close_source(source_root):
    """Read inert text only; BOM removal and universal newlines are intentional."""
    for filename, expected in EXPECTED_LOGIN_RED_CLOSE_SOURCE_SHA256.items():
        try:
            text = (Path(source_root) / filename).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            raise ValueError(f"login_red_close source unavailable: {filename}") from exc
        if hashlib.sha256(text.encode("utf-8")).hexdigest() != expected:
            raise ValueError(f"login_red_close source fingerprint mismatch: {filename}")


def _same_login_binding(actual, expected):
    # Unlike Python container equality, this rejects True/1, False/0 and
    # integer/float substitutions in the verified action and guard structure.
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            _same_login_binding(actual[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            _same_login_binding(a, b) for a, b in zip(actual, expected))
    return actual == expected


def _bind_login_red_close_source(login, login_prefix):
    """Bind one compiled leaf, after the opt-in's source pins have passed."""
    state_id = login_prefix + "_login_red_close"
    interval = login_prefix + "_interval_Restart_i_login_red_close"
    target = "Restart::I_LOGIN_RED_CLOSE"
    expected = {
        "id": state_id,
        "when": {"all": [
            {"expr": f"{login_prefix}_phase == 'login'"},
            {"screen_size": [1280, 720]},
            {"expr": f"elapsed_ms - {interval} > 600"},
            {"res": target},
        ]},
        "do": [
            {"click_found": True, "use_match_size": True, "tap_id": target,
             "recheck": True, "delay": 0},
            {"set": {interval: "elapsed_ms"}},
            {"set": {login_prefix + "_stall_ms": "elapsed_ms",
                     login_prefix + "_stall_captures": "screen_captures",
                     login_prefix + "_stall_long": False}},
        ],
        "source": {"path": "tasks/Restart/login.py", "start_line": 118, "end_line": 120},
    }
    states = login.get("states")
    if type(states) is not list:
        raise ValueError("login_red_close binding structure mismatch: states")
    matches = [state for state in states if isinstance(state, dict) and state.get("id") == state_id]
    if len(matches) != 1 or not _same_login_binding(matches[0], expected):
        raise ValueError("login_red_close binding structure mismatch: " + state_id)
    initial = {
        login_prefix + "_phase": "login_entry",
        interval: -1_000_000,
        login_prefix + "_stall_ms": 0,
        login_prefix + "_stall_captures": 0,
        login_prefix + "_stall_long": False,
    }
    variables = login.get("vars")
    if type(variables) is not dict or any(
            key not in variables or not _same_login_binding(variables[key], value)
            for key, value in initial.items()):
        raise ValueError("login_red_close binding structure mismatch: initial variables")

    # This is the only workflow-action mutation made by the opt-in. In
    # particular, leave the fresh recheck, timer reset and tap/stall order alone.
    matches[0]["do"][0]["oas_source"] = {"backend": "adb", "target": "rule_image"}
    return {
        "version": 1,
        "opt_in": True,
        "state_id": state_id,
        "action_index": 0,
        "oas_source": {"backend": "adb", "target": "rule_image"},
        "source_designation": LOGIN_RED_CLOSE_SOURCE_DESIGNATION,
        "source_designation_basis": "coordinator designation; finite expected text hashes checked, not a git/graph certificate",
        "source_hash_normalization": "read_text(encoding='utf-8-sig'), universal newlines, SHA256(text.encode('utf-8'))",
        "source_pins": dict(EXPECTED_LOGIN_RED_CLOSE_SOURCE_SHA256),
        "scope": "only login_red_close input semantics and its used RuleImage declaration; not the whole navigation graph",
        "geometry": "fresh positive RuleImage match box, full matched width/height; never fixed declaration-front coordinates",
        "sampler": "x + normal(0, width, n=3), then y + normal(0, height, n=3)",
        "timing": "existing >600 ms cooldown and reset retained; delay stays 0; source ADB primitive retains its own conditional full 50 ms wait",
        "records": "existing tap_id, cooldown reset, then stall-window reset retained in their original order",
        "device_requirement": "caller must explicitly select method: adb; metadata neither selects ADB nor falls back from Nemu/legacy input",
        "unsupported_device": "fail closed through the existing explicit OAS ADB click capability check, including observe mode",
        "template_provenance": "existing declaration and source/converted PNG byte-equality checks retained; no new approved template-content digest",
        "coverage": "one input leaf opt-in, not navigation/timer/task equivalence or completed task coverage",
    }


def _bind_battle_body(raw, packet, call, config_binding, *, separate_defaults=False):
    body = copy.deepcopy(packet["workflow"])
    if separate_defaults:
        aliases = {key: call + "_config_" + key for key in body["params"]}
        body["vars"].update({alias: body["params"][key]["default"] for key, alias in aliases.items()})
        body["params"] = {}
        for state in body["states"]:
            state["when"] = _condition(state["when"], aliases)
            for action in state["do"]:
                if "set" in action:
                    action["set"] = {key: _expr(value, aliases) for key, value in action["set"].items()}
    elif config_binding == "default":
        body["params"] = {k: {**v, "choices": [v["default"]]} for k, v in body["params"].items()}
    _bind_body(raw, body, call, body["oas_battle_contract"]["outputs"]["return"])


def _bind_body(raw, body, call, result_var):
    params = raw.setdefault("params", {})
    if set(params) & set(body["params"]) or set(raw["vars"]) & set(body["vars"]):
        raise ValueError("navigation callback bindings overlap")
    params.update(body["params"])
    raw["vars"].update(body["vars"])
    for state in body["states"]:
        state["do"] = [{"navigation_return": call} if "stop" in action else action for action in state["do"]]
    raw["states"].extend(body["states"])
    raw["navigation"].setdefault("calls", {})[call] = {
        "states": [state["id"] for state in body["states"]],
        "initial_vars": copy.deepcopy(body["vars"]), "result_var": result_var}
    raw["resources"] = sorted(set(raw["resources"] + body["resources"]))


def compile_navigation_family(source_root, resource_dir, *, prefix="nav", destination="page_main",
                              battle_config, calibrations=None, android_login=False, separate_battle_defaults=False,
                              asset_overrides=None, courtyard_costume=0, oas_source_login_red_close=False,
                              soul_overflow=None, battle_costume=0, shikigami_costume=0):
    """Bind native navigation helpers and the source's freshly constructed fallback.

    battle_config='task' retains every runtime GeneralBattle config arm;
    'default' is the source's config=None arm and freezes those default values;
    'missing' is the exact AttributeError arm, returning False without a battle.
    This required binding is a caller contract, not evidence that a task's
    dynamic Config facade has been audited. Remaining obligations are retained.
    oas_source_login_red_close is a strict, Android-only, single-leaf opt-in;
    it requires an explicitly selected ADB device and never selects a backend.
    soul_overflow is Android-only and is validated by the existing login leaf.
    battle_costume/shikigami_costume bind effective constructor images only;
    zero retains the original resources and serialized workflow unchanged.
    """
    validate_effective_costumes(battle_costume, shikigami_costume)
    if not isinstance(prefix, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", prefix):
        raise ValueError("prefix must be a native identifier")
    if battle_config not in ("task", "default", "missing"):
        raise ValueError("battle_config must bind task/default/missing explicitly")
    if type(separate_battle_defaults) is not bool or (separate_battle_defaults and battle_config != "default"):
        raise ValueError("separate battle defaults require the default battle binding")
    if type(android_login) is not bool:
        raise ValueError("android_login must explicitly bind an Android caller")
    if soul_overflow is not None and not android_login:
        raise ValueError("soul_overflow requires android_login=True")
    if type(oas_source_login_red_close) is not bool:
        raise ValueError("oas_source_login_red_close must be a strict bool")
    if oas_source_login_red_close and not android_login:
        raise ValueError("oas_source_login_red_close requires android_login=True")
    source_root, resource_dir = Path(source_root), Path(resource_dir)
    if oas_source_login_red_close:
        _check_login_red_close_source(source_root)
    sources = _Sources(source_root)
    selector = "run_task_or_default_general_battle"
    node = sources.node(BATTLE, selector)
    if source_node_hash(node, style="compact-314") != SOURCE_PINS[(BATTLE, selector)]:
        raise ValueError("review changed fallback dispatch before composing navigation")
    graph = read_navigation(source_root / "tasks", _asset_class_map(source_root / "tasks"))
    call = prefix + "_battle"
    login_call = prefix + "_login"
    compiled = NavigationCompiler(graph, resource_dir, battle_hook=False if battle_config == "missing" else call,
                                  login_hook=login_call if android_login else None,
                                  asset_overrides=asset_overrides).compile(calibrations=calibrations)
    navigation = compiled["navigation"]
    if destination not in navigation["pages"]:
        raise ValueError("destination must be a statically declared page")
    active, done = prefix + "_call_active", prefix + "_arrived"
    raw = {"format": 1, "name": prefix + "_navigation_family", "resource_namespaces": True,
           "resources": compiled["resources"], "navigation": navigation, "params": {},
           "vars": {active: "", done: 0}, "states": [], "default_result": "unknown", "loop_delay_ms": 0,
           "limits": {"timeout_s": 3600, "unknown_timeout_s": 30, "stuck_timeout_s": 3600,
                      "no_progress_timeout_s": 3600, "max_repeat": 1000000}}
    obligations = copy.deepcopy(compiled["unsupported"])
    battle_packet = None
    login_contract = None
    disabled_battle_obligations = {}
    source_files = {item["path"]: item for item in [*compiled["source_files"], *sources.files.values()]}
    if battle_config != "missing":
        battle_packet = compile_general_battle(source_root, resource_dir, prefix=call, current_count=0)
        if not battle_packet["guarded_executable"]:
            raise ValueError("cannot bind unavailable battle family: " + str(battle_packet["unsupported"]))
        navigation["call_active_var"] = active
        _bind_battle_body(raw, battle_packet, call, battle_config, separate_defaults=separate_battle_defaults)
        battle_params = battle_packet["workflow"]["params"]
        for obligation in battle_packet["source_obligations"]:
            required = obligation.get("requires_enabled_param")
            if battle_config == "default" and battle_params.get(required, {}).get("default") is False:
                disabled_battle_obligations[obligation["id"]] = {required: False}
            else:
                obligations.append(obligation)
        source_files.update({item["path"]: item for item in battle_packet["source_files"]})
    if android_login:
        login = compile_android_login(source_root, resource_dir, prefix=login_call, soul_overflow=soul_overflow)
        if oas_source_login_red_close:
            login_source_contract = _bind_login_red_close_source(login, login_call)
        login_contract = login["harvest_contract"]
        navigation["call_active_var"] = active
        _bind_body(raw, login, login_call, login_contract["result_var"])
        obligations.extend(login_contract["source_obligations"])
        source_files.update({item["path"]: item for item in login_contract["source_files"]})
    target = copy.deepcopy(navigation["pages"][destination]["when"])
    raw["states"].extend([
        {"id": prefix + "_returned", "when": {"all": [{"expr": done + " == 1"}, target]},
         "do": [{"stop": {"reason": "Native navigation family arrived", "result": "unknown", "verified": False,
                          "evidence": {"scope": "navigation_invocation", "original_task_complete": False}}}]},
        {"id": prefix + "_drive", "when": {"expr": "True"},
         "do": [{"navigate": {"destination": destination, "done_var": done}}]}])
    contract = {"version": 1, "original_task_complete": False, "destination": destination,
        "battle_config_binding": battle_config,
        "battle_defaults_in_callback_locals": separate_battle_defaults,
        "fallback_dispatch": {"path": BATTLE, "start_line": node.lineno, "end_line": node.end_lineno,
                              "ast_sha256": SOURCE_PINS[(BATTLE, selector)]},
        "callbacks": {"handle_battle_page": "AttributeError returns False" if battle_config == "missing" else call},
        "construction": "fresh GeneralBattle on every callback; local count and intervals reset, parent elapsed_ms preserved",
        "battle_contract": battle_packet["workflow"]["oas_battle_contract"] if battle_packet else None,
        "disabled_battle_obligations": disabled_battle_obligations,
        "caller_requirements": ["prove actual Config facade binding, including None versus AttributeError",
            "bind the effective assets after constructor/check_costume; source declarations alone do not prove every skin",
            "compose task lifecycle, resource budgets and scheduling before claiming original-task coverage"],
        "native_adaptations": ["callback bodies are ordinary states executed by the owning Runner with its budgets/approvals",
            "only the outer navigation progress clock is suspended while a callback runs; run/trial/resource limits remain active",
            "reconfirm page after callback return before routing or reporting arrival",
            "interrupted callback cannot be resumed without its planner return context"],
        "source_files": sorted(source_files.values(), key=lambda item: item["path"]),
        "source_obligations": copy.deepcopy(obligations)}
    if login_contract:
        contract["callbacks"]["handle_login_page"] = login_call
        contract["login_contract"] = login_contract
    if oas_source_login_red_close:
        contract["oas_source_login_red_close"] = login_source_contract
    raw["navigation_family_contract"] = contract
    if courtyard_costume:
        bind_courtyard_costume(source_root, resource_dir, raw, courtyard_costume)
    if battle_costume or shikigami_costume:
        bind_navigation_costumes(source_root, resource_dir, raw, battle_costume=battle_costume,
                                 shikigami_costume=shikigami_costume, asset_overrides=asset_overrides,
                                 navigation_graph=graph)
        source_files.update({item["path"]: item for item in raw["oas_navigation_costume_contract"]["source_files"]})
        contract["source_files"] = sorted(source_files.values(), key=lambda item: item["path"])
    return {"workflow": raw, "complete": False, "original_task_complete": False,
            "coverage": "navigation-family-fragment", "source_files": contract["source_files"],
            "source_obligations": obligations, "unsupported": copy.deepcopy(obligations),
            "recognition_repairs": compiled["recognition_repairs"]}
