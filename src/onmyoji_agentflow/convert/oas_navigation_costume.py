"""Compile-time effective images for navigation and its composed battle body.

No OAS module is imported. As in the courtyard binder, substitute resource
references, not actions; as in oas_battle, compare converted images with inert
RuleImage literals. Zero selections are an exact no-op, including metadata.
"""
from __future__ import annotations

import ast
import copy
import hashlib
from pathlib import Path

from ..workflow.schema import SUPPORTED_IMAGE_METHODS, load_resource_file
from .oas_battle import _Sources


PINS = {
    "tasks/base_task.py": "6d8849bcfdb368a012b9e19e37d446ed3022dad39974ab6eb237c959c43b4c20",
    "tasks/Component/Costume/costume_base.py": "4467807636bec23d24994091a3f39497e88aa3a66d5d197f94471d1d70021865",
    "tasks/Component/Costume/config.py": "f1f86fa6019b673280a31b7442a4e1df0dbabcfcd11c50c05c7517ad8847dfc2",
}
# Only these original owners are consumed by this family. In particular, do not
# bind SwitchSoul/SoulsTidy resources or enable any preset/menu/theme operation.
BATTLE_IMAGES = ("I_LOCAL", "I_EXIT", "I_FRIENDS", "I_BATTLE_INFO", "I_WIN", "I_DE_WIN", "I_FALSE")
SHIKIGAMI_IMAGES = ("I_CHECK_RECORDS",)
OWNERS = {
    "Component_GeneralBattle": "GeneralBattleAssets",
    "GameUi": "GameUiAssets",
    "Component_CostumeBattle": "CostumeBattleAssets",
    "Component_CostumeShikigami": "CostumeShikigamiAssets",
}


def validate_effective_costumes(battle_costume, shikigami_costume):
    for name, value, maximum in (("battle_costume", battle_costume, 15),
                                 ("shikigami_costume", shikigami_costume, 13)):
        if type(value) is not int or not 0 <= value <= maximum:
            raise ValueError(f"{name} must be a strict integer from 0 to {maximum}")


def _references(value):
    if isinstance(value, dict):
        if isinstance(value.get("res"), str):
            yield value["res"]
        for child in value.values():
            yield from _references(child)
    elif isinstance(value, list):
        for child in value:
            yield from _references(child)


def _source_references(value):
    if isinstance(value, dict):
        if "task" in value and "name" in value:
            yield value["task"], value["name"]
        for child in value.values():
            yield from _source_references(child)
    elif isinstance(value, list):
        for child in value:
            yield from _source_references(child)


