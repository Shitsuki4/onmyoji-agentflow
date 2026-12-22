"""Content-addressed recognition resources for published workflow versions."""
from __future__ import annotations

import copy
import hashlib
from pathlib import Path

from .errors import WorkflowError
from .workflow.schema import resource_search_path
from .yamlio import dump_yaml, load_yaml


def freeze_resources(raw: dict, root: Path, *, source_root: Path | None = None, cache: dict | None = None,
                     resource_names: set[str] | None = None) -> dict[str, bytes]:
    """Bind resource references to immutable copies and return proposal files.

    ``root`` is an isolated, workspace-shaped staging directory. Images and
    masks are copied with their YAML definitions. The resource file's stem is
    retained because workflows can use it as a namespace. Calling this again
    on an already frozen workflow leaves the references unchanged.
    """
    root = Path(root)
    source_root = Path(source_root) if source_root is not None else root
    cache = cache if cache is not None else {}
    files: dict[str, bytes] = {}
    selected_names = resource_names
    if selected_names is None:
        selected_names = set()
        used_references = set()
        if raw.get("states"):
            def collect(condition):
                if not isinstance(condition, dict):
                    return
                for key in ("res", "find", "image", "ocr"):
                    if isinstance(condition.get(key), str):
                        used_references.add(condition[key])
                for key in ("find_near", "find_column"):
                    match = condition.get(key)
                    if isinstance(match, dict):
                        used_references.update(match[field] for field in ("target", "reference")
                                               if isinstance(match.get(field), str))
                for key in ("all", "any"):
                    for child in condition.get(key) or []:
                        collect(child)
                if "not" in condition:
                    collect(condition["not"])
            for state in raw.get("states") or []:
                collect(state.get("when"))
                for action in state.get("do") or []:
                    if isinstance(action, dict):
                        for key in ("click", "swipe"):
                            if isinstance(action.get(key), str):
                                used_references.add(action[key])
            for reference in used_references:
                namespace = reference.split("::", 1)[0] if "::" in reference else None
                for ref in raw.get("resources") or []:
                    if namespace is None or namespace == Path(ref).stem:
                        selected_names.add(reference)
        else:
            selected_names = None
    selected_names = (tuple(sorted(selected_names)) if selected_names is not None else None)
    refs = []
    for ref in raw.get("resources") or []:
        ref_path = Path(ref)
        if ref_path.is_absolute() or ".." in ref_path.parts:
            raise WorkflowError(f"资源路径必须位于资源目录内 {ref}")
        if ref_path.parts[:1] == ("releases",):
            target = source_root / "resources" / ref_path
            if not target.is_file():
                raise WorkflowError(f"缺少已发布的识别资源 {ref}")
            refs.append(ref)
            continue
        search = resource_search_path(None, [source_root / "resources"])
        search.insert(1, source_root / "resources" / "upstream")
        path = next((base / ref for base in search if (base / ref).is_file()), None)
        if path is None:
            raise WorkflowError(f"找不到资源文件 {ref}")
        cache_key = (str(path.resolve()), selected_names)
        if cache_key in cache:
            frozen_ref, cached_files = cache[cache_key]
            for relative, content in cached_files.items():
                target = root / relative
                if target.exists() and target.read_bytes() != content:
                    raise WorkflowError(f"已发布资源内容不一致 {relative}")
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists():
                    target.write_bytes(content)
                files[relative] = content
            refs.append(frozen_ref)
            continue
        doc = copy.deepcopy(load_yaml(path) or {})
        namespace = path.stem
        namespace_prefix = namespace + "::"
        local_names = None
        if selected_names is not None:
            local_names = set()
            for name in selected_names:
                if "::" in name:
                    if name.startswith(namespace_prefix):
                        local_names.add(name[len(namespace_prefix):])
                else:
                    local_names.add(name)
        if isinstance(doc.get("resources"), dict):
            if local_names is not None:
                doc["resources"] = {name: spec for name, spec in doc["resources"].items()
                                     if name in local_names}
        assets: dict[str, bytes] = {}
        for spec in (doc.get("resources") or {}).values():
            for field in ("file", "mask_file"):
                asset_ref = spec.get(field)
                if not asset_ref:
                    continue
                asset = (path.parent / asset_ref).resolve()
                if not asset.is_relative_to(path.parent.resolve()) or not asset.is_file():
                    raise WorkflowError(f"缺少资源图片或路径越界 {asset_ref}")
                content = asset.read_bytes()
                asset_name = f"assets/{hashlib.sha256(content).hexdigest()}{asset.suffix.lower()}"
                assets[asset_name] = content
                spec[field] = asset_name
        yaml_bytes = dump_yaml(doc).encode("utf-8")
        digest = hashlib.sha256(yaml_bytes)
        for name, content in sorted(assets.items()):
            digest.update(name.encode("utf-8"))
            digest.update(content)
        prefix = f"resources/releases/{digest.hexdigest()}"
        contents = {ref_path.name: yaml_bytes, **assets}
        for name, content in contents.items():
            relative = f"{prefix}/{name}"
            target = root / relative
            if target.exists() and target.read_bytes() != content:
                raise WorkflowError(f"已发布资源内容不一致 {relative}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            files[relative] = content
        refs.append(f"releases/{digest.hexdigest()}/{ref_path.name}")
        cache[cache_key] = (refs[-1], {relative: content for relative, content in
                                       ((f"{prefix}/{name}", content) for name, content in contents.items())})
    if raw.get("resources") is not None:
        raw["resources"] = refs
    return files
