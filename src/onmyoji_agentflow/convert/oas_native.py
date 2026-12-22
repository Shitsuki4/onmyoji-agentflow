"""Lazy registry for the native OAS workflow converters.

The converters in this package read the already checked-out OAS source tree
and build agentflow workflow data. This module only registers their entry
points. It deliberately does not import all ``oas_*.py`` modules at import
time and it never imports or executes Python code from ``source_root``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import importlib
from typing import Any, Callable, Iterable, Mapping

from ..yamlio import load_yaml


@dataclass
class NativeConverter:
    """One lazily imported OAS candidate converter."""

    task_name: str
    module: str
    function_name: str
    workflow_name: str
    _loaded: Callable[..., Any] | None = field(default=None, init=False, repr=False)

    def load(self) -> Callable[..., Any]:
        """Import the converter module on first use and return its function."""
        if self._loaded is None:
            module = importlib.import_module(self.module)
            self._loaded = getattr(module, self.function_name)
        return self._loaded


def _snake_case(value: str) -> str:
    result: list[str] = []
    for index, char in enumerate(value):
        if char.isupper() and index:
            result.append("_")
        result.append(char.lower())
    return "".join(result)


def _converter(
    task_name: str,
    module_name: str,
    function_name: str,
    workflow_name: str | None = None,
) -> NativeConverter:
    return NativeConverter(
        task_name=task_name,
        module=f"{__package__}.{module_name}",
        function_name=function_name,
        workflow_name=workflow_name or f"oas_{_snake_case(task_name)}_natively_staged",
    )


# Keep this table declarative. In particular, constructing it must not import
# any of the converter modules so callers can inspect the registry cheaply.
OAS_NATIVE_REGISTRY: dict[str, NativeConverter] = {
    task: _converter(task, module, function, workflow)
    for task, module, function, workflow in (
        ("Hunt", "oas_boss_and_zones", "compile_hunt_candidate", "oas_hunt_natively_staged"),
        ("DemonRetreat", "oas_boss_and_zones", "compile_demon_retreat_candidate", "oas_demon_retreat_natively_staged"),
        ("TrueOrochi", "oas_boss_and_zones", "compile_true_orochi_candidate", "oas_true_orochi_natively_staged"),
        ("Secret", "oas_boss_and_zones", "compile_secret_candidate", "oas_secret_natively_staged"),
        ("BudokaiTournament", "oas_climb_and_demon", "compile_budokai_tournament_candidate", "oas_budokai_tournament_natively_staged"),
        ("ActivityShikigami", "oas_climb_and_demon", "compile_activity_shikigami_candidate", "oas_activity_shikigami_natively_staged"),
        ("FrogBoss", "oas_climb_and_demon", "compile_frog_boss_candidate", "oas_frog_boss_natively_staged"),
        ("DemonEncounter", "oas_climb_and_demon", "compile_demon_encounter_candidate", "oas_demon_encounter_natively_staged"),
        ("Delegation", "oas_daily_utilities", "compile_delegation_candidate", "oas_delegation_natively_staged"),
        ("MemoryScrolls", "oas_daily_utilities", "compile_memory_scrolls_candidate", "oas_memory_scrolls_natively_staged"),
        ("SoulsTidy", "oas_daily_utilities", "compile_souls_tidy_candidate", "oas_souls_tidy_natively_staged"),
        ("DyeTrials", "oas_dye_trials", "compile_dye_trials_candidate", "oas_dye_trials_natively_staged"),
        ("FindJade", "oas_events_and_trials", "compile_find_jade_candidate", "oas_find_jade_natively_staged"),
        ("Quiz", "oas_events_and_trials", "compile_quiz_candidate", "oas_quiz_natively_staged"),
        ("OtherWorldTwilight", "oas_events_and_trials", "compile_other_world_twilight_candidate", "oas_other_world_twilight_natively_staged"),
        ("MetaDemon", "oas_events_and_trials", "compile_meta_demon_candidate", "oas_meta_demon_natively_staged"),
        ("HeroTest", "oas_events_and_trials", "compile_hero_test_candidate", "oas_hero_test_natively_staged"),
        ("RichMan", "oas_final_four", "compile_rich_man_candidate", "oas_rich_man_natively_staged"),
        ("SixRealms", "oas_final_four", "compile_six_realms_candidate", "oas_six_realms_natively_staged"),
        ("Hyakkiyakou", "oas_final_four", "compile_hyakkiyakou_candidate", "oas_hyakkiyakou_natively_staged"),
        ("AutoCheckinBigGod", "oas_final_four", "compile_auto_checkin_big_god_candidate", "oas_auto_checkin_big_god_natively_staged"),
        ("GoryouRealm", "oas_goryou", "compile_goryou_candidate", "oas_goryou_realm_natively_staged"),
        ("GotoMain", "oas_goto_main", "compile_goto_main_candidate", "oas_goto_main_natively_staged"),
        ("FloatParade", "oas_guild_and_parade", "compile_float_parade_candidate", "oas_float_parade_natively_staged"),
        ("GuildBanquet", "oas_guild_and_parade", "compile_guild_banquet_candidate", "oas_guild_banquet_natively_staged"),
        ("GuildActivityMonitor", "oas_guild_and_parade", "compile_guild_activity_monitor_candidate", "oas_guild_activity_monitor_natively_staged"),
        ("AbyssShadows", "oas_guild_and_restart", "compile_abyss_shadows_candidate", "oas_abyss_shadows_natively_staged"),
        ("CollectiveMissions", "oas_guild_and_restart", "compile_collective_missions_candidate", "oas_collective_missions_natively_staged"),
        ("KekkaiActivation", "oas_guild_and_restart", "compile_kekkai_activation_candidate", "oas_kekkai_activation_natively_staged"),
        ("Restart", "oas_guild_and_restart", "compile_restart_candidate", "oas_restart_natively_staged"),
        ("KekkaiUtilize", "oas_kekkai_utilize", "compile_kekkai_occupied_candidate", "oas_kekkai_utilize_occupied_staged"),
        ("Pets", "oas_pets", "compile_pets_candidate", "oas_pets_natively_staged"),
        ("Duel", "oas_pvp_and_boss", "compile_duel_candidate", "oas_duel_natively_staged"),
        ("RyouToppa", "oas_pvp_and_boss", "compile_ryou_toppa_candidate", "oas_ryou_toppa_natively_staged"),
        ("RealmRaid", "oas_pvp_and_boss", "compile_realm_raid_candidate", "oas_realm_raid_natively_staged"),
        ("AreaBoss", "oas_pvp_and_boss", "compile_area_boss_candidate", "oas_area_boss_natively_staged"),
        ("WantedQuests", "oas_quests_and_explore", "compile_wanted_quests_candidate", "oas_wanted_quests_natively_staged"),
        ("BondlingFairyland", "oas_quests_and_explore", "compile_bondling_fairyland_candidate", "oas_bondling_fairyland_natively_staged"),
        ("Dokan", "oas_quests_and_explore", "compile_dokan_candidate", "oas_dokan_natively_staged"),
        ("Exploration", "oas_quests_and_explore", "compile_exploration_candidate", "oas_exploration_natively_staged"),
        ("Sougenbi", "oas_sougenbi", "compile_sougenbi_candidate", "oas_sougenbi_natively_staged"),
        ("TalismanPass", "oas_talisman", "compile_talisman_candidate", "oas_talisman_pass_natively_staged"),
        ("ExperienceYoukai", "oas_team_youkai", "compile_experience_youkai_candidate", "oas_experience_youkai_natively_staged"),
        ("GoldYoukai", "oas_team_youkai", "compile_gold_youkai_candidate", "oas_gold_youkai_natively_staged"),
        ("Tako", "oas_team_youkai", "compile_tako_candidate", "oas_tako_natively_staged"),
        ("Nian", "oas_team_youkai", "compile_nian_candidate", "oas_nian_natively_staged"),
        ("KittyShop", "oas_trifles_and_shops", "compile_kitty_shop_candidate", "oas_kitty_shop_natively_staged"),
        ("MysteryShop", "oas_trifles_and_shops", "compile_mystery_shop_candidate", "oas_mystery_shop_natively_staged"),
        ("DailyTrifles", "oas_trifles_and_shops", "compile_daily_trifles_candidate", "oas_daily_trifles_natively_staged"),
        ("WeeklyTrifles", "oas_trifles_and_shops", "compile_weekly_trifles_candidate", "oas_weekly_trifles_natively_staged"),
        ("EvoZone", "oas_zone_farming", "compile_evo_zone_candidate", "oas_evo_zone_natively_staged"),
        ("EternitySea", "oas_zone_farming", "compile_eternity_sea_candidate", "oas_eternity_sea_natively_staged"),
        ("FallenSun", "oas_zone_farming", "compile_fallen_sun_candidate", "oas_fallen_sun_natively_staged"),
        ("Orochi", "oas_zone_farming", "compile_orochi_candidate", "oas_orochi_natively_staged"),
    )
}


def native_builder_modules() -> set[str]:
    """Return the implementation modules that feed the native task registry."""
    modules = set()
    for converter in OAS_NATIVE_REGISTRY.values():
        module = getattr(converter, "module", None) or getattr(converter, "__module__", None)
        if module and module.startswith(f"{__package__}."):
            modules.add(module.rsplit(".", 1)[-1])
    return modules

# Names are the builders' actual default workflow names. A task may expose
# additional opt-in variants, which keep their own catalog entries.
OAS_NATIVE_WORKFLOWS: dict[str, str] = {
    task: converter.workflow_name for task, converter in OAS_NATIVE_REGISTRY.items()
}


def _load_workflow(value: Any) -> tuple[dict[str, Any] | str, str | None, dict[str, Any] | None]:
    """Unwrap a converter result while retaining completeness metadata."""
    metadata = None
    if isinstance(value, Mapping) and "workflow" in value:
        metadata = {key: value[key] for key in ("complete", "unsupported", "source_obligations",
                                                 "coverage", "original_task_complete") if key in value}
        value = value["workflow"]
    if isinstance(value, Mapping):
        return dict(value), value.get("name") if isinstance(value.get("name"), str) else None, metadata
    if isinstance(value, str):
        name: str | None = None
        try:
            parsed = load_yaml(value)
        except Exception:  # noqa: BLE001
            parsed = None
        if isinstance(parsed, Mapping) and isinstance(parsed.get("name"), str):
            name = parsed["name"]
        return value, name, metadata
    raise TypeError(
        "native converter must return a workflow mapping, YAML text, "
        "or a packet containing workflow"
    )


def _workflow_filename(
    task_name: str,
    converter: NativeConverter | Callable[..., Any],
    embedded_name: str | None,
) -> str:
    name = embedded_name
    if not name and isinstance(converter, NativeConverter):
        name = converter.workflow_name
    if not name:
        name = f"oas_{_snake_case(task_name)}_natively_staged"
    if isinstance(converter, NativeConverter) and name != converter.workflow_name:
        raise ValueError(f"native workflow name mismatch for {task_name}: {name}")
    if not name or any(char in name for char in ("/", "\\", "\0")) or name in (".", ".."):
        raise ValueError(f"invalid native workflow name: {name!r}")
    return name if name.endswith(".yaml") else f"{name}.yaml"


def _resolve_converter(converter: NativeConverter | Callable[..., Any]) -> Callable[..., Any]:
    return converter.load() if isinstance(converter, NativeConverter) else converter


def compile_native_candidates(
    source_root,
    resource_dir,
    *,
    calibrations=None,
    tasks: Iterable[str] | None = None,
) -> tuple[dict[str, dict[str, Any] | str], dict[str, Any]]:
    """Compile selected OAS tasks independently, or all tasks when omitted.

    The returned mapping is keyed by workflow filename and contains either a
    raw workflow mapping or the YAML text returned by a converter. A packet
    result such as ``{"workflow": raw, ...}`` is reduced to its workflow so
    packet metadata cannot be mistaken for agentflow content. ``tasks`` accepts
    registry task names, such as ``["Restart", "Pets"]``. Unknown tasks are
    reported as individual failures. An empty selection compiles nothing.
    """
    if tasks is None:
        task_names = list(OAS_NATIVE_REGISTRY)
    elif isinstance(tasks, str):
        task_names = [tasks]
    else:
        task_names = list(dict.fromkeys(tasks))
    workflow_files: dict[str, dict[str, Any] | str] = {}
    report: dict[str, Any] = {
        "total": len(task_names),
        "registered": len(OAS_NATIVE_REGISTRY),
        "succeeded": 0,
        "failed_count": 0,
        "converted": [],
        "failed": [],
        "tasks": {},
    }

    for task_name in task_names:
        task_report: dict[str, Any] = {"status": "failed"}
        try:
            if task_name not in OAS_NATIVE_REGISTRY:
                raise ValueError(f"unregistered OAS native task: {task_name}")
            converter = OAS_NATIVE_REGISTRY[task_name]
            result = _resolve_converter(converter)(
                source_root,
                resource_dir,
                calibrations=calibrations,
            )
            workflow, embedded_name, metadata = _load_workflow(result)
            if metadata is None:
                raise ValueError("native converter must return completeness metadata with complete: true")
            incomplete_reasons = []
            if metadata.get("complete") is not True:
                incomplete_reasons.append("native converter did not confirm complete: true")
            for key in ("unsupported", "source_obligations"):
                values = metadata.get(key)
                if values:
                    incomplete_reasons.append(f"{key}: {values!r}")
            if incomplete_reasons:
                raise ValueError("; ".join(incomplete_reasons))
            filename = _workflow_filename(task_name, converter, embedded_name)
            if filename in workflow_files:
                raise ValueError(f"duplicate workflow filename: {filename}")
            workflow_files[filename] = workflow
            task_report.update({"status": "succeeded", "workflow": filename})
            report["succeeded"] += 1
            report["converted"].append(task_name)
        except Exception as error:  # noqa: BLE001
            failure = {
                "task": task_name,
                "error_type": type(error).__name__,
                "error": str(error),
            }
            report["failed"].append(failure)
            report["failed_count"] += 1
            task_report.update(failure)
        report["tasks"][task_name] = task_report

    return workflow_files, report


__all__ = ["NativeConverter", "OAS_NATIVE_REGISTRY", "OAS_NATIVE_WORKFLOWS", "compile_native_candidates"]