def bind_navigation_costumes(source, resources, raw, *, battle_costume=0, shikigami_costume=0,
                            asset_overrides=None, navigation_graph=None):
    """Bind after callback composition, before any native page/guard executes.

    BaseTask.__init__ calls check_costume before running the task; each fresh
    GeneralBattle does the same. Both therefore use the same selected images.
    Main/carpbanner/battle-scene/menu bindings are not reimplemented here. Their
    image sets are disjoint from this battle-then-shikigami substitution pass.
    """
    validate_effective_costumes(battle_costume, shikigami_costume)
    if not battle_costume and not shikigami_costume:
        return
    source, resources = Path(source), Path(resources)
    sources = _Sources(source)
    for filename, expected in PINS.items():
        text = (source / filename).read_text(encoding="utf-8-sig")
        if hashlib.sha256(text.encode("utf-8")).hexdigest() != expected:
            raise ValueError("navigation costume source fingerprint mismatch: " + filename)
        sources.tree(filename)

    used = set(_references(raw["navigation"]))
    used.update(ref for state in raw["states"] for ref in _references(state["when"]))
    graph = navigation_graph or {}
    graph_used = set(_source_references([graph.get("pages", {}), graph.get("links", [])]))
    documents, substitutions, inline, bound, skipped = {}, {}, {}, {}, []

    def owner(namespace):
        path = "tasks/" + namespace.replace("Component_", "Component/", 1) + "/assets.py"
        cls = OWNERS[namespace]
        node = sources.node(path, cls)
        # Optional absence means no declared attribute, never unresolved inherited
        # or dynamic asset ownership. These generated source classes have neither.
        if node.bases or node.keywords or node.decorator_list or any(
                not isinstance(item, ast.Assign) for item in node.body):
            raise ValueError("navigation costume asset ownership changed: " + path + ":" + cls)
        return path, cls, node

    def image(namespace, name):
        path, cls, _ = owner(namespace)
        kind, literal, _ = sources.asset(path, cls, name)
        fields = {"roi_front", "roi_back", "threshold", "method", "file"}
        if kind != "RuleImage" or set(literal) != fields:
            raise ValueError("navigation costume requires literal RuleImage: " + namespace + "::" + name)
        for field in ("roi_front", "roi_back"):
            box = literal[field]
            if (not isinstance(box, (list, tuple)) or len(box) != 4
                    or any(type(v) is not int for v in box)):
                raise ValueError("navigation costume requires integer XYWH: " + name)
        if (type(literal["threshold"]) not in (int, float)
                or literal["method"] not in SUPPORTED_IMAGE_METHODS):
            raise ValueError("navigation costume image method/threshold unsupported: " + name)
        if namespace not in documents:
            documents[namespace] = load_resource_file(resources / (namespace + ".yaml"))
        spec = documents[namespace].get(name)
        expected = {"type": "image", "front": list(literal["roi_front"]),
                    "roi": list(literal["roi_back"]), "threshold": literal["threshold"],
                    "method": literal["method"], "roi_expand": 2}
        if not isinstance(spec, dict) or any(spec.get(k) != v for k, v in expected.items()):
            raise ValueError("navigation costume resource drift: " + namespace + "::" + name)
        # Check both the generated path and the bytes; geometry equality alone
        # must not let a different theme image masquerade as this source literal.
        original = (source / literal["file"]).resolve()
        try:
            relative = original.relative_to((source / "tasks" / namespace.replace("Component_", "Component/", 1)).resolve())
        except ValueError as exc:
            raise ValueError("navigation costume image has wrong source owner: " + name) from exc
        converted = resources / "images" / namespace / relative
        if (Path(spec.get("path", "")).resolve() != converted.resolve()
                or not original.is_file() or not converted.is_file()
                or original.read_bytes() != converted.read_bytes()):
            raise ValueError("navigation costume image identity mismatch: " + namespace + "::" + name)
        return copy.deepcopy(spec)

    for selected, namespace, target_namespace, names in (
            (battle_costume, "Component_GeneralBattle", "Component_CostumeBattle", BATTLE_IMAGES),
            (shikigami_costume, "GameUi", "Component_CostumeShikigami", SHIKIGAMI_IMAGES)):
        if not selected:
            continue
        _, _, target_owner = owner(target_namespace)
        declared = {target.id for item in target_owner.body for target in item.targets
                    if isinstance(target, ast.Name)}
        for name in names:
            # Existing explicit navigation overrides are untouched for disjoint
            # assets. Ambiguous dual bindings fail closed, rather than letting
            # navigation and the callback silently choose different images.
            key = (namespace, name)
            old, variant = namespace + "::" + name, f"{name}_{selected}"
            override = tuple((asset_overrides or {}).get(key, key))
            override_used = override != key and key in graph_used
            if old not in used and not override_used:
                continue
            if variant not in declared:
                # Source hasattr(costume_assets, variant) is false. A present
                # source declaration with missing YAML/PNG is instead an error.
                skipped.append({"resource": old, "missing_source_asset": variant})
                continue
            if override_used:
                raise ValueError("navigation costume conflicts with asset_overrides: " + "::".join(key))
            before, after = image(namespace, name), image(target_namespace, variant)
            if name == "I_LOCAL":
                # replace_img(..., rp_roi_back=False): keep *old search* ROI,
                # not the themed front box. Expansion remains RuleImage's 2.
                after["roi"] = before["roi"]
                after["roi_expand"] = before["roi_expand"]
            alias = "ConfiguredNavigationCostume::" + variant
            if alias in raw.get("inline_resources", {}):
                raise ValueError("navigation costume alias already bound: " + alias)
            inline[alias], substitutions[old] = after, alias
            bound[old] = {"resource": alias, "source_asset": target_namespace + "::" + variant,
                          "preserve_back_roi": name == "I_LOCAL"}

    def replace(value):
        if isinstance(value, list):
            return [replace(child) for child in value]
        if not isinstance(value, dict):
            return value
        return {key: substitutions.get(child, child) if key == "res" and isinstance(child, str)
                else replace(child) for key, child in value.items()}

    raw["navigation"] = replace(raw["navigation"])
    for state in raw["states"]:
        state["when"] = replace(state["when"])
    if inline:
        raw.setdefault("inline_resources", {}).update(inline)
    raw["oas_navigation_costume_contract"] = {
        "battle_costume": battle_costume, "shikigami_costume": shikigami_costume,
        "source_pins": dict(PINS), "source_files": sorted(sources.files.values(), key=lambda item: item["path"]),
        "source_assets": bound, "skipped_optional_assets": skipped,
        "scope": "effective navigation/composed battle images only; no live theme switching or preset enablement",
        "identity": "pinned constructor/check_costume/config text; generated owner/literal conformance and PNG byte equality",
        "original_task_complete": False,
    }
