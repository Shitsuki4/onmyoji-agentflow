"""Inventory executable upstream entries and snapshot their code as inert text.

This is deliberately separate from resource conversion: an indexed Python/AutoJS
program is not yet an executable format:1 workflow. Never import upstream code.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
import warnings
from pathlib import Path

from ..yamlio import dump_yaml, load_yaml

CATALOG_VERSION = 1
ASSTTYYS_REGISTRY_PINS = {
    "src/common/funcListIndex.ts": "816b533c14bcd9fe5db8e5486b522e516cae2a00d40c1aaa8444e56a728b1b9f",
    "src/system/script.ts": "839c55ffb354cc307170fa55babdfa64a1f8c339f1a54f94c23231d8d7fed3bd",
}
ASSTTYYS_COMPONENT_REGISTRY = "1baed1c692053fad2a1828410b9223b720b73a76bdf3b49da4d53ab38fe76d78"


def _pinned_assttyys_registry(root, folder):
    """Only the audited registry and getFuncList prove absent IDs are skipped."""
    if not folder.is_dir():
        return False
    for path, expected in ASSTTYYS_REGISTRY_PINS.items():
        source = root / path
        if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != expected:
            return False
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()
             if p.is_file() and p.suffix in (".ts", ".js")}
    digest = hashlib.sha256(json.dumps(files, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return digest == ASSTTYYS_COMPONENT_REGISTRY


def _inside(root: Path, path: Path) -> bool:
    return path.resolve().is_relative_to(root.resolve()) and path.is_file()


def _input_fingerprint(root: Path, paths) -> str:
    """Hash source inputs used to decide whether conversion can be reused."""
    root = Path(root).resolve()
    h = hashlib.sha256()
    for path in sorted({Path(path).resolve() for path in paths}, key=lambda item: item.as_posix()):
        if not path.resolve().is_relative_to(root.resolve()):
            continue
        h.update(path.relative_to(root).as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes() if path.is_file() else b"MISSING")
        h.update(b"\0")
    return h.hexdigest()


def _implementation_fingerprint(*names: str) -> str:
    """Include converter implementation in reuse keys for converted artifacts."""
    package = Path(__file__).parent
    h = hashlib.sha256()
    for name in sorted(set(names)):
        path = package / name
        h.update(name.encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes().replace(b"\r\n", b"\n"))
        h.update(b"\0")
    return h.hexdigest()


def assttyys_func_fingerprint(root: Path, script: Path, color_names=None,
                              color_definitions=None) -> str:
    common = root / "src" / "common"
    source = _input_fingerprint(root, [script])
    script_text = script.read_text(encoding="utf-8-sig")
    names = (re.findall(r"['\"]([^'\"]+)['\"]", script_text) if color_names is None else
             [name for name in color_names if name in script_text])
    used_names = sorted(set(names))
    names_digest = hashlib.sha256(json.dumps(sorted(used_names), ensure_ascii=False).encode()).hexdigest()
    definition_map = color_definitions or {}
    used_definitions = {name: definition_map[name] for name in used_names if name in definition_map}
    definitions_digest = hashlib.sha256(json.dumps(used_definitions, sort_keys=True,
                                                  ensure_ascii=False).encode()).hexdigest()
    implementation = _implementation_fingerprint("assttyys.py", "jsliteral.py", "../yamlio.py")
    return hashlib.sha256(f"{source}:{names_digest}:{definitions_digest}:{implementation}".encode()).hexdigest()


def oas_task_fingerprint(root: Path, task_dir: Path, resource_files=()) -> str:
    from .oas import classify

    paths = []
    for json_path in sorted(task_dir.rglob("*.json")):
        if any("temp" in part.lower() for part in json_path.relative_to(task_dir).parts[:-1]):
            continue
        paths.append(json_path)
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
        items = data if isinstance(data, list) else [data]
        if not items or not isinstance(items[0], dict):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            image_name = item.get("imageName")
            if not image_name:
                continue
            image = json_path.parent / image_name
            paths.append(image)
            if item.get("method") == "Masked template matching":
                paths.append(image.with_name(image.stem + "_mask" + image.suffix))
    source = _input_fingerprint(root, paths)
    # Resource snapshots are emitted by the OAS converter. Include the page
    # registry lowering as it controls the shared navigation.yaml dependency.
    # Navigation has its own registry fingerprint. Coupling it to every task
    # would defeat task-level reuse when only page lowering changes.
    from .oas_native import native_builder_modules
    builder_files = sorted(f"{name}.py" for name in native_builder_modules())
    implementation = _implementation_fingerprint("oas.py", "oas_native.py", "navigation_native.py",
                                                 "../yamlio.py", *builder_files)
    return hashlib.sha256(f"{source}:{implementation}".encode()).hexdigest()


def assttyys_builder_fingerprint() -> str:
    from .build_mvp import builder_version_fingerprint
    return builder_version_fingerprint()


def oas_navigation_fingerprint(root: Path) -> str:
    tasks = root / "tasks"
    paths = [tasks / "GameUi" / "default_pages.py", tasks / "GameUi" / "page.py",
             tasks / "GameUi" / "navigator.py"]
    paths.extend(tasks.glob("*/page.py"))
    paths.extend(tasks.glob("*/assets.py"))
    source = _input_fingerprint(root, paths)
    implementation = _implementation_fingerprint("navigation.py", "navigation_native.py", "oas.py",
                                                 "../yamlio.py")
    return hashlib.sha256(f"{source}:{implementation}".encode()).hexdigest()


def _python_imports(root: Path, path: Path, text: str):
    # Parse untrusted upstream source without surfacing legacy SyntaxWarnings
    # from strings and docstrings. These warnings do not affect the AST or
    # converter behavior, and are common in upstream Windows-path examples.
    # Leave other SyntaxWarnings visible, and keep syntax failures visible to
    # the existing caller.
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r"invalid escape sequence.*",
                                category=SyntaxWarning)
        tree = ast.parse(text, filename=path.relative_to(root).as_posix())
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
            parent = root
        elif isinstance(node, ast.ImportFrom):
            parent = path.parent
            if node.level:
                for _ in range(node.level - 1):
                    parent = parent.parent
            else:
                parent = root
            prefix = node.module or ""
            names = [prefix] + [f"{prefix}.{a.name}".strip(".") for a in node.names if a.name != "*"]
        else:
            continue
        for name in names:
            target = parent.joinpath(*name.split("."))
            for candidate in (target.with_suffix(".py"), target / "__init__.py"):
                if _inside(root, candidate):
                    yield candidate


def _typescript_imports(root: Path, path: Path, text: str):
    for name in re.findall(r"(?:from\s*|require\(\s*)['\"]([^'\"]+)['\"]", text):
        if name.startswith("@/"):
            target = root / "src" / name[2:]
        elif name.startswith("."):
            target = path.parent / name
        else:
            continue
        for candidate in (target.with_suffix(".ts"), target / "index.ts"):
            if _inside(root, candidate):
                yield candidate


def build_catalog(source: str, root: Path, converted: Path, commit: str = "", *, previous: Path | None = None) -> dict:
    """Write programs/index.yaml and one shared, complete source snapshot.

    OAS entries are all script_task.py files. assttyys entries are every scheme
    and every funcList component, including ones not referenced by a scheme.
    Fingerprints cover transitive local imports, config and recognition assets;
    an unrelated upstream commit alone does not invalidate an entry.
    """
    root, converted = Path(root).resolve(), Path(converted).resolve()
    dest = converted / "programs"
    if previous is not None:
        old_objects = Path(previous) / "resources" / "upstream" / source / "programs" / "objects"
        if old_objects.is_dir():
            import shutil
            target = dest / "objects"
            target.mkdir(parents=True, exist_ok=True)
            # Retain immutable sources needed by currently published workflows.
            # Pending/unpublished translation jobs can still read their pinned
            # Git commit and need not grow every subsequent catalog snapshot.
            referenced = set()
            for workflow_path in (Path(previous) / "workflows").glob("*.yaml"):
                workflow = load_yaml(workflow_path) or {}
                metadata = workflow.get("source") or {}
                if metadata.get("origin") == source:
                    referenced.update((metadata.get("source_objects") or {}).values())
            for old in old_objects.glob("*.txt"):
                if old.stem not in referenced:
                    continue
                if not (target / old.name).exists():
                    shutil.copyfile(old, target / old.name)
    entries = []
    snapshots = {}
    dependency_cache = {}

    def dependencies(seeds):
        todo, found, errors = list(seeds), set(), []
        while todo:
            path = todo.pop().resolve()
            if path in found or not _inside(root, path):
                continue
            found.add(path)
            if path not in dependency_cache:
                text = path.read_text(encoding="utf-8-sig")
                parser = _python_imports if path.suffix == ".py" else _typescript_imports
                try:
                    refs = list(parser(root, path, text))
                    dependency_cache[path] = (text, refs, None)
                except (SyntaxError, ValueError) as error:
                    dependency_cache[path] = (text, [], str(error))
            text, refs, error = dependency_cache[path]
            snapshots[path.relative_to(root).as_posix()] = text
            if error:
                errors.append(f"{path.relative_to(root).as_posix()}: {error}")
            todo.extend(refs)
        return sorted(p.relative_to(root).as_posix() for p in found), errors

    resource_hashes = {}

    def add(identifier, title, kind, seeds, resource_files, **extra):
        files, errors = dependencies(seeds)
        resource_files = sorted(set(resource_files))
        assets = {}
        for rel in resource_files:
            if rel not in resource_hashes:
                path = converted / rel
                h = hashlib.sha256(path.read_bytes())
                doc = load_yaml(path) or {}
                for spec in (doc.get("resources") or {}).values():
                    for asset_field in ("file", "mask_file"):
                        image = spec.get(asset_field)
                        if image:
                            img = path.parent / image
                            h.update(img.read_bytes() if _inside(converted, img) else b"MISSING")
                resource_hashes[rel] = h.hexdigest()
            assets[rel] = resource_hashes[rel]
        fingerprint_extra = {key: value for key, value in extra.items()
                             if key not in ("input_fingerprint", "navigation_fingerprint")}
        material = {"version": CATALOG_VERSION, "id": identifier, "extra": fingerprint_extra,
                    "files": {f: hashlib.sha256(snapshots[f].encode()).hexdigest() for f in files},
                    "resources": assets}
        digest = hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        entries.append({"id": identifier, "source": source, "title": title, "kind": kind,
                        "workflow": extra.get("native_workflow") or
                        f"{source}_" + hashlib.sha256(identifier.encode()).hexdigest()[:12],
                        "fingerprint": digest, "commit": commit, "files": files,
                        "source_objects": {f: hashlib.sha256(snapshots[f].encode()).hexdigest()
                                           for f in files},
                        "entry_files": sorted(p.relative_to(root).as_posix() for p in seeds),
                        "resource_files": resource_files, "errors": errors, **extra})

    if source == "oas":
        from .oas_native import OAS_NATIVE_WORKFLOWS
        from .recipes import OAS_SCOPES
        report_path = converted / "report.json"
        conversion_report = (load_yaml(report_path) or {}) if report_path.is_file() else {}
        incomplete_tasks = {name for name, item in (conversion_report.get("tasks") or {}).items()
                            if item.get("status") in ("incomplete", "failed")}
        nav_path = converted / "navigation.yaml"
        nav_fingerprint = oas_navigation_fingerprint(root) if nav_path.is_file() else None
        from .oas_native import native_builder_modules
        builder_files = sorted(f"{name}.py" for name in native_builder_modules())

        if not (root / "tasks").is_dir():
            raise ValueError("OAS 缺少 tasks 目录")
        for script in sorted((root / "tasks").rglob("script_task.py")):
            if any(part.startswith((".", "__")) for part in script.relative_to(root).parts):
                continue
            task = script.parent.relative_to(root / "tasks").as_posix()
            # Include task-local helpers/config even when OAS loads them dynamically.
            seeds = list(script.parent.rglob("*.py"))
            files, _ = dependencies(seeds)
            # PageRegistry.load_all_pages() imports these modules dynamically.
            # An import-only closure omits reachable task pages and their assets.
            # Keep them in the owning source fingerprint, never import the code.
            if any(rel.startswith("tasks/GameUi/") for rel in files):
                pages = sorted((root / "tasks").glob("*/page.py"))
                seeds = sorted(set(seeds + pages))
                files, _ = dependencies(seeds)
            task_names = {task.replace("/", "_")}
            for rel in files:
                parts = Path(rel).parts
                if len(parts) >= 3 and parts[0] == "tasks":
                    task_names.add("_".join(parts[1:3]) if parts[1] == "Component" else parts[1])
            refs = [f"{name}.yaml" for name in sorted(task_names) if (converted / f"{name}.yaml").is_file()]
            if (converted / "navigation.yaml").is_file():
                refs.append("navigation.yaml")
            native_workflow = OAS_NATIVE_WORKFLOWS.get(task)
            native = {"native_workflow": native_workflow} if native_workflow else {}
            if task in incomplete_tasks:
                native["conversion_status"] = "incomplete"
            task_input_fingerprint = oas_task_fingerprint(root, script.parent, refs)
            if native_workflow:
                builder_name = native_workflow.removeprefix("oas_")
                native_impl = _implementation_fingerprint("oas_native.py", *builder_files)
                task_input_fingerprint = hashlib.sha256(
                    (task_input_fingerprint + ":" + native_impl + ":" + builder_name).encode()).hexdigest()
            add(f"oas:{task}", task, "task", seeds, refs, entrypoint=script.relative_to(root).as_posix(),
                input_fingerprint=task_input_fingerprint,
                **native, **({"navigation_fingerprint": nav_fingerprint} if nav_fingerprint else {}))
            for variant, description in OAS_SCOPES.get(task, {}).items():
                add(f"oas:{task}#{variant}", description, "task", seeds, refs,
                    entrypoint=script.relative_to(root).as_posix(), variant=variant, scope_description=description,
                    input_fingerprint=task_input_fingerprint,
                    **({"conversion_status": "incomplete"} if task in incomplete_tasks else {}),
                    **({"navigation_fingerprint": nav_fingerprint} if nav_fingerprint else {}))
    elif source == "assttyys":
        folder = root / "src" / "common" / "funcList"
        common = root / "src" / "common"
        color_sources = (common / "multiDetectColors.ts").is_file() and (common / "multiFindColors.ts").is_file()
        if color_sources:
            from .assttyys import convert_colors
            color_definitions = convert_colors(common)
        else:
            color_definitions = (load_yaml(converted / "colors.yaml") or {}).get("resources") or {}
        source_color_names = set(color_definitions)
        funcs = {}
        for script in sorted(folder.glob("*.ts")):
            text = script.read_text(encoding="utf-8-sig")
            match = re.search(r"\bid\s*=\s*(\d+)\s*;", text)
            if match:
                funcs[int(match[1])] = script
                input_fingerprint = hashlib.sha256(
                    (assttyys_func_fingerprint(root, script, source_color_names, color_definitions) + ":"
                     + assttyys_builder_fingerprint()).encode()).hexdigest()
                add(f"assttyys:func:{int(match[1]):03d}", script.stem, "component", [script],
                    ["colors.yaml"], func_ids=[int(match[1])],
                    builder_fingerprint=assttyys_builder_fingerprint(),
                    input_fingerprint=input_fingerprint)
                from .recipes import ASS_SCOPES
                for variant, description in ASS_SCOPES.get(int(match[1]), {}).items():
                    add(f"assttyys:func:{int(match[1]):03d}#{variant}", description, "task", [script],
                        ["colors.yaml"], func_ids=[int(match[1])], variant=variant, scope_description=description,
                        input_fingerprint=input_fingerprint)
        scheme_doc = load_yaml(converted / "schemes.yaml") or {}
        schemes = scheme_doc.get("schemes") or {}
        definitions = {item["schemeName"]: item for item in scheme_doc.get("definitions", [])}
        scheme_file = root / "src" / "common" / "schemeList.ts"
        registry_checked = False
        audited_schemes = {}
        for title, ids in sorted(schemes.items()):
            seeds = [funcs[fid] for fid in ids if fid in funcs]
            # Keep the full scheme declaration as source evidence, never evaluate it.
            if scheme_file.is_file():
                seeds.append(scheme_file)
            extra = {"scheme_definition": definitions[title]} if title in definitions else {}
            absent = [fid for fid in ids if fid not in funcs]
            if absent and not registry_checked:
                if _pinned_assttyys_registry(root, folder) and scheme_file.is_file():
                    from .assttyys import scheme_definitions
                    audited_schemes = {item["schemeName"]: item for item in scheme_definitions(scheme_file.parent)}
                registry_checked = True
            if absent and audited_schemes.get(title, {}).get("list") == ids:
                effective = [fid for fid in ids if fid in funcs]
                if effective:
                    seeds.extend(root / path for path in ASSTTYYS_REGISTRY_PINS)
                    extra["scheme_definition"] = audited_schemes[title]
                    extra["source_dispatch"] = {"skipped_unregistered": absent, "effective_func_ids": effective,
                                                "registry_sha256": ASSTTYYS_COMPONENT_REGISTRY}
                    absent = []
            add("assttyys:scheme:" + title, title, "task", seeds, ["colors.yaml"], func_ids=ids,
                missing_funcs=absent, **extra)
    else:
        raise ValueError("source 必须是 assttyys 或 oas")
    # Content-addressed objects remain stable across upstream refreshes.
    for text in set(snapshots.values()):
        digest = hashlib.sha256(text.encode()).hexdigest()
        path = dest / "objects" / (digest + ".txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            try:
                matches = hashlib.sha256(path.read_text(encoding="utf-8-sig").encode()).hexdigest() == digest
            except (OSError, UnicodeError):
                matches = False
            if not matches:
                path.write_bytes(text.encode("utf-8"))
        else:
            path.write_bytes(text.encode("utf-8"))
    # Keep the legacy source-tree view for callers and tooling that expect
    # readable paths, while the catalog points at immutable content objects.
    for rel, text in snapshots.items():
        legacy = dest / "src" / (rel + ".txt")
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_bytes(text.encode("utf-8"))
    dest.mkdir(parents=True, exist_ok=True)
    doc = {"format": CATALOG_VERSION, "source": source, "commit": commit, "entries": entries}
    (dest / "index.yaml").write_text(dump_yaml(doc), encoding="utf-8")
    return {"tasks": sum(e["kind"] == "task" for e in entries),
            "components": sum(e["kind"] == "component" for e in entries),
            "source_files": len(snapshots), "errors": sum(bool(e["errors"]) for e in entries)}
