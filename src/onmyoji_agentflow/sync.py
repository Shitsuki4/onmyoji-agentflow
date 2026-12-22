"""Upstream sync: pull assttyys_autojs and OnmyojiAutoScript, convert them, validate, then merge or ask.

One sync (``oaf sync``) does::

    ls-remote (cheap "did upstream move?" check)
      -> shallow git fetch of each source (URLs tried in order: GitHub, then mirrors)
      -> converters: assttyys -> resources/upstream/assttyys/, OAS -> resources/upstream/oas/,
         assttyys -> built-in workflows -> resources/upstream/generated/
      -> 3-way merge of the generated workflows/resources into the user's own copies
         (base = the previous generated copy), so local repairs survive upstream updates
      -> candidate branch ``sync/...`` with every change, validated workflow by workflow
         (schema, sensitive confirmations, replay tests, optional observe + trial run on a device)
      -> merge rules: raw data nobody uses yet merges automatically; anything that changes what
         a workflow recognises or does waits for the user's approval (``oaf approve <id>``)
      -> broken workflows go to the LLM repair pipeline (same patch language and validation as
         ``supervisor.py``); without an LLM they are reported for the user
      -> optional: the LLM translates configured assttyys schemes into new workflows (always
         waits for approval, and the first real run asks again)

Every sync is recorded (upstream commits, conversion report, file-level and resource-level
diff) in the ``syncs`` table and a Markdown report under ``<home>/sync-reports/``.
``oaf sync rollback`` reverts the last merged sync on ``main``; the same upstream commits are
then skipped until upstream moves on (or ``--force``).

Licences: everything under ``resources/upstream/oas`` comes from OnmyojiAutoScript (GPL-3.0),
everything under ``resources/upstream/assttyys`` and the generated workflows from
assttyys_autojs (MIT, Copyright (c) 2019 Chaos). Each file keeps its ``source`` / ``license``
header and each source folder gets the upstream LICENSE file.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

from .errors import AgentflowError, BudgetExceeded, LLMError, WorkflowError
from .llm import image_to_data_url, parse_json_reply
from .log import logger
from .runtime import DeviceBusy, FileMutex
from .supervisor.repair import apply_ops, classify, sensitive_preserved
from .supervisor.replay import load_cases, run_cases
from .supervisor.supervisor import NEEDS_CONFIRM_MERGE, SYSTEM_PROMPT
from .workflow.schema import SENSITIVE, bundled_dir, expand_workflow, load_workflow
from .yamlio import dump_yaml, load_yaml

def _converter_version() -> str:
    """Changes whenever the converters or the workflow builder change, so a package upgrade that
    fixes generated workflows (v0.1.3: realm_raid's 未入寮 blocker) is applied by the next
    ``oaf sync`` even when upstream has no new commits. Line endings are normalised because a
    Windows git checkout may turn them into CRLF."""
    h = hashlib.sha256()
    h.update(b"selective-upstream-conversion-v2")
    for f in sorted((Path(__file__).parent / "convert").glob("*.py")):
        h.update(f.name.encode())
        h.update(f.read_bytes().replace(b"\r\n", b"\n"))
    return "1+" + h.hexdigest()[:12]


CONVERTER_VERSION = _converter_version()
UP = "resources/upstream"
GEN = f"{UP}/generated"
MANIFEST = f"{UP}/upstream.yaml"
NOTICE = f"{UP}/NOTICE.md"
SYNC_WORKFLOW = "upstream-sync"
KIND_ORDER = {"data": 0, "params": 1, "recognition": 2, "workflow": 3}
SOURCE_INFO = {
    "assttyys": {"label": "assttyys_autojs", "license": "MIT", "copyright": "Copyright (c) 2019 Chaos",
                 "home": "https://github.com/zzliux/assttyys_autojs"},
    "oas": {"label": "OnmyojiAutoScript", "license": "GPL-3.0", "copyright": "OnmyojiAutoScript contributors",
            "home": "https://github.com/nearaura/OnmyojiAutoScript"},
}
LOCAL_DIR_NAMES = {"assttyys": ("assttyys_autojs", "assttyys"), "oas": ("OnmyojiAutoScript", "oas")}

SYNC_REPAIR_PROMPT = SYSTEM_PROMPT.replace(
    "一次运行失败了。请根据截图、失败信息和各状态的匹配情况，给出最小的修复。",
    "上游项目（assttyys_autojs / OnmyojiAutoScript）更新后，这个工作流在新的识别资源下通不过验证。"
    "请根据报错、回放测试结果、它用到的资源前后差异（以及截图，如果有），给出最小的修复。")

TRANSLATE_PROMPT = """你把 assttyys_autojs（auto.js 版阴阳师脚本）的一个方案翻译成本项目的 YAML 工作流（format: 1）。
格式要点：
- 顶层：format: 1, name, title, resources: [upstream/assttyys/colors.yaml], similarity: 93,
  params: {名字: {default: 值, min, max, desc}}, vars: {计数变量: 0}, limits: {timeout_s, unknown_timeout_s,
  stuck_timeout_s, no_progress_timeout_s, max_repeat}, stop_when: "表达式", states: [...]
- 每个状态：{id, desc, when: 条件, do: [动作...], progress: true/false, sensitive: 可选}
- 条件只能是以下之一：{colors: [[x, y, "#rrggbb"], ...]}（多点比色）、{res: 资源名}、{find: find_colors资源名}、
  {expr: "runs >= max_runs"}、{all: [...]}、{any: [...]}、{not: {...}}
- 动作只能是以下之一：{click: [x1,y1,x2,y2], delay: 毫秒}、{click_random: [[x1,y1,x2,y2], ...]}、{click_found: true}、
  {swipe: {from: [..4..], to: [..4..]}}、{back: true}、{wait: 毫秒}、{set: {变量: 表达式}}、{inc: 变量}、
  {stop: "原因"}、{fail: "原因"}、{confirm: 花勾玉|抽卡|购买|出售|分解}、{log: "文字"}
- 坐标是 1280x720；颜色、坐标照抄给你的转换结果（detect_points / oper.rect），不要编造。
- 不能写任何代码。auto.js 里的自定义逻辑（operatorFunc）只能用计数变量、表达式和状态顺序表达；
  表达不了的就省掉并在 notes 里说明。
- 涉及花勾玉、抽卡、购买、出售、分解的状态必须加 sensitive（值为对应词），点击前加 {confirm: 对应词}。
只输出 JSON：{"workflow": {...工作流...}, "notes": "中文说明：翻译了什么、省掉了什么"}"""


class SyncError(AgentflowError):
    pass


@dataclass
class Fetched:
    name: str
    path: Path
    commit: str
    url: str
    commit_time: str = ""


@dataclass
class SyncResult:
    id: int
    status: str
    message: str
    report_path: str | None = None
    change_ids: list = field(default_factory=list)
    details: dict = field(default_factory=dict)


# ------------------------------------------------------------------ git helpers
def _git(args: list, cwd: Path | None = None, timeout: float = 900) -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, env=env)


def _last_line(text: str) -> str:
    lines = [x for x in (text or "").strip().splitlines() if x.strip()]
    return lines[-1] if lines else ""


def remote_head(spec: dict, timeout: float = 60) -> tuple[str | None, str | None]:
    """(commit, url) of the configured branch, trying each URL; (None, None) when none answers."""
    for url in spec.get("urls") or []:
        try:
            r = _git(["ls-remote", url, f"refs/heads/{spec.get('branch', 'master')}"], timeout=timeout)
        except subprocess.TimeoutExpired:
            continue
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.split()[0], url
    return None, None


def fetch_source(name: str, spec: dict, cache: Path, timeout: float = 900) -> Fetched:
    """Shallow-fetch ``spec['branch']`` into ``cache/name`` from the first URL that works."""
    if shutil.which("git") is None:
        raise SyncError("需要安装 git（https://git-scm.com/）才能同步上游")
    repo = cache / name
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").exists():
        _git(["init", "-q"], repo)
    branch = spec.get("branch", "master")
    errors = []
    for url in spec.get("urls") or []:
        try:
            r = _git(["fetch", "-q", "--depth", "1", "--no-tags", "--force", url,
                      f"+refs/heads/{branch}:refs/remotes/upstream/{branch}"], repo, timeout)
        except subprocess.TimeoutExpired:
            errors.append(f"{url}：超过 {timeout:.0f} 秒没拉完")
            continue
        if r.returncode != 0:
            errors.append(f"{url}：{_last_line(r.stderr) or '拉取失败'}")
            continue
        co = _git(["checkout", "-q", "--force", "--detach", f"refs/remotes/upstream/{branch}"], repo, 300)
        if co.returncode != 0:
            errors.append(f"{url}：检出失败 {_last_line(co.stderr)}")
            continue
        _git(["clean", "-fdxq"], repo, 300)
        commit = _git(["rev-parse", "HEAD"], repo, 60).stdout.strip()
        ctime = _git(["log", "-1", "--format=%cI"], repo, 60).stdout.strip()
        return Fetched(name, repo, commit, url, ctime)
    raise SyncError(f"{SOURCE_INFO[name]['label']} 所有源都拉取失败：" + "；".join(errors or ["没有配置 urls"]))


def local_source(name: str, path: Path) -> Fetched:
    """Use an existing checkout (``--from``): no network."""
    path = Path(path)
    commit = "local"
    if shutil.which("git"):
        r = _git(["rev-parse", "HEAD"], path, 60)
        if r.returncode == 0 and r.stdout.strip():
            commit = r.stdout.strip()
    return Fetched(name, path, commit, str(path))


def find_local_sources(folder: Path) -> dict[str, Path]:
    """``folder`` holds the two checkouts (assttyys_autojs/ and OnmyojiAutoScript/), or is one of them."""
    folder = Path(folder)
    out = {}
    for name, names in LOCAL_DIR_NAMES.items():
        for n in names:
            if (folder / n).is_dir():
                out[name] = folder / n
                break
    if not out:
        if (folder / "src" / "common" / "funcList").is_dir():
            out["assttyys"] = folder
        elif (folder / "tasks").is_dir():
            out["oas"] = folder
    return out


# ------------------------------------------------------------------ conversion
def _copy_license(src_root: Path, dest: Path, name: str) -> None:
    for cand in ("LICENSE", "LICENSE.txt", "LICENSE.md", "COPYING"):
        if (src_root / cand).is_file():
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_root / cand, dest / "LICENSE")
            return
    info = SOURCE_INFO[name]
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "LICENSE").write_text(f"{info['label']} - {info['license']} - {info['copyright']}\n{info['home']}\n",
                                  encoding="utf-8")


def _accepts_keyword(function, name: str) -> bool:
    try:
        parameters = inspect.signature(function).parameters.values()
    except (TypeError, ValueError):
        return True
    return any(parameter.name == name or parameter.kind == inspect.Parameter.VAR_KEYWORD
               for parameter in parameters)


def _catalog_entries(previous: Path | None, source: str) -> dict[str, dict]:
    if previous is None:
        return {}
    path = Path(previous) / UP / source / "programs" / "index.yaml"
    document = load_yaml(path) if path.is_file() else {}
    return {entry["id"]: entry for entry in (document or {}).get("entries") or []
            if isinstance(entry, dict) and entry.get("id")}


def _copy_assttyys_previous_funcs(previous: Path | None, source_root: Path, destination: Path,
                                  catalog: dict[str, dict]) -> tuple[set[int], set[int]]:
    from .convert.programs import assttyys_builder_fingerprint, assttyys_func_fingerprint
    from .convert.assttyys import convert_colors
    color_definitions = convert_colors(source_root / "src" / "common")
    color_names = set(color_definitions)
    current = {}
    for script in sorted((source_root / "src" / "common" / "funcList").glob("*.ts")):
        match = re.search(r"\bid\s*=\s*(\d+)\s*;", script.read_text(encoding="utf-8-sig"))
        if match:
            current[int(match[1])] = script
    changed, unchanged = set(), set()
    old_ids = {int(key.split(":")[-1]) for key in catalog if key.startswith("assttyys:func:")
               and "#" not in key and key.split(":")[-1].isdigit()}
    deleted = old_ids - set(current)
    changed.update(deleted)
    old_root = Path(previous) / UP / "assttyys" if previous else None
    for fid, script in current.items():
        old = catalog.get(f"assttyys:func:{fid:03d}") or {}
        fingerprint = hashlib.sha256(
            (assttyys_func_fingerprint(source_root, script, color_names, color_definitions) + ":"
             + assttyys_builder_fingerprint()).encode()).hexdigest()
        if previous and old.get("input_fingerprint") == fingerprint:
            old_path = old_root / "funcs" / f"{fid:03d}.yaml"
            if old_path.is_file():
                target = destination / "funcs" / old_path.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(old_path, target)
                unchanged.add(fid)
                continue
        changed.add(fid)
    return changed, unchanged


def _copy_oas_previous_tasks(previous: Path | None, source_root: Path, destination: Path,
                              catalog: dict[str, dict]) -> tuple[list[str], list[str], bool]:
    from .convert.oas import task_candidates
    from .convert.programs import oas_navigation_fingerprint, oas_task_fingerprint
    current, selected, unchanged = [], [], []
    old_root = Path(previous) / UP / "oas" if previous else None
    tasks_dir = source_root / "tasks"
    for task_dir, name in task_candidates(tasks_dir):
        if not any(task_dir.rglob("*.json")):
            continue
        current.append(name)
        old = catalog.get(f"oas:{name}") or {}
        fingerprint = oas_task_fingerprint(source_root, task_dir, old.get("resource_files") or [])
        if previous and old.get("input_fingerprint") == fingerprint:
            old_yaml = old_root / f"{name}.yaml"
            old_images = old_root / "images" / name
            if old_yaml.is_file():
                target = destination / old_yaml.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(old_yaml, target)
                if old_images.is_dir():
                    shutil.copytree(old_images, destination / "images" / name, dirs_exist_ok=True)
                unchanged.append(name)
                continue
        selected.append(name)
    current_nav_available = any((tasks_dir / "GameUi" / filename).is_file()
                                for filename in ("default_pages.py", "page.py"))
    old_nav_available = bool(previous and (Path(previous) / UP / "oas" / "navigation.yaml").is_file())
    navigation_entry = next((entry for entry in catalog.values() if entry.get("navigation_fingerprint")), None)
    navigation_changed = current_nav_available != old_nav_available
    if current_nav_available and old_nav_available:
        navigation_changed = (not navigation_entry or
                              navigation_entry.get("navigation_fingerprint") != oas_navigation_fingerprint(source_root))
    if previous and old_nav_available and not navigation_changed:
        old_navigation = Path(previous) / UP / "oas" / "navigation.yaml"
        target_navigation = destination / "navigation.yaml"
        target_navigation.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(old_navigation, target_navigation)
    return selected, unchanged, navigation_changed


def convert_sources(fetched: dict[str, Fetched], out: Path, *, previous: Path | None = None) -> tuple[dict, list[str], dict]:
    """Run the converters into ``out`` (a workspace-shaped folder).

    Returns (replaced prefixes -> source name, errors, report). A prefix is only replaced when its
    converter succeeded; everything else keeps the version on main."""
    from .convert import assttyys, oas
    from .convert.build_mvp import BUILDERS, build_all, changed_generated_names
    prefixes: dict[str, str] = {}
    errors: list[str] = []
    report: dict = {}
    if "assttyys" in fetched:
        src = fetched["assttyys"].path
        dest = out / UP / "assttyys"
        try:
            old_catalog = _catalog_entries(previous, "assttyys")
            changed_funcs, unchanged_funcs = _copy_assttyys_previous_funcs(previous, src, dest, old_catalog)
            convert_kwargs = {"func_ids": changed_funcs} if _accepts_keyword(assttyys.convert, "func_ids") else {}
            r = assttyys.convert(src, dest, **convert_kwargs)
            funcs_dir = dest / "funcs"
            current_ids = {int(match.group(1)) for path in (src / "src/common/funcList").glob("*.ts")
                           if (match := re.search(r"\bid\s*=\s*(\d+)\s*;",
                                                  path.read_text(encoding="utf-8-sig")))}
            for old_path in list(funcs_dir.glob("*.yaml")) if funcs_dir.is_dir() else []:
                if old_path.stem.isdigit() and int(old_path.stem) not in current_ids:
                    old_path.unlink()
            r["converted_funcs"] = r["funcs"]
            r["funcs"] = len(current_ids)
            r["unchanged_funcs"] = sorted(unchanged_funcs)
            r["converted_func_ids"] = sorted(changed_funcs & current_ids)
            r["needs_translation"] = []
            r["parse_errors"] = []
            r["unknown_refs"] = []
            r["unsupported"] = []
            for func_path in sorted(funcs_dir.glob("*.yaml")) if funcs_dir.is_dir() else []:
                func = load_yaml(func_path) or {}
                prefix = f"{int(func.get('id', func_path.stem)):03d}"
                if func.get("needs_translation"):
                    r["needs_translation"].append(f"{int(func['id']):03d} {func.get('name', func_path.stem)}")
                if func.get("parse_error"):
                    r["parse_errors"].append(f"{prefix}: {func['parse_error']}")
                if func.get("config_error"):
                    r["parse_errors"].append(f"{prefix} config: {func['config_error']}")
                r["unsupported"].extend(f"{prefix}: {message}" for message in func.get("unsupported") or [])
                for operator in func.get("operators") or []:
                    if operator.get("unknown_ref"):
                        r["unknown_refs"].append(
                            f"{prefix} operator {operator.get('index', '?')}: {operator['unknown_ref']}")
            from .convert.programs import build_catalog
            r["programs"] = build_catalog("assttyys", src, dest, fetched["assttyys"].commit,
                                             previous=previous)
            _copy_license(src, dest, "assttyys")
            report["assttyys"] = r
            prefixes[f"{UP}/assttyys/"] = "assttyys"
        except Exception as e:  # noqa: BLE001 - any converter bug is reported, never fatal
            errors.append(f"assttyys 转换失败：{type(e).__name__}: {e}")
            report["assttyys_traceback"] = traceback.format_exc()[-3000:]
        if f"{UP}/assttyys/" in prefixes:
            gen = out / GEN
            try:
                old_colors = load_yaml(Path(previous) / UP / "assttyys" / "colors.yaml") if (
                    previous and (Path(previous) / UP / "assttyys" / "colors.yaml").is_file()) else {}
                old_schemes = load_yaml(Path(previous) / UP / "assttyys" / "schemes.yaml") if (
                    previous and (Path(previous) / UP / "assttyys" / "schemes.yaml").is_file()) else {}
                new_colors = load_yaml(dest / "colors.yaml") or {}
                new_schemes = load_yaml(dest / "schemes.yaml") or {}
                changed_color_names = {name for name, value in (new_colors.get("resources") or {}).items()
                                       if value != ((old_colors or {}).get("resources") or {}).get(name)}
                changed_color_names.update(set(((old_colors or {}).get("resources") or {})) -
                                           set((new_colors.get("resources") or {})))
                old_scheme_map = (old_schemes or {}).get("schemes") or {}
                new_scheme_map = (new_schemes or {}).get("schemes") or {}
                changed_funcs.update(fid for scheme in set(old_scheme_map) | set(new_scheme_map)
                                     if old_scheme_map.get(scheme) != new_scheme_map.get(scheme)
                                     for fid in (*old_scheme_map.get(scheme, []), *new_scheme_map.get(scheme, [])))
                color_changed_funcs = {int(match.group(1))
                                       for script in (src / "src/common/funcList").glob("*.ts")
                                       if (match := re.search(r"\bid\s*=\s*(\d+)\s*;",
                                                              script.read_text(encoding="utf-8-sig")))
                                       and any(name in script.read_text(encoding="utf-8-sig")
                                               for name in changed_color_names)}
                changed_funcs.update(color_changed_funcs)
                # A changed recognition name may be used by any component. The
                # generated catalog records those references in each func YAML.
                old_generated = Path(previous) / GEN / "workflows" if previous else None
                if old_generated and old_generated.is_dir():
                    for old_path in old_generated.glob("*.yaml"):
                        target = gen / "workflows" / old_path.name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(old_path, target)
                else:
                    from .workflow.schema import bundled_dir
                    for old_path in (bundled_dir() / "workflows").glob("*.yaml"):
                        target = gen / "workflows" / old_path.name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(old_path, target)
                from .workflow.schema import bundled_dir
                bundled_workflows = bundled_dir() / "workflows"
                for name in BUILDERS:
                    target = gen / "workflows" / f"{name}.yaml"
                    fallback = bundled_workflows / target.name
                    if not target.is_file() and fallback.is_file():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(fallback, target)
                has_generated_baseline = bool(old_generated and old_generated.is_dir()
                                              and all((old_generated / f"{name}.yaml").is_file()
                                                      for name in BUILDERS))
                old_version_stale = any(
                    (load_yaml(old_generated / f"{name}.yaml") or {}).get("source", {}).get("converter_version")
                    != CONVERTER_VERSION
                    for name in BUILDERS
                    if old_generated and old_generated.is_dir() and (old_generated / f"{name}.yaml").is_file())
                if previous:
                    old_catalog = _catalog_entries(Path(previous), "assttyys")
                    new_catalog = load_yaml(dest / "programs" / "index.yaml") or {}
                    old_entry = next((entry for entry in old_catalog.values()
                                      if entry.get("kind") == "component"), None)
                    new_entry = next((entry for entry in new_catalog.get("entries", [])
                                      if entry.get("kind") == "component"), None)
                    if old_entry and new_entry and old_entry.get("input_fingerprint") != new_entry.get("input_fingerprint"):
                        from .convert.programs import assttyys_builder_fingerprint
                        current_builder = assttyys_builder_fingerprint()
                        old_builder = old_entry.get("builder_fingerprint")
                        if old_builder and old_builder != current_builder:
                            old_version_stale = True
                if old_version_stale:
                    changed_funcs.update(current_ids)
                builder_names = (sorted(BUILDERS) if old_version_stale or not has_generated_baseline else
                                 sorted(changed_generated_names(changed_funcs, changed_color_names)))
                # The workflow resource list is shared, but color definitions
                # are pruned by the resource freezer. Rebuild a workflow when
                # one of its referenced colors changed.
                if changed_color_names and has_generated_baseline and not old_version_stale:
                    from .convert.build_mvp import builder_color_dependencies
                    color_affected = {name for name, resources in builder_color_dependencies(dest).items()
                                      if resources & changed_color_names}
                    builder_names = sorted(set(builder_names) | color_affected)
                built = build_all(dest, gen / "workflows", names=builder_names,
                                  existing=bool(old_generated and old_generated.is_dir()))
                (gen / "resources" / "assttyys").mkdir(parents=True, exist_ok=True)
                for fn in ("colors.yaml", "schemes.yaml"):
                    shutil.copyfile(dest / fn, gen / "resources" / "assttyys" / fn)
                # Each source owns its own generated files. A single-source
                # sync must never replace another source's generated tree.
                for path in built:
                    prefixes[path.relative_to(out).as_posix()] = "assttyys"
                prefixes[f"{GEN}/resources/assttyys/"] = "assttyys"
            except Exception as e:  # noqa: BLE001
                errors.append(f"根据 assttyys 生成内置工作流失败（上游的功能编号或结构变了）：{type(e).__name__}: {e}")
                report["build_traceback"] = traceback.format_exc()[-3000:]
                # Keep the shipped recognition catalog when the fetched
                # checkout is incomplete and cannot regenerate its workflows.
                # The newly converted entries still win, while omitted entries
                # remain available to the installed workflows.
                new_colors = load_yaml(dest / "colors.yaml") or {}
                old_entries = {}
                old_color_paths = []
                if previous is not None:
                    old_color_paths.extend([Path(previous) / UP / "assttyys" / "colors.yaml",
                                            Path(previous) / "resources" / "assttyys" / "colors.yaml"])
                old_color_paths.append(bundled_dir() / "resources" / "assttyys" / "colors.yaml")
                for old_colors_path in old_color_paths:
                    if old_colors_path.is_file():
                        old_entries.update((load_yaml(old_colors_path) or {}).get("resources") or {})
                new_entries = new_colors.get("resources") or {}
                if old_entries:
                    new_colors["resources"] = {**old_entries, **new_entries}
                    (dest / "colors.yaml").write_text(dump_yaml(new_colors), encoding="utf-8")
                    generated_resources = gen / "resources" / "assttyys"
                    generated_resources.mkdir(parents=True, exist_ok=True)
                    for filename in ("colors.yaml", "schemes.yaml"):
                        source_file = dest / filename if filename == "colors.yaml" else dest / filename
                        if source_file.is_file():
                            shutil.copyfile(source_file, generated_resources / filename)
                    prefixes[f"{GEN}/resources/assttyys/"] = "assttyys"
                    if previous is not None:
                        old_workflows = Path(previous) / GEN / "workflows"
                        if not old_workflows.is_dir():
                            old_workflows = bundled_dir() / "workflows"
                        if old_workflows.is_dir():
                            for path in old_workflows.glob("*.yaml"):
                                target = gen / "workflows" / path.name
                                target.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copyfile(path, target)
                                prefixes[target.relative_to(out).as_posix()] = "assttyys"
    if "oas" in fetched:
        src = fetched["oas"].path
        dest = out / UP / "oas"
        try:
            old_catalog = _catalog_entries(previous, "oas")
            selected_tasks, unchanged_tasks, navigation_changed = _copy_oas_previous_tasks(
                previous, src, dest, old_catalog)
            convert_kwargs = {}
            if _accepts_keyword(oas.convert, "tasks"):
                convert_kwargs["tasks"] = selected_tasks
            if _accepts_keyword(oas.convert, "navigation"):
                # A new workspace needs a baseline even when navigation source
                # is absent. Otherwise the bundled file is copied as the old
                # output and no navigation artifact is ever generated.
                convert_kwargs["navigation"] = navigation_changed or previous is None
            if navigation_changed and not convert_kwargs.get("navigation", True):
                stale_navigation = dest / "navigation.yaml"
                if stale_navigation.exists():
                    stale_navigation.unlink()
            r = oas.convert(src, dest, **convert_kwargs)
            r["unchanged_tasks"] = sorted(unchanged_tasks)
            previous_report_path = previous / UP / "oas" / "report.json" if previous else None
            previous_report = load_yaml(previous_report_path) if previous_report_path and previous_report_path.is_file() else {}
            for task in unchanged_tasks:
                old_task = (previous_report or {}).get("tasks", {}).get(task)
                if old_task and old_task.get("status") in ("incomplete", "failed"):
                    r.setdefault("tasks", {})[task] = old_task
            incomplete_tasks = {name: item for name, item in r.get("tasks", {}).items()
                                if item.get("status") in ("incomplete", "failed")}
            # Do not replace previously published task assets with a partial
            # conversion. A prior incomplete report is also a hard stop because
            # its retained files may already be partial legacy artifacts.
            previous_tasks = (previous_report or {}).get("tasks", {})
            for task, item in incomplete_tasks.items():
                old_root = previous / UP / "oas" if previous else None
                old_yaml = old_root / f"{task}.yaml" if old_root else None
                old_images = old_root / "images" / task if old_root else None
                previous_item = previous_tasks.get(task) or {}
                previous_incomplete = (previous_item.get("status") in ("incomplete", "failed")
                                       or previous_item.get("complete") is False)
                if old_yaml and old_yaml.is_file() and not previous_incomplete:
                    target_yaml = dest / old_yaml.name
                    target_yaml.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(old_yaml, target_yaml)
                    current_images = dest / "images" / task
                    if current_images.exists():
                        shutil.rmtree(current_images)
                    if old_images and old_images.is_dir():
                        shutil.copytree(old_images, current_images, dirs_exist_ok=True)
                    item["publication"] = "previous"
                else:
                    partial_yaml = dest / f"{task}.yaml"
                    if partial_yaml.exists():
                        partial_yaml.unlink()
                    current_images = dest / "images" / task
                    if current_images.exists():
                        shutil.rmtree(current_images)
                    item["publication"] = "blocked"
            (dest / "report.json").write_text(
                json.dumps({"tasks": r.get("tasks", {}), "navigation": r.get("navigation")},
                           ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            from .convert.programs import build_catalog
            programs = build_catalog("oas", src, dest, fetched["oas"].commit, previous=previous)
            from .convert.oas_native import OAS_NATIVE_REGISTRY, compile_native_candidates
            catalog = load_yaml(dest / "programs" / "index.yaml") or {}
            from .convert.programs import oas_navigation_fingerprint
            navigation_entry_fingerprint = (
                oas_navigation_fingerprint(src)
                if (dest / "navigation.yaml").is_file() else None
            )
            by_task = {entry["id"].split(":", 1)[1]: entry for entry in catalog.get("entries") or []
                       if "#" not in entry["id"]}
            selected, unchanged, blocked = [], [], []
            for task, entry in by_task.items():
                if task not in OAS_NATIVE_REGISTRY:
                    continue
                if entry.get("conversion_status") == "incomplete":
                    blocked.append(task)
                    continue
                path = previous / "workflows" / f"{entry['workflow']}.yaml" if previous else None
                old_source = ((load_yaml(path) or {}).get("source") or {}) if path and path.is_file() else {}
                navigation_stale = (
                    any(Path(ref).name == "navigation.yaml" for ref in entry.get("resource_files", []))
                    and entry.get("navigation_fingerprint") != navigation_entry_fingerprint
                )
                if (not navigation_stale and old_source.get("fingerprint") == entry["fingerprint"]
                        and old_source.get("converter_version") == CONVERTER_VERSION):
                    unchanged.append(task)
                else:
                    selected.append(task)
            if previous is None and not selected:
                selected = [task for task in by_task if task in OAS_NATIVE_REGISTRY
                            and not (by_task[task].get("conversion_status") == "incomplete")]
            native_files, native_report = compile_native_candidates(src, dest, tasks=selected)
            native_report["unchanged_tasks"] = unchanged
            native_report["blocked_tasks"] = blocked
            from .releases import freeze_resources
            release_cache = {}
            release_root = previous / "resources" / "releases" if previous else None
            if release_root is not None and release_root.is_dir():
                for release_file in release_root.rglob("*"):
                    if release_file.is_file():
                        target = out / "resources" / "releases" / release_file.relative_to(release_root)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(release_file, target)
            for task in native_report["converted"][:]:
                task_report = native_report["tasks"][task]
                filename = task_report["workflow"]
                entry = by_task[task]
                try:
                    raw = native_files[filename]
                    raw = load_yaml(raw) if isinstance(raw, str) else raw
                    if raw.get("name") != entry["workflow"] or Path(filename).name != filename:
                        raise ValueError(f"native workflow name disagrees with catalog {task}")
                    raw["source"] = {"origin": "oas", "entry_id": entry["id"],
                                      "fingerprint": entry["fingerprint"], "commit": fetched["oas"].commit,
                                      "source_objects": entry.get("source_objects", {}),
                                      "source_files": entry.get("files", []),
                                      "entry_files": entry.get("entry_files", []),
                                      "resource_files": entry.get("resource_files", []),
                                      "license": "GPL-3.0", "translated_by": "native",
                                      "converter_version": CONVERTER_VERSION, "verification": "structural"}
                    snapshot_files = freeze_resources(raw, out, cache=release_cache)
                    load_workflow(raw, [out / "resources"])
                    workflow_path = out / GEN / "workflows" / filename
                    workflow_path.parent.mkdir(parents=True, exist_ok=True)
                    workflow_path.write_text(dump_yaml(raw), encoding="utf-8")
                    prefixes[workflow_path.relative_to(out).as_posix()] = "oas"
                    for rel in snapshot_files:
                        prefixes[rel] = "oas"
                    for ref in raw.get("resources") or []:
                        if not ref.startswith("releases/"):
                            continue
                        frozen_prefix = f"resources/{ref.rsplit('/', 1)[0]}/"
                        for rel in _tree_files(out, frozen_prefix):
                            prefixes[rel] = "oas"
                except Exception as error:  # isolate a single builder's output
                    failure = {"task": task, "error_type": type(error).__name__, "error": str(error)}
                    native_report["converted"].remove(task)
                    native_report["succeeded"] -= 1
                    native_report["failed_count"] += 1
                    native_report["failed"].append(failure)
                    task_report.update(status="failed", **failure)
            for task in native_report["converted"]:
                filename = native_report["tasks"][task]["workflow"]
                workflow_path = out / GEN / "workflows" / filename
                generated_relative = f"{GEN}/workflows/{filename}"
                if not workflow_path.is_file():
                    continue
                previous_workflow = previous / "workflows" / filename if previous else None
                if previous_workflow and previous_workflow.is_file():
                    # Preserve user edits with a structural three-way merge.
                    # The generated baseline is still replaced by the fresh
                    # compiler result for the next synchronization.
                    base_relative = f"{GEN}/workflows/{filename}"
                    base_bytes = previous / base_relative
                    base = base_bytes.read_bytes() if base_bytes.is_file() else previous_workflow.read_bytes()
                    merged, conflict = merge_workflow3(previous_workflow.read_bytes(), base,
                                                       workflow_path.read_bytes())
                    if conflict:
                        native_report["failed"].append({"task": task, "error_type": "WorkflowConflict",
                                                         "error": "local workflow edits conflict with upstream"})
                        native_report["failed_count"] += 1
                        native_report["succeeded"] -= 1
                        native_report["converted"].remove(task)
                        native_report["tasks"][task].update(status="failed", error="local workflow conflict")
                        continue
                    public_path = out / "workflows" / filename
                    public_path.parent.mkdir(parents=True, exist_ok=True)
                    public_path.write_bytes(merged)
                else:
                    public_path = out / "workflows" / filename
                    public_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(workflow_path, public_path)
                prefixes[public_path.relative_to(out).as_posix()] = "oas"
            summary = {"tasks": len(by_task), "converted_tasks": sorted(r["tasks"]),
                       "resources": sum(t["resources"] for t in r["tasks"].values()),
                       "navigation": r.get("navigation"), "programs": programs,
                       "unchanged_tasks": sorted(unchanged_tasks),
                        "incomplete_tasks": incomplete_tasks,
                       "native_registry_size": native_report.get("registered", native_report.get("total", 0)),
                       "native": {"succeeded": native_report.get("succeeded", 0),
                                  "failed_count": native_report.get("failed_count", 0),
                                  "converted": native_report.get("converted", []),
                                  "failed": native_report.get("failed", []),
                                  "unchanged_tasks": native_report.get("unchanged_tasks", [])}}
            # Keep the committed conversion artifact deterministic. Native
            # run outcomes such as converted/unchanged/failed belong in the
            # per-sync report, not in upstream resources where they create a
            # fake diff on every poll.
            stable_report = {"tasks": r["tasks"], "navigation": r.get("navigation")}
            (dest / "report.json").write_text(json.dumps(stable_report, ensure_ascii=False,
                                                         indent=2, default=str), encoding="utf-8")
            _copy_license(src, dest, "oas")
            report["oas"] = summary
            prefixes[f"{UP}/oas/"] = "oas"
        except Exception as e:  # noqa: BLE001
            errors.append(f"OAS 转换失败：{type(e).__name__}: {e}")
            report["oas_traceback"] = traceback.format_exc()[-3000:]
    return prefixes, errors, report


def _tree_files(root: Path, prefix: str) -> dict[str, bytes]:
    base = root / prefix
    out = {}
    if base.is_file():
        out[base.relative_to(root).as_posix()] = base.read_bytes()
    elif base.is_dir():
        for p in sorted(base.rglob("*")):
            if p.is_file():
                out[p.relative_to(root).as_posix()] = p.read_bytes()
    return out


def merge3(ours: bytes | None, base: bytes | None, theirs: bytes | None) -> tuple[bytes | None, bool]:
    """Three-way merge of one file. Returns (result, conflict). On conflict the local version wins."""
    if ours == base:
        return theirs, False
    if theirs == base or ours == theirs:
        return ours, False
    if ours is None or base is None or theirs is None:
        return ours, True
    with tempfile.TemporaryDirectory(prefix="oaf-merge-") as d:
        paths = []
        for n, data in (("ours", ours), ("base", base), ("theirs", theirs)):
            p = Path(d) / n
            p.write_bytes(data)
            paths.append(str(p))
        r = subprocess.run(["git", "merge-file", "-p", "-q", *paths], capture_output=True)
        if r.returncode == 0:
            return r.stdout, False
    return ours, True


def merge_workflow3(ours: bytes | None, base: bytes | None, theirs: bytes | None) -> tuple[bytes | None, bool]:
    """Merge workflow YAML structurally so harmless formatting does not conflict."""
    if ours == base:
        return theirs, False
    if theirs == base or ours == theirs:
        return ours, False
    if ours is None or base is None or theirs is None:
        return ours, True
    try:
        ours_doc, base_doc, theirs_doc = map(lambda value: load_yaml(value.decode("utf-8")),
                                             (ours, base, theirs))
    except (UnicodeError, ValueError):
        return merge3(ours, base, theirs)
    if not all(isinstance(doc, dict) for doc in (ours_doc, base_doc, theirs_doc)):
        return merge3(ours, base, theirs)
    merged = {}
    for key in dict.fromkeys((*base_doc, *ours_doc, *theirs_doc)):
        before, local, upstream = base_doc.get(key), ours_doc.get(key), theirs_doc.get(key)
        if local == before:
            merged[key] = upstream
        elif upstream == before or local == upstream:
            merged[key] = local
        else:
            return ours, True
    return dump_yaml(merged).encode("utf-8"), False


# ------------------------------------------------------------------ diffs
def _yaml_bytes(data: bytes | None):
    if data is None:
        return None
    try:
        import yaml
        return yaml.safe_load(data.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _res_key(item) -> str:
    if isinstance(item, (str, int, float, bool)) or item is None:
        return str(item)
    return json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)


def _res_map(doc: dict) -> dict:
    """Name -> spec for everything a document declares as resources.

    Resource files carry a ``resources:`` *mapping*; workflows carry a ``resources:`` *list* of
    file references plus an optional ``inline_resources:`` mapping. Both shapes are handled.
    """
    out: dict = {}
    res = doc.get("resources")
    if isinstance(res, dict):
        out.update({str(k): v for k, v in res.items()})
    elif isinstance(res, (list, tuple)):
        for item in res:
            out[_res_key(item)] = item
    inline = doc.get("inline_resources")
    if isinstance(inline, dict):
        out.update({str(k): v for k, v in inline.items()})
    return out


def resource_diff(old: bytes | None, new: bytes | None) -> dict:
    """Name-level diff of the resources a document declares (resource file or workflow)."""
    o, n = _yaml_bytes(old), _yaml_bytes(new)
    if not (isinstance(o, dict) and isinstance(n, dict)):
        return {}
    keys = ("resources", "inline_resources")
    if not any(k in o or k in n for k in keys):
        return {}
    ro, rn = _res_map(o), _res_map(n)
    return {"added": sorted(set(rn) - set(ro)), "removed": sorted(set(ro) - set(rn)),
            "changed": sorted(k for k in set(ro) & set(rn) if ro[k] != rn[k])}


def summarize_changes(changes: dict[str, bytes | None], old: dict[str, bytes | None]) -> dict:
    out: dict = {"files": {"added": [], "removed": [], "modified": []}, "resources": {}, "funcs_changed": [],
                 "images": {"added": 0, "removed": 0, "modified": 0}}
    for rel in sorted(changes):
        new, before = changes[rel], old.get(rel)
        state = "added" if before is None else ("removed" if new is None else "modified")
        out["files"][state].append(rel)
        if rel.endswith(".png"):
            out["images"][state] += 1
        elif rel.startswith(f"{UP}/assttyys/funcs/"):
            out["funcs_changed"].append(Path(rel).stem)
        elif rel.endswith(".yaml"):
            d = resource_diff(before, new)
            if d and any(d.values()):
                out["resources"][rel] = d
    return out


def _resource_names_used(raw: dict) -> set[str]:
    names: set[str] = set()

    def cond(c):
        if not isinstance(c, dict):
            return
        for k in ("res", "find", "image", "ocr"):
            if isinstance(c.get(k), str):
                names.add(c[k])
        for key in ("find_near", "find_column"):
            match = c.get(key)
            if isinstance(match, dict):
                names.update(match[field] for field in ("target", "reference") if isinstance(match.get(field), str))
        for k in ("all", "any"):
            for sub in c.get(k) or []:
                cond(sub)
        if "not" in c:
            cond(c["not"])
    for st in raw.get("states") or []:
        cond(st.get("when"))
        for a in st.get("do") or []:
            if isinstance(a, dict):
                for k in ("click", "swipe"):
                    if isinstance(a.get(k), str):
                        names.add(a[k])
    # resources defined inside the workflow itself do not come from a shared resource file
    return names - set(raw.get("inline_resources") or {})


def _expanded_resource_names(raw: dict, workflow_dir: Path | None = None) -> set[str]:
    """Collect resources from a workflow and any states it includes.

    Freezing only the top-level YAML misses resources referenced by
    ``include_states`` and ``common_popups``. That produces valid-looking,
    immutable resource files with empty catalogs, then fails when the expanded
    workflow is loaded.
    """
    from .workflow.schema import bundled_dir

    base = Path(workflow_dir) if workflow_dir is not None else bundled_dir() / "workflows"
    return _resource_names_used(expand_workflow(raw, base))


def _repair_context(name, raw, validation, resource_changes, current_resources, limit=30000):
    """Keep the repair prompt valid JSON and include only complete YAML states."""
    context = {"workflow": name, "validation": validation, "resource_diff": resource_changes,
               "resources_now": current_resources, "workflow_yaml": dump_yaml(raw)}

    def encode():
        return json.dumps(context, ensure_ascii=False, default=str)

    payload = encode()
    if len(payload) <= limit:
        return payload
    related = {resource for change in resource_changes.values() for names in change.values() for resource in names}
    context["resources_now"] = {name: spec for name, spec in current_resources.items()
                                if name in related or name == "error"}
    payload = encode()
    if len(payload) <= limit:
        return payload
    states = raw.get("states") or []
    excerpt = {"format": raw.get("format", 1), "name": name, "states": []}
    context["workflow_excerpt"] = True
    context["workflow_yaml"] = dump_yaml(excerpt)
    payload = encode()
    if len(payload) > limit:
        return None
    selected = {}
    order = sorted(range(len(states)), key=lambda i: not bool(_resource_names_used({"states": [states[i]]}) & related))
    for i in order:
        selected[i] = states[i]
        excerpt["states"] = [selected[index] for index in sorted(selected)]
        context["workflow_yaml"] = dump_yaml(excerpt)
        candidate = encode()
        if len(candidate) <= limit:
            payload = candidate
        else:
            del selected[i]
    return payload if selected else None


def effective_digest(root: Path, name: str) -> str:
    """Digest of a workflow *and* everything it resolves (resources, image bytes)."""
    path = root / "workflows" / f"{name}.yaml"
    wf = load_workflow(path, [root / "resources"])
    used = _resource_names_used(load_yaml(path) or {})
    h = hashlib.sha256(wf.dump().encode("utf-8"))
    for key in sorted(k for k in wf.resources if k in used):
        spec = dict(wf.resources[key])
        spec.pop("_source", None)
        path = spec.pop("path", None)
        h.update(json.dumps([key, spec], sort_keys=True, ensure_ascii=False, default=str).encode("utf-8"))
        if path and Path(path).is_file():
            h.update(Path(path).read_bytes())
    return h.hexdigest()[:16]


def _workflow_names(root: Path) -> set[str]:
    return {p.stem for p in (root / "workflows").glob("*.yaml")}


# ------------------------------------------------------------------ manager
class SyncManager:
    def __init__(self, cfg, store, workspace, supervisor, llm=None, home: Path | None = None):
        self.cfg = cfg                       # Config.data (dict)
        self.ucfg = cfg.get("upstream") or {}
        self.store = store
        self.ws = workspace
        self.sup = supervisor
        self.llm = llm
        self.home = Path(home) if home else Path(tempfile.gettempdir()) / "oaf-home"
        self.cache = self.home / "upstream-src"
        self.reports = self.home / "sync-reports"
        self.lock = threading.Lock()
        from .programs import Programs
        self.programs = Programs(cfg, store, workspace, supervisor, llm, self.home)

    def _programs(self, report, translate, root=None, base=None):
        if root is not None:
            report["program_catalog"] = self.programs.index(root, base)
        options = self.ucfg.get("translate") or {}
        # An explicit legacy scheme allowlist retains its old meaning.
        if not translate or not options.get("all_scripts", True) or options.get("schemes"):
            return []
        self.programs.llm = self.llm
        # The sync pipeline uses the configured release policy. Direct
        # ``programs compile`` calls keep their historical manual proposal
        # behavior unless they opt in explicitly.
        results = self.programs.compile(limit=options.get("max_per_sync"), root=root, base=base,
                                        auto_publish=None)
        report["program_translations"] = results
        ids = [row["change_id"] for row in results if row.get("change_id")]
        report.setdefault("change_ids", []).extend(ids)
        return ids

    # .............................................................. records
    def history(self, limit: int = 20) -> list[dict]:
        self.refresh()
        rows = self.store.query("SELECT * FROM syncs ORDER BY id DESC LIMIT ?", (limit,))
        for r in rows:
            r["upstream"] = json.loads(r["upstream"] or "{}")
            r["change_ids"] = json.loads(r["change_ids"] or "[]")
        return rows

    def get(self, sync_id: int) -> dict | None:
        rows = [r for r in self.history(10_000) if r["id"] == sync_id]
        return rows[0] if rows else None

    def refresh(self) -> None:
        """A sync waiting for approval becomes 'merged' once one of its changes was approved and merged."""
        for s in self.store.query("SELECT * FROM syncs WHERE status IN ('waiting_user','broken','repair_waiting')"):
            for cid in json.loads(s["change_ids"] or "[]"):
                ch = self.store.query("SELECT * FROM changes WHERE id=?", (cid,))
                if ch and ch[0]["status"] == "merged":
                    self.store.execute("UPDATE syncs SET status='merged', merged_commit=? WHERE id=?",
                                       (ch[0]["merged_commit"], s["id"]))
                    break

    def last_processed(self) -> dict | None:
        # Exclude interrupted runs. On the next process start, the persisted
        # 'running' row must never make an incomplete fetch or conversion look
        # like a successfully processed upstream revision.
        rows = self.store.query("SELECT * FROM syncs WHERE upstream IS NOT NULL "
                                "AND status NOT IN ('failed','running') "
                                "ORDER BY id DESC LIMIT 1")
        if not rows:
            return None
        r = rows[0]
        r["upstream"] = json.loads(r["upstream"] or "{}")
        return r

    def due(self, now: float | None = None) -> bool:
        sch = self.ucfg.get("schedule") or {}
        if not sch.get("enabled"):
            return False
        rows = self.store.query(
            "SELECT started, ended, status, report_path FROM syncs "
            "WHERE trigger='schedule' ORDER BY id DESC LIMIT 20")
        if not rows:
            return True
        latest = rows[0]
        if latest["status"] == "running":
            # A process may have exited after inserting the run row. Check the
            # OS-backed lock to distinguish a crashed run from a live sync in
            # another host process. Never wait on it from the scheduler.
            try:
                with FileMutex(self.home / "locks" / "upstream-sync.lock") as probe:
                    if probe.nested:
                        return False
            except DeviceBusy:
                return False
            return True
        last = float(latest["ended"] or latest["started"] or 0)
        delay = float(sch.get("interval_hours", 24)) * 3600
        failures = 0
        for row in rows:
            partial = False
            if row.get("report_path"):
                try:
                    scheduled_report = json.loads(Path(row["report_path"]).read_text(encoding="utf-8"))
                    partial = bool(scheduled_report.get("fetch_failures"))
                except (OSError, ValueError, TypeError):
                    partial = False
            if row["status"] == "failed" or partial:
                failures += 1
            else:
                break
        if failures:
            # Retry conversion/network failures with bounded exponential backoff.
            # This includes partial upstream outages where one source succeeded
            # and another failed, so the successful source need not be rolled back.
            delay = min(300 * (2 ** (failures - 1)), 6 * 3600)
        current = time.time() if now is None else now
        return current - last >= delay

    # .............................................................. main entry
    def sync(self, force: bool = False, only: list[str] | None = None, local: Path | None = None,
             instance: str | None = None, translate: bool = True, trigger: str = "manual",
             fetch: bool = True) -> SyncResult:
        if not self.lock.acquire(blocking=False):
            raise SyncError("已经有一次同步在进行")
        try:
            with FileMutex(self.home / "locks" / "upstream-sync.lock"):
                return self._sync(force, only, local, instance, translate, trigger, fetch)
        finally:
            self.lock.release()

    def _record(self, sid: int, **cols) -> None:
        if not cols:
            return
        keys = ", ".join(f"{k}=?" for k in cols)
        vals = [json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for v in cols.values()]
        self.store.execute(f"UPDATE syncs SET {keys} WHERE id=?", (*vals, sid))

    def _finish(self, sid: int, status: str, message: str, report: dict, **cols) -> SyncResult:
        # One sync can publish the resource bundle and several translations.
        # Only commits owned by this sync belong in its rollback transaction.
        base_commit = report.get("base_commit")
        if base_commit and self.ws.head() != base_commit:
            owned = set()
            for cid in report.get("change_ids") or cols.get("change_ids") or []:
                rows = self.store.query("SELECT merged_commit FROM changes WHERE id=? AND status='merged'", (cid,))
                if rows and rows[0]["merged_commit"]:
                    owned.add(rows[0]["merged_commit"])
            if cols.get("merged_commit"):
                owned.add(cols["merged_commit"])
            commits = [commit for commit in self.ws.git("rev-list", "--first-parent",
                                                        f"{base_commit}..main").splitlines() if commit in owned]
            report["published_commits"] = commits
            if commits:
                cols["merged_commit"] = commits[0]
            if status == "unchanged" and report.get("program_translations") and commits:
                status = "merged"
                message = "上游已检查，已发布本次完成的脚本转换"
        if report.get("change_ids") and "change_ids" not in cols:
            cols["change_ids"] = report["change_ids"]
        report.update(status=status, message=message, finished=time.strftime("%Y-%m-%d %H:%M:%S"))
        path = self._write_report(sid, report)
        self._record(sid, status=status, ended=time.time(), summary=message, report_path=str(path), **cols)
        level = {"failed": "error", "broken": "error", "repair_waiting": "warn", "waiting_user": "warn"}.get(status,
                                                                                                          "info")
        self.store.event(level, "sync", f"上游同步 #{sid}：{message}")
        logger.info("sync #%s %s: %s", sid, status, message)
        return SyncResult(sid, status, message, str(path), cols.get("change_ids") or report.get("change_ids", []),
                          report)

    def _sources(self, only: list[str] | None) -> dict[str, dict]:
        out = {}
        for name, spec in (self.ucfg.get("sources") or {}).items():
            if name not in SOURCE_INFO or not spec.get("enabled", True):
                continue
            if only and name not in only:
                continue
            out[name] = spec
        return out

    def _sync(self, force, only, local, instance, translate, trigger, fetch) -> SyncResult:
        sid = self.store.execute("INSERT INTO syncs(started, trigger, status) VALUES (?,?,?)",
                                 (time.time(), trigger, "running")).lastrowid
        report: dict = {"id": sid, "trigger": trigger, "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "converter_version": CONVERTER_VERSION, "errors": [], "notes": []}
        try:
            return self._sync_inner(sid, report, force, only, local, instance, translate, fetch)
        except Exception as e:  # noqa: BLE001 - a sync must always leave a record
            report["errors"].append(f"{type(e).__name__}: {e}")
            report["traceback"] = traceback.format_exc()[-4000:]
            return self._finish(sid, "failed", f"同步失败：{e}", report)

    def _sync_inner(self, sid, report, force, only, local, instance, translate, fetch) -> SyncResult:
        self.ws.require_clean()
        report["base_commit"] = self.ws.head()
        sources = self._sources(only)
        if not sources and not local:
            return self._finish(sid, "failed", "没有启用的上游源（config.yaml 里 upstream.sources）", report)
        prev = self.last_processed()
        prev_up = (prev or {}).get("upstream") or {}
        # ---- 1. cheap check: did upstream move?
        if fetch and not local and not force and prev:
            heads = {n: remote_head(s, timeout=60)[0] for n, s in sources.items()}
            same = all(heads[n] and (prev_up.get(n) or {}).get("commit") == heads[n] for n in sources)
            if same and prev_up.get("converter_version") == CONVERTER_VERSION:
                up = {**prev_up}
                if prev["status"] == "rolled_back":
                    msg = f"上游没有新提交，这个版本你回滚过（同步 #{prev['id']}），跳过；要重新套用请加 --force"
                    return self._finish(sid, "skipped", msg, report, upstream=up)
                if prev["status"] in ("waiting_user", "broken", "repair_waiting"):
                    self._programs(report, translate, self.ws.path, "main")
                    msg = f"上游没有新提交；同步 #{prev['id']} 还在等你处理（{prev['status']}）"
                    return self._finish(sid, "unchanged", msg, report, upstream=up)
                self._programs(report, translate, self.ws.path, "main")
                return self._finish(sid, "unchanged", "上游没有新提交；继续处理尚未完成的脚本转换队列", report, upstream=up)
        # ---- 2. fetch
        fetched: dict[str, Fetched] = {}
        if local:
            for name, path in find_local_sources(Path(local)).items():
                if not only or name in only:
                    fetched[name] = local_source(name, path)
            if not fetched:
                return self._finish(sid, "failed", f"{local} 里没找到 assttyys_autojs 或 OnmyojiAutoScript", report)
        else:
            for name, spec in sources.items():
                if not fetch:
                    repo = self.cache / name
                    if (repo / ".git").exists():
                        fetched[name] = local_source(name, repo)
                    else:
                        report["errors"].append(f"{SOURCE_INFO[name]['label']} 还没有拉取过，先运行 oaf sync")
                    continue
                try:
                    fetched[name] = fetch_source(name, spec, self.cache, float(self.ucfg.get("fetch_timeout_s", 900)))
                except SyncError as e:
                    report["errors"].append(str(e))
                    report.setdefault("fetch_failures", []).append(
                        {"source": name, "message": str(e)})
        if not fetched:
            return self._finish(sid, "failed", "；".join(report["errors"]) or "没有拉到任何上游代码", report)
        upstream = {"converter_version": CONVERTER_VERSION}
        for name in SOURCE_INFO:
            if name in fetched:
                f = fetched[name]
                upstream[name] = {"commit": f.commit, "url": f.url, "commit_time": f.commit_time,
                                  "branch": (sources.get(name) or {}).get("branch", "")}
            elif name in prev_up:
                upstream[name] = {**prev_up[name], "kept": True}
        report["upstream"] = upstream
        self._record(sid, upstream=upstream)
        if not force and not local and prev and prev["status"] == "rolled_back" and all(
                (prev_up.get(n) or {}).get("commit") == fetched[n].commit for n in fetched):
            msg = f"上游没有新提交，这个版本你回滚过（同步 #{prev['id']}），跳过；要重新套用请加 --force"
            return self._finish(sid, "skipped", msg, report)
        # ---- 3. convert
        tmp_root = Path(tempfile.mkdtemp(prefix="oaf-sync-"))
        try:
            return self._convert_and_apply(sid, report, fetched, upstream, tmp_root, instance, translate)
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)

    def _convert_and_apply(self, sid, report, fetched, upstream, tmp_root, instance, translate) -> SyncResult:
        out = tmp_root / "snapshot"
        prefixes, errors, conv_report = convert_sources(fetched, out, previous=self.ws.path)
        report["conversion"] = {k: v for k, v in conv_report.items() if not k.endswith("traceback")}
        report["conversion_tracebacks"] = {k: v for k, v in conv_report.items() if k.endswith("traceback")}
        report["errors"] += errors
        if errors:
            report["notes"].append("转换器出错的部分保留了上一版转换结果。转换器本身要改代码才能修，不会自动修。")
        native = (conv_report.get("oas") or {}).get("native") or {}
        if native.get("failed"):
            report["notes"].append("部分 OAS 转换器未适配当前源码，保留对应旧工作流与资源，新指纹进入转换队列。")
        ass = conv_report.get("assttyys") or {}
        if ass.get("needs_translation"):
            report["needs_translation"] = ass["needs_translation"]
        if ass.get("parse_errors"):
            report["parse_errors"] = ass["parse_errors"]
        if not prefixes:
            return self._finish(sid, "failed", "转换全部失败：" + "；".join(errors), report)
        for name in list(upstream):
            if name in SOURCE_INFO and name in fetched and not any(v == name for v in prefixes.values()):
                upstream[name]["conversion_failed"] = True
        # ---- 4. candidate file set
        changes: dict[str, bytes | None] = {}
        old: dict[str, bytes | None] = {}
        new_files: dict[str, bytes] = {}
        for prefix in prefixes:
            new_files.update(_tree_files(out, prefix.rstrip("/")))
            for rel in self.ws.list_files(prefix.rstrip("/")):
                if rel not in new_files:
                    changes[rel] = None
        for rel, data in new_files.items():
            changes[rel] = data
        generated_workflow_names = {
            Path(rel).stem for prefix in prefixes if prefix.startswith(f"{GEN}/")
            for rel in new_files if rel.startswith(prefix) and rel.startswith(f"{GEN}/workflows/")
        }
        upstream_resource_prefixes = [p for p in prefixes if p.startswith(f"{UP}/")]
        upstream_changed_resource_refs = set()
        for prefix in upstream_resource_prefixes:
            for rel in new_files:
                if not rel.startswith(prefix):
                    continue
                relative = rel[len(prefix):]
                if relative.lower().endswith(".yaml"):
                    upstream_changed_resource_refs.add(f"{prefix[len(UP) + 1:]}{relative}")
        if upstream_changed_resource_refs:
            report["upstream_changed_resource_refs"] = sorted(upstream_changed_resource_refs)
        # merged copies of the generated workflows/resources
        conflicts = []
        from .releases import freeze_resources
        resource_freeze_cache = {}
        generated_prefixes = [p for p in prefixes if p.startswith(f"{GEN}/")]
        if generated_prefixes:
            generated_files = {k for k in new_files if k.startswith(f"{GEN}/")}
            for prefix in generated_prefixes:
                generated_files.update(self.ws.list_files(prefix.rstrip("/")))
            gen_rels = {k[len(GEN) + 1:] for k in generated_files}
            # Generated templates can include shared states. Include those
            # dependencies when freezing the newly converted resource bundle.
            converted_workflows = set()
            generated_workflows = set()
            for rel in sorted(gen_rels):
                ours = self.ws.read_bytes(rel)
                base = self.ws.read_bytes(f"{GEN}/{rel}")
                # The generated copy is itself the tracked baseline when an
                # older workspace predates resources/upstream/generated.
                # This is important for local workflows shipped in the app
                # bundle, whose original candidate had no generated copy.
                if base is None and (bundled_dir() / rel).is_file():
                    base = (bundled_dir() / rel).read_bytes()
                if base is None:
                    base = ours
                theirs = new_files.get(f"{GEN}/{rel}")
                if rel.startswith("workflows/") and theirs is not None:
                    converted_workflows.add(rel)
                    # A bundled workflow is a converter template, even when
                    # the package's workflow itself contains local defaults.
                    # First establish the generated baseline from the new
                    # candidate and preserve the currently shipped workflow.
                    if self.ws.read_bytes(f"{GEN}/{rel}") is None:
                        if ours is None or ours == base:
                            changes[rel] = theirs
                            generated_workflows.add(rel)
                        # Seed the merge baseline even when this installation
                        # already has a local edit. Future upstream changes can
                        # then merge against the actual converted version.
                        changes[f"{GEN}/{rel}"] = theirs
                        continue
                    # Merge upstream changes with committed local adjustments.
                    if ours is None or ours == base:
                        changes[rel] = theirs
                        generated_workflows.add(rel)
                        continue
                merged, conflict = (merge_workflow3(ours, base, theirs) if rel.startswith("workflows/")
                                    else merge3(ours, base, theirs))
                if conflict:
                    conflicts.append(rel)
                elif rel.startswith("workflows/") and theirs is not None:
                    generated_workflows.add(rel)
                changes[rel] = merged
            if generated_workflows:
                report["generated_workflows"] = sorted(generated_workflows)
            report["converted_workflows"] = sorted(converted_workflows)
        # Freeze the resource set for newly generated workflows against the
        # candidate resource tree. Keep the preceding immutable set for all
        # other workflows that still point at a resource being replaced.
        changed_resource_refs = {name[len("resources/"):] for name, content in changes.items()
                                 if name.startswith("resources/") and content is not None}
        changed_resource_refs.update(upstream_changed_resource_refs)
        for rel in [name for name in changes if name.startswith("workflows/") and changes[name] is not None]:
            raw = load_yaml(changes[rel]) or {}
            raw_source = raw.get("source") or {}
            if (rel in report.get("generated_workflows", [])
                    and not raw_source.get("entry_id") and raw.get("format") == 1):
                raw["source"] = raw.get("source") or {}
                raw["source"].update(origin="assttyys", license="MIT",
                    translated_by="assttyys-template", verification="structural",
                    converter_version=CONVERTER_VERSION, generated_template=True)
                changes[rel] = dump_yaml(raw).encode("utf-8")
                if rel in report.get("generated_workflows", []):
                    changes[f"{GEN}/{rel}"] = changes[rel]
            refs = raw.get("resources") or []
            generated_baseline_rel = f"{GEN}/{rel}"
            generated_baseline_raw = load_yaml(changes.get(generated_baseline_rel)) if changes.get(generated_baseline_rel) else None
            generated_refs = (generated_baseline_raw or {}).get("resources") or []
            if rel in report.get("generated_workflows", []) and generated_refs:
                # A freshly converted candidate uses mutable upstream resource
                # paths. Freeze it from the candidate's converted resources.
                raw = generated_baseline_raw
                raw_source = raw.get("source") or {}
                if not raw_source.get("entry_id") and raw.get("format") == 1:
                    raw.setdefault("source", {}).update(origin="assttyys", license="MIT",
                        translated_by="assttyys-template", verification="structural",
                        converter_version=CONVERTER_VERSION, generated_template=True)
                for ref in raw.get("resources") or []:
                    parts = Path(ref).parts
                    if len(parts) < 3 or parts[0] != "releases":
                        continue
                    source_bundle = self.ws.path / "resources" / "releases" / parts[1]
                    target_bundle = out / "resources" / "releases" / parts[1]
                    if source_bundle.is_dir() and not target_bundle.exists():
                        shutil.copytree(source_bundle, target_bundle)
                used_names = _expanded_resource_names(raw, bundled_dir() / "workflows")
                snapshot_files = freeze_resources(raw, out, source_root=out, cache=resource_freeze_cache,
                                                   resource_names=used_names)
                changes.update(snapshot_files)
                changes[rel] = dump_yaml(raw).encode("utf-8")
                changes[generated_baseline_rel] = changes[rel]
                continue
            if not changed_resource_refs.intersection(refs):
                continue
            snapshot_files = freeze_resources(raw, out, source_root=out, cache=resource_freeze_cache,
                                               resource_names=_expanded_resource_names(
                                                   raw, (self.ws.path / rel).parent))
            changes.update(snapshot_files)
            changes[rel] = dump_yaml(raw).encode("utf-8")
            try:
                load_workflow(raw, [out / "resources"])
            except WorkflowError as error:
                report.setdefault("resource_freeze_errors", {})[Path(rel).stem] = str(error)
            if rel in (report.get("converted_workflows") or []):
                # The generated baseline must track the same immutable resource
                # references as the published copy. Otherwise every later sync
                # compares frozen output with a mutable upstream resource path
                # and reports a false local conflict.
                baseline_rel = f"{GEN}/{rel}"
                changes[baseline_rel] = changes[rel]
        affected_by_resources = []
        for path in (self.ws.path / "workflows").glob("*.yaml"):
            rel = f"workflows/{path.name}"
            if rel in changes:
                continue
            raw = load_yaml(path) or {}
            refs = raw.get("resources") or []
            if not changed_resource_refs.intersection(refs):
                continue
            source = raw.get("source") or {}
            used_resource_names = _resource_names_used(raw)
            if (upstream_changed_resource_refs.intersection(refs) and used_resource_names
                    and (self._upstream_owned(raw) or source.get("generated_template") is True)):
                affected_by_resources.append(path.stem)
            try:
                frozen = freeze_resources(raw, out, source_root=self.ws.path, cache=resource_freeze_cache,
                                          resource_names=_expanded_resource_names(raw, path.parent))
            except WorkflowError as error:
                report.setdefault("resource_freeze_errors", {})[path.stem] = str(error)
                continue
            changes.update(frozen)
            changes[rel] = dump_yaml(raw).encode("utf-8")
            source = raw.get("source") or {}
            generated_source = (self._upstream_owned(raw) or source.get("generated_template") is True)
            if generated_source:
                baseline_rel = f"{GEN}/{rel}"
                if baseline_rel in new_files or self.ws.read_bytes(baseline_rel) is not None:
                    changes[baseline_rel] = changes[rel]
        report["resource_affected_workflows"] = affected_by_resources
        # manifest + notice
        manifest = {"converter_version": CONVERTER_VERSION,
                    "sources": {n: {k: v for k, v in upstream[n].items() if k != "kept"}
                                for n in SOURCE_INFO if n in upstream}}
        changes[MANIFEST] = dump_yaml(manifest).encode("utf-8")
        changes[NOTICE] = self._notice(manifest).encode("utf-8")
        for rel in list(changes):
            before = self.ws.read_bytes(rel)
            old[rel] = before
            if before == changes[rel]:
                del changes[rel]
        if not changes and affected_by_resources:
            for path in (self.ws.path / "workflows").glob("*.yaml"):
                if path.stem not in affected_by_resources:
                    continue
                raw = load_yaml(path) or {}
                release_files = freeze_resources(raw, out, source_root=self.ws.path,
                                                   cache=resource_freeze_cache)
                changes[f"workflows/{path.name}"] = dump_yaml(raw).encode("utf-8")
                changes.update(release_files)
                for rel, data in release_files.items():
                    old[rel] = self.ws.read_bytes(rel)
                old[f"workflows/{path.name}"] = self.ws.read_bytes(f"workflows/{path.name}")
            for rel in list(changes):
                if old.get(rel) == changes[rel]:
                    del changes[rel]
        report["conflicts"] = conflicts
        if conflicts:
            report["notes"].append("你本地改过、上游也改了的文件保留了你的版本（冲突）：" + "、".join(conflicts))
        # Repository maintenance metadata and generated baselines can change
        # without an end-user workflow change. Upstream-owned releases still
        # use structural validation and publish automatically.
        meaningful = [r for r in changes if r not in (MANIFEST, NOTICE)]
        if not meaningful:
            # A prior max_per_sync / model budget may have left work in the queue.
            self._programs(report, translate)
            if changes:
                with self.sup.git_lock:
                    branch, commit = self.ws.propose(SYNC_WORKFLOW, "data", changes,
                                                     f"[sync] 记录上游提交 {self._short(upstream)}",
                                                     prefix="sync")
                    merged = self.ws.merge(branch, f"上游同步 #{sid}：只更新了上游提交记录")
                    self.ws.delete_branch(branch)
                return self._finish(sid, "unchanged", f"上游有新提交（{self._short(upstream)}），转换结果没有变化",
                                    report, merged_commit=merged, kind="data")
            return self._finish(sid, "unchanged", f"转换结果没有变化（{self._short(upstream)}）", report)
        diff = summarize_changes(changes, old)
        report["diff"] = diff
        # ---- 5. candidate branch + validation
        msg = f"[sync] 上游同步 #{sid}：{self._short(upstream)}"
        with self.sup.git_lock:
            branch, commit = self.ws.propose(SYNC_WORKFLOW, "sync", changes, msg, prefix="sync")
            cand = self.ws.checkout_tmp(branch, tmp_root / "candidate")
        report["branch"] = branch
        self._record(sid, branch=branch, commit_id=commit)
        generated_names = {Path(rel).stem for rel in report.get("generated_workflows", [])}
        affected, broken, results, upstream_candidates = self._check_workflows(
            cand, branch, instance, set(changes), generated_names)
        report["upstream_candidates"] = upstream_candidates
        report["validation"] = results
        for rel in report.get("generated_workflows", []):
            name = Path(rel).stem
            if name in broken or rel not in changes:
                continue
            try:
                candidate_wf = load_workflow(cand / rel, [cand / "resources"])
                generated_owned = self._generated_release(candidate_wf.raw)
                source = candidate_wf.raw.get("source") or {}
                if not generated_owned and (not self._upstream_owned(candidate_wf.raw)
                        or not self._catalog_owns(cand, source)):
                    continue
                current_path = self.ws.path / rel
                current_wf = self.sup.load(name) if current_path.is_file() else None
                if current_wf is not None and not sensitive_preserved(current_wf, candidate_wf):
                    raise WorkflowError("upstream change removed a protected operation")
            except (WorkflowError, OSError) as error:
                broken.append(name)
                results[name] = {"failed_step": "schema_or_security", "error": str(error), "steps": []}
                report["validation"][name] = results[name]
                continue
            if name not in affected:
                affected.append(name)
            if name not in report["upstream_candidates"]:
                report["upstream_candidates"].append(name)
            results[name] = {"branch": branch, "workflow": name, "kind": "workflow",
                             "steps": ["schema passed", "sensitive guard passed"],
                             "verification": "structural"}
            report["validation"][name] = results[name]
        if report.get("generated_workflows"):
            affected = sorted(set(affected))
            broken = sorted(set(broken))
        report["affected"] = affected
        report["validation"] = results
        wf_changed = any(r.startswith("workflows/") for r in changes)
        kind = "workflow" if wf_changed else ("recognition" if affected else "data")
        report["kind"] = kind
        change_ids: list[int] = []
        note = self._note(diff, affected, broken, conflicts)
        cid = self.store.execute(
            "INSERT INTO changes(created, workflow, kind, branch, commit_id, status, note, validation) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (time.time(), SYNC_WORKFLOW, kind, branch, commit, "proposed", note,
             json.dumps(results, ensure_ascii=False, default=str))).lastrowid
        change_ids.append(cid)
        self._record(sid, kind=kind, change_ids=change_ids)
        if report.get("generated_workflows") and not wf_changed:
            report["upstream_candidates"] = sorted(set(report.get("upstream_candidates", [])))
            if self._auto_publish_enabled() and not broken and not conflicts:
                merged = self.sup.merge_change(cid)
                status, message = "merged", f"上游数据与生成基线已同步（提交 {merged[:8]}）"
            else:
                status, message = self._decide(sid, cid, kind, branch, broken, conflicts, report)
        else:
            status, message = self._decide(sid, cid, kind, branch, broken, conflicts, report)
        # ---- 6. broken workflows -> repair pipeline
        if broken:
            rstatus, rmsg, rcid = self._repair(sid, branch, cand, broken, results, diff, instance, kind)
            report["repair"] = {"status": rstatus, "message": rmsg, "change_id": rcid}
            if rcid:
                change_ids.append(rcid)
            if rstatus == "merged":
                status, message = "merged", f"上游改动让 {'、'.join(broken)} 失效，已自动修复并合并：{rmsg}"
            elif rstatus == "waiting_user":
                status = "repair_waiting"
                message = (f"上游改动让 {'、'.join(broken)} 失效；{rmsg}；"
                           f"等你批准改动 #{rcid}（oaf approve {rcid}）")
            else:
                message += f"；{rmsg}"
        # ---- 7. LLM translation of configured schemes
        if translate and self.llm is not None and (self.ucfg.get("translate") or {}).get("schemes"):
            base = "main" if status == "merged" else branch
            for t in self._translate(cand, base, diff, instance):
                report.setdefault("translations", []).append(t)
                if t.get("change_id"):
                    change_ids.append(t["change_id"])
        if status in ("merged", "unchanged"):
            change_ids.extend(self._programs(report, translate, self.ws.path, "main"))
        elif status == "broken":
            report["notes"].append("原生工作流结构检查失败，保留旧版本；通用转换队列不基于未发布候选继续运行。")
        report["change_ids"] = change_ids
        merged = None
        if status == "merged":
            for change_id in reversed(change_ids):
                row = self.store.query("SELECT merged_commit FROM changes WHERE id=? AND status='merged'", (change_id,))
                if row and row[0]["merged_commit"]:
                    merged = row[0]["merged_commit"]
                    break
        return self._finish(sid, status, message, report, change_ids=change_ids, merged_commit=merged)

    # .............................................................. steps
    @staticmethod
    def _short(upstream: dict) -> str:
        parts = []
        for n in SOURCE_INFO:
            if n in upstream and isinstance(upstream[n], dict):
                c = upstream[n].get("commit", "")
                parts.append(f"{SOURCE_INFO[n]['label']} {c[:7] if c != 'local' else 'local'}")
        return "，".join(parts)

    @staticmethod
    def _notice(manifest: dict) -> str:
        lines = ["# 上游来源与许可", "",
                 "这个目录由 `oaf sync` 自动生成，不要手改（改了下次同步会被覆盖）。", ""]
        for n, info in SOURCE_INFO.items():
            src = (manifest.get("sources") or {}).get(n)
            if not src:
                continue
            folder = "assttyys/ 和 generated/" if n == "assttyys" else "oas/"
            lines += [f"## {info['label']}", "",
                      f"- 目录：{folder}", f"- 来源：{src.get('url') or info['home']}",
                      f"- 分支 / 提交：{src.get('branch', '')} / {src.get('commit', '')}",
                      f"- 许可：{info['license']}（{info['copyright']}），原文见该目录下的 LICENSE", ""]
        lines.append("OnmyojiAutoScript 来的图片和配置按 GPL-3.0 发布；assttyys_autojs 来的数据保留 MIT 版权声明。")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _note(diff, affected, broken, conflicts) -> str:
        f = diff["files"]
        s = f"上游同步：新增 {len(f['added'])}、删除 {len(f['removed'])}、修改 {len(f['modified'])} 个文件"
        if affected:
            s += f"；影响工作流 {'、'.join(affected)}"
        if broken:
            s += f"；失效 {'、'.join(broken)}"
        if conflicts:
            s += f"；冲突保留本地 {'、'.join(conflicts)}"
        return s

    def _check_workflows(self, cand: Path, branch: str, instance: str | None, changed: set,
                         generated_names: set[str] | None = None):
        main_root = self.ws.path
        generated_names = generated_names or set()
        names = sorted(_workflow_names(cand) | _workflow_names(main_root))
        affected, broken, results, upstream_candidates = [], [], {}, []
        for name in names:
            if not (cand / "workflows" / f"{name}.yaml").exists():
                continue   # removed workflows are listed in the diff
            try:
                before = effective_digest(main_root, name)
            except (WorkflowError, OSError):
                before = None
            try:
                after = effective_digest(cand, name)
            except (WorkflowError, OSError) as e:
                affected.append(name)
                broken.append(name)
                results[name] = {"failed_step": "格式检查", "error": str(e), "steps": []}
                continue
            if before == after:
                continue
            affected.append(name)
            try:
                wf_before = self.sup.load(name)
            except (WorkflowError, OSError):
                wf_before = None
            vkind = "workflow" if f"workflows/{name}.yaml" in changed else "recognition"
            candidate_raw = load_yaml(cand / "workflows" / f"{name}.yaml") or {}
            source = candidate_raw.get("source") or {}
            generated_template = (source.get("generated_template") is True
                                  and self._generated_release(candidate_raw))
            catalog_owned = self._catalog_owns(cand, source) if source.get("entry_id") else False
            upstream_owned = self._upstream_owned(candidate_raw) and (generated_template or catalog_owned)
            generated = name in generated_names and self._generated_release(candidate_raw)
            resource_only = False
            if upstream_owned and wf_before is not None:
                before_raw = json.loads(json.dumps(wf_before.raw, default=str))
                after_raw = json.loads(json.dumps(candidate_raw, default=str))
                before_source, after_source = before_raw.get("source") or {}, after_raw.get("source") or {}
                before_raw.pop("resources", None)
                after_raw.pop("resources", None)
                resource_only = (before_source == after_source and before_raw == after_raw
                                 and (catalog_owned or before_source.get("generated_template") is True))
            eligible = generated or resource_only
            if self._auto_publish_enabled() and eligible:
                ok, rep = self._validate_upstream_structure(wf_before, name, cand, branch, vkind)
            else:
                ok, rep = self.sup._validate_in(wf_before, name, cand, branch, instance, vkind)
            results[name] = rep
            if not ok:
                broken.append(name)
            elif self._auto_publish_enabled() and eligible:
                rep["verification"] = "structural"
                rep.pop("coverage", None)
                results[name] = rep
                upstream_candidates.append(name)
        return affected, broken, results, upstream_candidates

    def _auto_publish_enabled(self) -> bool:
        """Whether upstream conversion results may publish after structural validation."""
        return bool(self.ucfg.get("auto_publish", True))

    @staticmethod
    def _upstream_owned(raw: dict | None) -> bool:
        source = (raw or {}).get("source") or {}
        template = (isinstance(source, dict) and source.get("generated_template") is True
                    and source.get("verification") == "structural"
                    and bool(source.get("converter_version")))
        return (template or (isinstance(source, dict) and source.get("origin") in SOURCE_INFO
                and isinstance(source.get("entry_id"), str)
                and source["entry_id"].startswith(source["origin"] + ":")
                and bool(source.get("fingerprint"))))

    @staticmethod
    def _catalog_owns(root: Path, source: dict) -> bool:
        catalog = root / "resources" / "upstream" / source["origin"] / "programs" / "index.yaml"
        if not catalog.is_file():
            return False
        entries = (load_yaml(catalog) or {}).get("entries", [])
        return any(row.get("id") == source.get("entry_id")
                   and row.get("fingerprint") == source.get("fingerprint")
                   for row in entries)

    @staticmethod
    def _generated_release(raw: dict | None) -> bool:
        source = (raw or {}).get("source") or {}
        return (isinstance(source, dict) and source.get("origin") in SOURCE_INFO
                and source.get("converter_version") == CONVERTER_VERSION
                and source.get("verification") == "structural")

    def _validate_upstream_structure(self, wf_before, name: str, root: Path, branch: str,
                                     kind: str) -> tuple[bool, dict]:
        """Validate an upstream candidate without replaying or touching a simulator."""
        report: dict = {"branch": branch, "workflow": name, "steps": [], "kind": kind}
        try:
            wf = load_workflow(root / "workflows" / f"{name}.yaml", [root / "resources"])
        except (WorkflowError, OSError) as e:
            report.update(failed_step="schema", error=str(e))
            return False, report
        if wf_before is not None and not sensitive_preserved(wf_before, wf):
            report.update(failed_step="sensitive_guard", error="upstream change removed a protected operation")
            return False, report
        report["steps"].append("schema passed")
        report["verification"] = "structural"
        return True, report

    def _validate_upstream_branch(self, wf_before, name: str, branch: str,
                                  kind: str) -> tuple[bool, dict]:
        """Run the sync-only structural check against a proposed branch."""
        root = Path(tempfile.mkdtemp(prefix="oaf-sync-validate-"))
        try:
            with self.sup.git_lock:
                candidate = self.ws.checkout_tmp(branch, root / "workspace")
            return self._validate_upstream_structure(wf_before, name, candidate, branch, kind)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def _decide(self, sid, cid, kind, branch, broken, conflicts, report) -> tuple[str, str]:
        if broken:
            self.store.execute("UPDATE changes SET status='rejected' WHERE id=?", (cid,))
            return "broken", (f"上游改动让 {'、'.join(broken)} 通不过验证，main 没有动（还在用旧版本），"
                              f"候选分支 {branch}")
        upstream = set(report.get("upstream_candidates") or [])
        changed_workflows = {Path(rel).stem for rel in (report.get("diff", {}).get("files", {}).get("added", []) +
                            report.get("diff", {}).get("files", {}).get("modified", []))
                             if rel.startswith("workflows/")}
        fully_upstream_owned = bool(upstream) and changed_workflows <= upstream
        if (self._auto_publish_enabled() and kind in ("workflow", "recognition")
                and fully_upstream_owned and not conflicts):
            merged = self.sup.merge_change(cid)
            return "merged", f"结构与安全检查通过，已自动发布（{kind}，提交 {merged[:8]}）"
        auto = (self.cfg.get("supervisor") or {}).get("auto_merge") or {}
        auto_ok = {"data": bool(self.ucfg.get("auto_merge_data", True)),
                   "recognition": bool(auto.get("images", False)),
                   "workflow": bool(auto.get("workflow", False))}[kind]
        unverified = any((rep or {}).get("verification") == "unverified"
                         for rep in (report.get("validation") or {}).values())
        if unverified:
            auto_ok = False
        if conflicts:
            auto_ok = False
        if auto_ok:
            merged = self.sup.merge_change(cid)
            return "merged", f"已合并（{kind}，提交 {merged[:8]}）：{self._short(report['upstream'])}"
        self.store.execute("UPDATE changes SET status='waiting_user' WHERE id=?", (cid,))
        what = {"recognition": "改了工作流用到的识别资源", "workflow": "改了工作流本身", "data": "只改了数据"}[kind]
        self.store.event("warn", "sync", f"{NEEDS_CONFIRM_MERGE}：上游同步 #{sid} {what}，已通过验证，等你批准改动 #{cid}")
        return "waiting_user", (f"上游同步{what}，已通过验证，等你批准：oaf approve {cid}（或在网页面板点批准）")

    def _repair(self, sid, branch, cand, broken, results, diff, instance, kind):
        if self.llm is None:
            return "human", "没有配置大模型，需要你处理（报告里有失效原因）", None
        files: dict = {}
        all_ops: list = []
        diagnoses = []
        for name in broken:
            path = cand / "workflows" / f"{name}.yaml"
            from .workflow.schema import expand_workflow
            raw = expand_workflow(load_yaml(path), cand / "workflows")
            rep = results.get(name) or {}
            frame = None
            failed = (rep.get("replay") or {}).get("failed") or []
            if failed:
                for case, img, _meta in load_cases(cand / "tests" / name):
                    if case == failed[0].get("case"):
                        frame = img
                        break
            used = _resource_names_used(raw)
            res_diff = {f: {k: [x for x in v if x in used] for k, v in d.items()}
                        for f, d in diff.get("resources", {}).items()}
            res_diff = {f: d for f, d in res_diff.items() if any(d.values())}
            current = {}
            try:
                from .workflow.schema import resolve_resources
                allres = resolve_resources(raw, path, [cand / "resources"])
                current = {k: {kk: vv for kk, vv in v.items() if kk not in ("path", "_source")}
                           for k, v in allres.items() if k in used}
            except (WorkflowError, OSError) as e:
                current = {"error": str(e)}
            payload = _repair_context(name, raw, rep, res_diff, current)
            if payload is None:
                return "human", f"{name} 的修复上下文超出长度上限，详见同步报告", None
            content = [{"type": "text", "text": payload}]
            if frame is not None:
                content.append({"type": "image_url", "image_url": {"url": image_to_data_url(frame)}})
            try:
                reply = self.llm.chat([{"role": "system", "content": SYNC_REPAIR_PROMPT},
                                       {"role": "user", "content": content}],
                                      purpose="sync-repair", need_vision=frame is not None)
                proposal = parse_json_reply(reply)
            except (LLMError, BudgetExceeded, ValueError) as e:
                return "human", f"大模型修复没做成：{e}", None
            diagnoses.append(f"{name}：{proposal.get('diagnosis', '')}")
            if proposal.get("action") != "patch" or not proposal.get("ops"):
                return "human", f"大模型诊断：{proposal.get('diagnosis', '')}（没有给出可用的修改，需要你处理）", None
            try:
                new_raw = apply_ops(raw, proposal["ops"], frame)
            except Exception as e:  # noqa: BLE001
                return "human", f"大模型给的修改用不上（{e}），需要你处理", None
            files[f"workflows/{name}.yaml"] = dump_yaml(new_raw)
            all_ops += proposal["ops"]
        rkind = max(kind, classify(all_ops), key=lambda k: KIND_ORDER.get(k, 3))
        note = f"上游同步 #{sid} 后的修复：" + "；".join(diagnoses)
        with self.sup.git_lock:
            rbranch, rcommit = self.ws.propose(SYNC_WORKFLOW, f"repair-{rkind}", files, f"[sync] {note[:120]}",
                                               base=branch, prefix="sync")
        rcid = self.store.execute(
            "INSERT INTO changes(created, workflow, kind, branch, commit_id, status, note) VALUES (?,?,?,?,?,?,?)",
            (time.time(), SYNC_WORKFLOW, rkind, rbranch, rcommit, "proposed", note)).lastrowid
        reports = {}
        all_ok = True
        for name in broken:
            try:
                wf_before = self.sup.load(name)
            except (WorkflowError, OSError):
                wf_before = None
            ok, rep = self.sup.validate_branch(wf_before, rbranch, instance, rkind, name=name)
            reports[name] = rep
            all_ok = all_ok and ok
        self.store.execute("UPDATE changes SET validation=? WHERE id=?",
                           (json.dumps(reports, ensure_ascii=False, default=str), rcid))
        if not all_ok:
            self.store.execute("UPDATE changes SET status='rejected' WHERE id=?", (rcid,))
            bad = [f"{n}（{r.get('failed_step')}）" for n, r in reports.items() if r.get("failed_step")]
            return "human", f"大模型的修复没通过验证：{'、'.join(bad)}，保留在分支 {rbranch}，需要你处理", rcid
        auto = (self.cfg.get("supervisor") or {}).get("auto_merge") or {}
        auto_ok = {"params": auto.get("params", True), "data": auto.get("params", True),
                   "recognition": auto.get("images", False), "workflow": auto.get("workflow", False)}[rkind]
        unverified = any((rep or {}).get("verification") == "unverified" for rep in reports.values())
        if unverified:
            auto_ok = False
        if auto_ok:
            merged = self.sup.merge_change(rcid)
            return "merged", f"提交 {merged[:8]}", rcid
        self.store.execute("UPDATE changes SET status='waiting_user' WHERE id=?", (rcid,))
        if unverified:
            note += "；缺少回放样本，修复已标记为未验证"
        return "waiting_user", note, rcid

    def _translate(self, cand: Path, base: str, diff: dict, instance: str | None) -> list[dict]:
        tcfg = self.ucfg.get("translate") or {}
        schemes_doc = load_yaml(cand / UP / "assttyys" / "schemes.yaml") if (
            cand / UP / "assttyys" / "schemes.yaml").exists() else {}
        schemes = (schemes_doc or {}).get("schemes") or {}
        changed_funcs = {int(x) for x in diff.get("funcs_changed", []) if x.isdigit()}
        out = []
        mps = tcfg.get("max_per_sync")
        budget = None if mps in (None, "") else int(mps)    # None: no limit (the default)
        for scheme in tcfg.get("schemes") or []:
            if budget is not None and budget <= 0:
                out.append({"scheme": scheme, "status": "skipped", "message": "超过每次同步的翻译上限 max_per_sync"})
                continue
            if scheme not in schemes:
                out.append({"scheme": scheme, "status": "skipped", "message": "上游 schemes.yaml 里没有这个方案"})
                continue
            name = "ass_" + hashlib.sha1(scheme.encode("utf-8")).hexdigest()[:8]
            exists = (cand / "workflows" / f"{name}.yaml").exists()
            if exists and not (set(schemes[scheme]) & changed_funcs):
                out.append({"scheme": scheme, "workflow": name, "status": "unchanged",
                            "message": "方案用到的功能这次没变，不用重新翻译"})
                continue
            if budget is not None:
                budget -= 1
            out.append(self._translate_one(cand, base, scheme, name, schemes[scheme], instance))
        return out

    def _translate_one(self, cand: Path, base: str, scheme: str, name: str, func_ids: list, instance) -> dict:
        item = {"scheme": scheme, "workflow": name}
        funcs = []
        for fid in func_ids:
            p = cand / UP / "assttyys" / "funcs" / f"{int(fid):03d}.yaml"
            if p.exists():
                funcs.append(p.read_text(encoding="utf-8")[:6000])
        src_dir = self.cache / "assttyys" / "src" / "common" / "funcList"
        sources = []
        for fid in func_ids:
            for f in sorted(src_dir.glob(f"{int(fid):03d}*.ts")) if src_dir.is_dir() else []:
                sources.append(f"// {f.name}\n" + f.read_text(encoding="utf-8", errors="replace")[:5000])
        example = ""
        ex = cand / "workflows" / "orochi.yaml"
        if ex.exists():
            example = ex.read_text(encoding="utf-8")[:5000]
        user = {"scheme": scheme, "workflow_name": name, "func_ids": func_ids,
                "converted_funcs": "\n---\n".join(funcs)[:40000],
                "autojs_sources": "\n".join(sources)[:30000], "example_workflow": example}
        try:
            reply = self.llm.chat([{"role": "system", "content": TRANSLATE_PROMPT},
                                   {"role": "user", "content": json.dumps(user, ensure_ascii=False)}],
                                  purpose="translate", need_vision=False)
            data = parse_json_reply(reply)
        except (LLMError, BudgetExceeded, ValueError) as e:
            return {**item, "status": "failed", "message": f"大模型翻译没做成：{e}"}
        wf = data.get("workflow")
        if not isinstance(wf, dict):
            return {**item, "status": "failed", "message": "大模型没有返回工作流"}
        wf.update(format=1, name=name, title=f"{scheme}（assttyys 翻译）")
        wf["source"] = {"from": "assttyys_autojs", "scheme": scheme, "license": "MIT",
                        "copyright": "Copyright (c) 2019 Chaos", "translated_by": "llm"}
        problem = _sensitive_problem(wf)
        if problem:
            return {**item, "status": "rejected", "message": problem}
        try:
            load_workflow(wf, [cand / "resources"])
        except WorkflowError as e:
            return {**item, "status": "rejected", "message": f"翻译结果格式不对：{e}"}
        note = f"大模型翻译 assttyys 方案「{scheme}」：{str(data.get('notes', ''))[:300]}"
        with self.sup.git_lock:
            branch, commit = self.ws.propose(name, "workflow", {f"workflows/{name}.yaml": dump_yaml(wf)},
                                             f"[sync] {note[:120]}", base=base, prefix="sync")
        cid = self.store.execute(
            "INSERT INTO changes(created, workflow, kind, branch, commit_id, status, note) VALUES (?,?,?,?,?,?,?)",
            (time.time(), name, "workflow", branch, commit, "proposed", note)).lastrowid
        if self._auto_publish_enabled() and self._upstream_owned(wf) and self._upstream_owned(
                (load_yaml(cand / "workflows" / f"{name}.yaml") or {})):
            try:
                wf_before = self.sup.load(name)
            except (WorkflowError, OSError):
                wf_before = None
            ok, rep = self._validate_upstream_branch(wf_before, name, branch, "workflow")
        else:
            ok, rep = self.sup.validate_branch(None, branch, instance, "workflow", name=name)
        self.store.execute("UPDATE changes SET validation=? WHERE id=?", (json.dumps(rep, ensure_ascii=False), cid))
        if not ok:
            self.store.execute("UPDATE changes SET status='rejected' WHERE id=?", (cid,))
            return {**item, "status": "rejected", "change_id": cid,
                    "message": f"没通过验证（{rep.get('failed_step')}）：{rep.get('error', '')}"}
        if self._auto_publish_enabled() and self._upstream_owned(wf):
            merged = self.sup.merge_change(cid)
            return {**item, "status": "merged", "change_id": cid,
                    "message": f"��ͨ����ʽ���ͨ�����Զ����� {merged[:8]}"}
        # New workflows keep the existing approval policy when auto_publish is disabled.
        self.store.execute("UPDATE changes SET status='waiting_user' WHERE id=?", (cid,))
        return {**item, "status": "waiting_user", "change_id": cid,
                "message": f"已通过格式检查，等你批准：oaf approve {cid}" + (
                    "（基于本次同步的候选分支，批准会连同步一起合并）" if base != "main" else "")}

    # .............................................................. rollback
    def rollback(self, sync_id: int | None = None) -> str:
        self.refresh()
        if sync_id is None:
            rows = self.store.query("SELECT * FROM syncs WHERE status='merged' AND merged_commit IS NOT NULL "
                                    "ORDER BY id DESC LIMIT 1")
        else:
            rows = self.store.query("SELECT * FROM syncs WHERE id=?", (sync_id,))
        if not rows:
            raise SyncError("没有可以回滚的同步（只有已合并的同步能回滚）")
        s = rows[0]
        if s["status"] != "merged" or not s["merged_commit"]:
            raise SyncError(f"同步 #{s['id']} 的状态是 {s['status']}，只有已合并的同步能回滚")
        commits = []
        if s.get("report_path"):
            report_path = Path(s["report_path"]).with_suffix(".json")
            if report_path.is_file():
                commits = json.loads(report_path.read_text(encoding="utf-8")).get("published_commits") or []
        if not commits:
            commits = [s["merged_commit"]]
        with self.sup.git_lock:
            commit = self.ws.revert_many(commits, f"[sync] 回滚上游同步 #{s['id']}，回到上一版转换结果")
        self.store.execute("UPDATE syncs SET status='rolled_back' WHERE id=?", (s["id"],))
        for cid in json.loads(s["change_ids"] or "[]"):
            self.store.execute("UPDATE changes SET status='rolled_back' WHERE id=? AND status='merged'", (cid,))
        self.store.event("warn", "sync", f"已回滚上游同步 #{s['id']}（提交 {commit[:8]}）")
        self.programs.index(self.ws.path, "main")
        return commit

    # .............................................................. report
    def _write_report(self, sid: int, report: dict) -> Path:
        self.reports.mkdir(parents=True, exist_ok=True)
        (self.reports / f"sync-{sid:04d}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        path = self.reports / f"sync-{sid:04d}.md"
        path.write_text(render_report(report), encoding="utf-8")
        return path


def _sensitive_problem(wf: dict) -> str | None:
    for st in wf.get("states") or []:
        text = json.dumps({k: st.get(k) for k in ("id", "desc", "title")}, ensure_ascii=False)
        for word in SENSITIVE:
            if word in text and st.get("sensitive") != word:
                return f"状态 {st.get('id')} 涉及「{word}」但没有标 sensitive，拒绝"
    return None


def render_report(r: dict) -> str:
    L = [f"# 上游同步 #{r.get('id')}", "",
         f"- 结果：{r.get('status')} - {r.get('message', '')}",
         f"- 开始：{r.get('started')}，结束：{r.get('finished', '')}，触发：{r.get('trigger')}"]
    up = r.get("upstream") or {}
    for n, info in SOURCE_INFO.items():
        if isinstance(up.get(n), dict):
            u = up[n]
            extra = "（本次没拉到，沿用上一版）" if u.get("kept") else ("（转换失败，沿用上一版）" if u.get(
                "conversion_failed") else "")
            L.append(f"- {info['label']}：{u.get('commit', '')[:12]} {u.get('commit_time', '')} {u.get('url', '')}{extra}")
    if r.get("branch"):
        L.append(f"- 候选分支：{r['branch']}")
    if r.get("change_ids"):
        L.append(f"- 改动编号：{', '.join('#' + str(c) for c in r['change_ids'])}")
    if r.get("errors"):
        L += ["", "## 错误", ""] + [f"- {e}" for e in r["errors"]]
    if r.get("notes"):
        L += ["", "## 说明", ""] + [f"- {e}" for e in r["notes"]]
    conv = r.get("conversion") or {}
    if conv:
        L += ["", "## 转换结果", ""]
        a = conv.get("assttyys")
        if a:
            L.append(f"- assttyys：{a.get('colors')} 个比色资源，{a.get('funcs')} 个功能（{len(a.get('needs_translation', []))} 个含自定义逻辑，"
                     f"需要大模型翻译），{a.get('schemes')} 个方案，解析出错 {len(a.get('parse_errors', []))} 个")
        o = conv.get("oas")
        if o:
            L.append(f"- OAS：{o.get('tasks')} 个任务，{o.get('resources')} 个识别资源，导航 {o.get('navigation')}")
    d = r.get("diff")
    if d:
        f = d["files"]
        L += ["", "## 差异", "",
              f"- 文件：新增 {len(f['added'])}，删除 {len(f['removed'])}，修改 {len(f['modified'])}",
              f"- 图片：新增 {d['images']['added']}，删除 {d['images']['removed']}，修改 {d['images']['modified']}"]
        if d.get("funcs_changed"):
            L.append(f"- assttyys 功能变化：{', '.join(d['funcs_changed'][:60])}")
        for rel, rd in list(d.get("resources", {}).items())[:40]:
            L.append(f"- {rel}：新增 {len(rd['added'])} 删除 {len(rd['removed'])} 修改 {len(rd['changed'])}"
                     + (f"（修改：{', '.join(rd['changed'][:10])}）" if rd["changed"] else ""))
        wf_files = [x for k in ("added", "removed", "modified") for x in f[k] if x.startswith("workflows/")]
        if wf_files:
            L.append(f"- 工作流文件：{', '.join(wf_files)}")
    if r.get("affected") is not None:
        L += ["", "## 验证", ""]
        if not r["affected"]:
            L.append("- 没有工作流受影响")
        for name, rep in (r.get("validation") or {}).items():
            if rep.get("failed_step"):
                L.append(f"- {name}：没通过（{rep['failed_step']}）{rep.get('error', '')}")
            else:
                suffix = {"unverified": "（未验证：缺少回放样本）",
                          "structural": "（仅完成离线结构与安全检查，未做业务回放）"}.get(
                              rep.get("verification"), "")
                L.append(f"- {name}：" + "，".join(rep.get("steps", [])) + suffix)
    if r.get("repair"):
        L += ["", "## 修复", "", f"- {r['repair']['status']}：{r['repair']['message']}"]
    for t in r.get("translations") or []:
        L.append(f"- 翻译「{t.get('scheme')}」→ {t.get('workflow', '')}：{t.get('status')} {t.get('message', '')}")
    if r.get("program_catalog"):
        L += ["", "## 统一脚本目录（收录不等于可执行）", ""]
        for source, counts in r["program_catalog"].items():
            L.append(f"- {source}：{counts['tasks']} 个任务、{counts['components']} 个组件")
    for t in r.get("program_translations") or []:
        L.append(f"- 脚本转换 #{t['id']}：{t['status']} {t.get('message', '')}")
    if r.get("needs_translation"):
        L += ["", "## 含自定义逻辑、需要大模型翻译的功能", "", "、".join(r["needs_translation"])]
    if r.get("parse_errors"):
        L += ["", "## 解析出错", ""] + [f"- {e}" for e in r["parse_errors"]]
    tb = r.get("conversion_tracebacks") or {}
    if r.get("traceback"):
        tb = {**tb, "sync": r["traceback"]}
    if tb:
        L += ["", "## 出错位置", ""]
        for k, v in tb.items():
            L += [f"{k}:", "", "```", v.strip(), "```", ""]
    return "\n".join(L) + "\n"


def schedule_loop(manager: SyncManager, stop: threading.Event, poll_s: float = 60) -> None:
    """Background loop for ``oaf web`` / ``oaf sync --loop``: run a sync whenever one is due."""
    while not stop.is_set():
        try:
            if manager.due():
                manager.sync(trigger="schedule")
        except SyncError as e:
            logger.info("scheduled sync skipped: %s", e)
        except Exception:  # noqa: BLE001
            logger.exception("scheduled sync crashed")
        stop.wait(poll_s)
