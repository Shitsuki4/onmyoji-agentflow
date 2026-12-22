"""Convert OnmyojiAutoScript (GPLv3) recognition assets.

Input: an OAS checkout (``tasks/<Task>/**/{image,click,swipe,ocr,long_click,list}.json``
and ``tasks/GameUi/default_pages.py``). Output: ``<out>/<Task>.yaml`` plus the
template images copied to ``<out>/images/<Task>/``, and ``<out>/navigation.yaml``.

Resource names follow OAS's generated ``assets.py``: ``I_`` image, ``C_`` click,
``S_`` swipe, ``O_`` ocr, ``L_`` long click, ``LIST_`` list, all upper case.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path, PureWindowsPath


from ..yamlio import dump_yaml

PREFIX = {"image": "I_", "click": "C_", "swipe": "S_", "ocr": "O_", "long_click": "L_", "list": "LIST_"}


def _contained_path(root: Path, candidate: Path, *, description: str) -> Path:
    """Resolve a source/output path and reject traversal or symlink escapes."""
    root = root.resolve()
    resolved_root = root
    resolved = candidate.resolve()
    try:
        resolved.relative_to(resolved_root)
    except ValueError as error:
        raise ValueError(f"{description} escapes allowed directory: {candidate}") from error
    return resolved


def _relative_to_root(root: Path, candidate: Path) -> Path:
    """Resolve a candidate under a possibly relative root and return its relative path."""
    return _contained_path(root, candidate, description="OAS source path").relative_to(root.resolve())


def classify(item: dict) -> str | None:
    """Same rules as OAS dev_tools/assets_extract.py: decide the rule type from the keys."""
    if "imageName" in item:
        return "image"
    if "duration" in item:
        return "long_click"
    if "list" in item and "direction" in item:
        return "list"
    if "keyword" in item:
        return "ocr"
    if "mode" in item and "itemName" in item:
        return "swipe"
    if "itemName" in item and "roiFront" in item:
        return "click"
    return None


def _roi(text) -> list[int]:
    if isinstance(text, (list, tuple)):
        return [int(round(float(v))) for v in text]
    return [int(round(float(v))) for v in str(text).split(",")]


def _xywh_to_rect(r):
    x, y, w, h = r
    return [x, y, x + w, y + h]


def convert_task(task_dir: Path, out_dir: Path, task_name: str | None = None) -> dict:
    """Convert one OAS task folder. Returns {"resources": n, "images": n, "missing": [...]}."""
    task_name = task_name or task_dir.name
    resources: dict[str, dict] = {}
    missing: list[str] = []
    n_images = 0
    task_root = task_dir.resolve()
    for jf in sorted(task_root.rglob("*.json")):
        jf = _contained_path(task_root, jf, description="OAS resource JSON")
        if any("temp" in part.lower() for part in jf.relative_to(task_root).parts[:-1]):
            continue   # OAS keeps scratch files in temp/ folders; only look inside the task itself
        try:
            data = json.loads(jf.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError) as error:
            raise ValueError(f"invalid OAS resource JSON {jf}: {error}") from error
        items = data if isinstance(data, list) else [data]
        if not items or not isinstance(items[0], dict):
            raise ValueError(f"invalid OAS resource shape in {jf}: expected an object or non-empty object list")
        kind = classify(items[0])
        if kind is None:
            raise ValueError(f"unknown OAS resource type in {jf}")
        for index, it in enumerate(items):
            if not isinstance(it, dict):
                raise ValueError(f"invalid OAS resource entry in {jf} at index {index}")
            item_kind = classify(it)
            if item_kind is None:
                raise ValueError(f"unknown OAS resource type in {jf} at index {index}")
            name_src = it.get("itemName") or it.get("name")
            if not name_src:
                raise ValueError(f"OAS resource entry has no itemName/name in {jf} at index {index}")
            name = PREFIX[item_kind] + name_src.upper()
            desc = it.get("description", "")
            if item_kind == "image":
                image_name = it.get("imageName")
                if not isinstance(image_name, str) or not image_name:
                    raise ValueError(f"invalid imageName in {jf} at index {index}")
                # Upstream metadata may be converted on a different OS from
                # the one that produced it. Reject Windows absolute and UNC
                # paths even when this converter is running on POSIX, where
                # pathlib would otherwise treat them as ordinary filenames.
                windows_image_path = PureWindowsPath(image_name)
                if windows_image_path.drive or windows_image_path.is_absolute():
                    raise ValueError(f"OAS image source escapes allowed directory: {image_name}")
                src = _contained_path(task_root, jf.parent / image_name, description="OAS image source")
                source_rel = src.relative_to(task_root).as_posix()
                rel = (Path("images") / task_name / source_rel).as_posix()
                dst = _contained_path(out_dir, out_dir / rel, description="OAS image output")
                if src.is_file():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, dst)
                    n_images += 1
                else:
                    missing.append(str(src))
                front = _roi(it["roiFront"])
                resources[name] = {
                    "type": "image", "file": rel, "roi": _roi(it["roiBack"]), "front": front,
                    "threshold": float(it.get("threshold", 0.8)), "desc": desc,
                    "method": it.get("method", "Template matching"),
                    "roi_expand": 2,  # OAS RuleImage.ROI_BACK_EXPAND, before image matching.
                }
                if it.get("method") == "Masked template matching":
                    mask = _contained_path(task_root, src.with_name(src.stem + "_mask" + src.suffix),
                                           description="OAS mask source")
                    if mask.is_file():
                        mask_rel = str(Path(rel).with_name(mask.name)).replace("\\", "/")
                        destination = _contained_path(out_dir, out_dir / mask_rel, description="OAS mask output")
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(mask, destination)
                        resources[name]["mask_file"] = mask_rel
                        n_images += 1
                    else:
                        missing.append(str(mask))
            elif item_kind == "click":
                # OAS RuleClick: the click area is roi_front (x, y, w, h)
                resources[name] = {"type": "click", "rect": _xywh_to_rect(_roi(it["roiFront"])), "desc": desc}
            elif item_kind == "long_click":
                resources[name] = {"type": "click", "rect": _xywh_to_rect(_roi(it["roiFront"])),
                                   "press_ms": int(it.get("duration", 1000)), "desc": desc}
            elif item_kind == "swipe":
                # OAS RuleSwipe: roi_front = start area, roi_back = end area
                resources[name] = {"type": "swipe", "from": _xywh_to_rect(_roi(it["roiFront"])),
                                   "to": _xywh_to_rect(_roi(it["roiBack"])), "desc": desc}
            elif item_kind == "ocr":
                resources[name] = {"type": "ocr", "roi": _roi(it["roiFront"]), "mode": str(it.get("mode", "Full")),
                                   "keyword": it.get("keyword", ""), "desc": desc}
            elif item_kind == "list":
                resources[name] = {"type": "list", "roi": _roi(it["roiBack"]), "direction": it.get("direction"),
                                   "items": it.get("list"), "desc": desc}
    doc = {
        "source": "OnmyojiAutoScript",
        "source_url": "https://github.com/nearaura/OnmyojiAutoScript",
        "license": "GPL-3.0",
        "task": task_name,
        "resources": resources,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    workflow_path = _contained_path(out_dir, out_dir / f"{task_name}.yaml", description="OAS workflow output")
    workflow_path.parent.mkdir(parents=True, exist_ok=True)
    workflow_path.write_text(dump_yaml(doc), encoding="utf-8")
    return {"resources": len(resources), "images": n_images, "missing": missing,
            "complete": not missing,
            "error": ("missing image files: " + ", ".join(missing)) if missing else None}


def _asset_class_map(tasks_dir: Path) -> dict[str, str]:
    """Map ``GameUiAssets`` -> ``GameUi`` by reading every tasks/*/assets.py."""
    out = {}
    for f in tasks_dir.glob("**/assets.py"):
        for m in re.finditer(r"^class\s+(\w+)\s*[:(]", f.read_text(encoding="utf-8", errors="ignore"), re.M):
            out[m.group(1)] = f.parent.relative_to(tasks_dir).as_posix().replace("/", "_")
    return out


def convert_navigation(tasks_dir: Path, out_dir: Path) -> dict:
    """Parse the complete registry including composites and task-local pages."""
    from .navigation import read_navigation
    doc = read_navigation(tasks_dir, _asset_class_map(tasks_dir))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "navigation.yaml").write_text(dump_yaml(doc), encoding="utf-8")
    return {"pages": len(doc["pages"]), "links": len(doc["links"])}


def task_candidates(tasks_dir: Path) -> list[tuple[Path, str]]:
    """Return the task/name pairs used by the converter."""
    candidates = []
    for directory in sorted(tasks_dir.iterdir()):
        if not directory.is_dir() or directory.name.startswith(("_", ".")):
            continue
        if directory.name == "Component":
            candidates.extend((child, f"Component_{child.name}")
                              for child in sorted(directory.iterdir()) if child.is_dir())
        else:
            candidates.append((directory, directory.name))
    return candidates


def convert(oas_root: str | os.PathLike, out_dir: str | os.PathLike, tasks: list[str] | None = None,
            navigation: bool = True) -> dict:
    root = Path(oas_root)
    tasks_dir = root / "tasks"
    if not tasks_dir.is_dir():
        raise FileNotFoundError(f"{tasks_dir} 不存在：请指向 OnmyojiAutoScript 仓库根目录")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = {"tasks": {}}
    candidates = task_candidates(tasks_dir)
    selected_tasks = None if tasks is None else set(tasks)
    if selected_tasks is not None:
        # Selected task compilers can use shared image namespaces even when
        # those helper tasks were not selected for translation. Prepare only
        # their missing resource YAMLs and keep helper tasks out of the report.
        dependencies = {
            "GlobalGame", "GameUi", "Restart", "Component_GeneralBuff",
            "Component_GeneralInvite", "Component_SwitchAccount",
            "Component_GeneralBattle", "Component_Costume", "Pets",
            "WantedQuests", "KekkaiUtilize", "KekkaiActivation", "DyeTrials",
        }
        for folder, name in candidates:
            if name in selected_tasks or name not in dependencies or (out / f"{name}.yaml").is_file():
                continue
            if not any(folder.rglob("*.json")):
                continue
            result = convert_task(folder, out, name)
            dep_report = report.setdefault("dependencies", {})
            dep_report[name] = {**result, "task": name}
            dep_report[name]["status"] = "complete" if result["complete"] else "incomplete"
    for d, name in candidates:
        if selected_tasks is not None and name not in selected_tasks:
            continue
        try:
            r = convert_task(d, out, name)
            r["status"] = "complete" if r["complete"] else "incomplete"
            if not r["complete"]:
                r["task"] = name
        except Exception as error:  # isolate one corrupt task folder from the rest
            r = {"resources": 0, "images": 0, "missing": [], "complete": False,
                 "status": "failed", "error": f"{type(error).__name__}: {error}"}
        if r["resources"] or r["error"]:
            report["tasks"][name] = r
    if navigation:
        try:
            report["navigation"] = convert_navigation(tasks_dir, out)
        except FileNotFoundError:
            report["navigation"] = None
    return report
