"""Convert assttyys_autojs (MIT, Copyright (c) 2019 Chaos) recognition data.

Reads ``src/common/multiDetectColors.ts``, ``multiFindColors.ts``,
``funcList/*.ts`` (the ``operator`` arrays only) and ``schemeList.ts``.
Upstream code is parsed as data, never executed.

Output (under ``out``):
* ``colors.yaml``      - every multiDetectColors / multiFindColors entry
* ``funcs/<id>.yaml``  - each func's operators turned into candidate states;
  ``needs_translation: true`` when the func has custom ``operatorFunc`` logic
* ``schemes.yaml``     - scheme name -> func id list
* ``report.json``      - counts and the funcs that need LLM translation
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ..yamlio import dump_yaml
from .jsliteral import extract_literal_after, find_consts, parse

SOURCE = {"source": "assttyys_autojs", "source_url": "https://github.com/zzliux/assttyys_autojs",
          "license": "MIT", "copyright": "Copyright (c) 2019 Chaos"}


def _hex(v) -> str:
    return f"#{int(v) & 0xFFFFFF:06x}"


def points_from_desc(desc) -> list:
    """[1280, 720, [[anchor, x, y, color], ...]] -> [[x, y, '#rrggbb'], ...]."""
    pts = desc[2] if len(desc) >= 3 else desc
    return [[int(p[1]), int(p[2]), _hex(p[3])] for p in pts]


def rect_from_oper(o) -> dict:
    """[anchor, 1280, 720, x1, y1, x2, y2, delay(, press)] -> {rect, delay, press?}."""
    if not isinstance(o, list) or len(o) not in (8, 9):
        raise ValueError("operation must contain 8 or 9 numeric fields")
    if any(type(value) not in (int, float) for value in o):
        raise ValueError("operation contains a non-numeric field")
    d = {"rect": [int(o[3]), int(o[4]), int(o[5]), int(o[6])], "delay": int(o[7]) if len(o) > 7 else 500}
    if len(o) > 8 and o[8]:
        d["press_ms"] = int(o[8])
    return d


def _parse_literal_with_array_spreads(literal: str, source: str):
    """Expand data-only ``...constArray`` expressions without evaluating source code.

    The upstream config for func 401 builds a list from a local constant.  The
    literal parser intentionally rejects JavaScript expressions, so resolve
    only statically-declared array literals and leave every other expression
    unsupported.
    """
    from .jsliteral import parse

    const_pattern = re.compile(r"\bconst\s+([A-Za-z_$][\w$]*)\b[^=]*=")
    consts = {match.group(1): match for match in const_pattern.finditer(source)}
    active: set[str] = set()

    def expand(text: str):
        replacements = []
        i = 0
        quote = None
        while i < len(text):
            if quote:
                if text[i] == chr(92):
                    i += 2
                    continue
                if text[i] == quote:
                    quote = None
                i += 1
                continue
            if text.startswith("//", i):
                end = text.find("\n", i + 2)
                i = len(text) if end < 0 else end + 1
                continue
            if text.startswith("/*", i):
                end = text.find("*/", i + 2)
                if end < 0:
                    raise ValueError("unterminated comment")
                i = end + 2
                continue
            if text[i] in "'\"`":
                quote = text[i]
                i += 1
                continue
            if text.startswith("...", i):
                ref = re.match(r"\.\.\.\s*([A-Za-z_$][\w$]*)", text[i:])
                if not ref:
                    raise ValueError("unsupported spread expression")
                name = ref.group(1)
                if name in active or name not in consts:
                    raise ValueError(f"spread must reference a local array literal: {name}")
                declaration = consts[name]
                value_literal, _ = extract_literal_after(source, r"=", declaration.start())
                if value_literal is None:
                    raise ValueError(f"spread constant is not a literal array: {name}")
                active.add(name)
                try:
                    value = expand(value_literal)
                finally:
                    active.remove(name)
                if not isinstance(value, list):
                    raise ValueError(f"spread constant is not an array: {name}")
                spread_text = ", ".join(json.dumps(item, ensure_ascii=False) for item in value)
                replacements.append((i, i + ref.end(), spread_text))
                i += ref.end()
                continue
            i += 1
        for start, end, value in reversed(replacements):
            text = text[:start] + value + text[end:]
        return parse(text, find_consts(source))

    return expand(literal)


def convert_colors(common: Path, *, source_suffix="") -> dict:
    out = {}
    s = (common / ("multiDetectColors.ts" + source_suffix)).read_text(encoding="utf-8")
    lit, _ = extract_literal_after(s, r"multiDetectColors\s*:\s*\w+\s*=")
    for name, v in parse(lit, find_consts(s)).items():
        out[name] = {"type": "colors", "points": points_from_desc(v["desc"])}
    s = (common / ("multiFindColors.ts" + source_suffix)).read_text(encoding="utf-8")
    lit, _ = extract_literal_after(s, r"multiFindColors\s*:\s*\w+\s*=")
    for name, v in parse(lit, find_consts(s)).items():
        region = v.get("region")
        entry = {"type": "find_colors", "groups": [points_from_desc(g) for g in v["desc"]]}
        entry["region"] = [int(x) for x in region[3:7]] if region else [0, 0, 1280, 720]
        if "similar" in v:
            entry["similarity"] = v["similar"]
        out[name] = entry
    return out


def convert_func(path: Path, colors: dict) -> dict | None:
    s = path.read_text(encoding="utf-8")
    m_id = re.search(r"\bid\s*=\s*(\d+)\s*;", s)
    if not m_id:
        return None
    fid = int(m_id.group(1))
    name = (re.search(r"\bname\s*=\s*'([^']*)'", s) or [None, path.stem])[1]
    desc = (re.search(r"\bdesc\s*=\s*'([^']*)'", s) or [None, ""])[1]
    lit, _ = extract_literal_after(s, r"operator\s*:\s*[\w\[\]]+\s*=")
    operators = []
    raw = []
    error = None
    unsupported = []
    if lit:
        try:
            raw = parse(lit, find_consts(s))
        except ValueError as e:
            raw, error = [], str(e)
        for k, op in enumerate(raw):
            if not isinstance(op, dict):
                unsupported.append(f"operator {k} is not an object")
                continue
            extra = set(op) - {"desc", "oper", "operStepRandom", "retest", "notForCnt"}
            if extra:
                unsupported.append(f"operator {k} has unsupported fields: {', '.join(sorted(extra))}")
            item: dict = {"index": k}
            d = op.get("desc")
            if isinstance(d, str):
                item["detect"] = d if d in colors else None
                if d not in colors:
                    item["unknown_ref"] = d
            elif isinstance(d, list) and d:
                try:
                    item["detect_points"] = points_from_desc(d)
                except (IndexError, TypeError, ValueError) as e:
                    unsupported.append(f"operator {k} has malformed inline recognition: {e}")
            elif d not in (None, "", []):
                unsupported.append(f"operator {k} has unsupported recognition declaration")
            if op.get("oper") is not None:
                if not isinstance(op["oper"], list):
                    unsupported.append(f"operator {k} oper is not a list")
                else:
                    try:
                        item["oper"] = [rect_from_oper(o) for o in op["oper"]]
                    except (IndexError, TypeError, ValueError) as e:
                        unsupported.append(f"operator {k} has malformed oper: {e}")
            if op.get("operStepRandom") is not None:
                if not isinstance(op["operStepRandom"], list):
                    unsupported.append(f"operator {k} operStepRandom is not a list")
                else:
                    try:
                        item["oper_step_random"] = [[rect_from_oper(o) for o in step]
                                                       for step in op["operStepRandom"]]
                    except (IndexError, TypeError, ValueError) as e:
                        unsupported.append(f"operator {k} has malformed operStepRandom: {e}")
            if op.get("retest"):
                item["retest_ms"] = int(op["retest"])
            if "notForCnt" in op:
                item["not_for_count"] = op["notForCnt"]
            operators.append(item)
    config_literal, _ = extract_literal_after(s, r"\bconfig\s*=")
    config, config_error = [], None
    if config_literal:
        try:
            config = _parse_literal_with_array_spreads(config_literal, s)
        except ValueError as e:
            config_error = str(e)
    has_func = "operatorFunc" in s
    return {"id": fid, "name": name, "desc": desc, "needs_translation": has_func, "parse_error": error,
            "unsupported": unsupported, "operators": operators, "raw_operators": raw,
            "config": config, "config_error": config_error}


def convert_schemes(common: Path) -> dict:
    return {item["schemeName"]: item["list"] for item in scheme_definitions(common)}


def scheme_definitions(common: Path, *, source_suffix="") -> list[dict]:
    """Parse the actual declaration, excluding commented examples and mutations below it.

    Preserve every declared config/commonConfig override.  The source snapshot
    remains authoritative for runtime defaults and custom methods.
    """
    s = (common / ("schemeList.ts" + source_suffix)).read_text(encoding="utf-8")
    literal, _ = extract_literal_after(s, r"\b(?:const|let)\s+SchemeList\s*(?::\s*IScheme\[\])?\s*=")
    if literal is None:
        if s.lstrip().startswith("["):
            literal = s
        else:
            raise ValueError("找不到完整的 SchemeList 数据声明")
    items = parse(literal, find_consts(s))
    if not isinstance(items, list):
        raise ValueError("SchemeList 必须是数组")
    names = set()
    for item in items:
        if (not isinstance(item, dict) or not isinstance(item.get("schemeName"), str)
                or not isinstance(item.get("list"), list)
                or any(type(fid) is not int for fid in item["list"])):
            raise ValueError("方案缺少 schemeName/list 或包含非整数组件编号")
        if item["schemeName"] in names:
            raise ValueError("重复的方案名称：" + item["schemeName"])
        names.add(item["schemeName"])
    return items


def convert(ass_root: str | os.PathLike, out_dir: str | os.PathLike,
            func_ids: set[int] | None = None) -> dict:
    common = Path(ass_root) / "src" / "common"
    if not common.is_dir():
        raise FileNotFoundError(f"{common} 不存在：请指向 assttyys_autojs 仓库根目录")
    out = Path(out_dir)
    (out / "funcs").mkdir(parents=True, exist_ok=True)
    colors = convert_colors(common)
    def dump(p, d):
        p.write_text(dump_yaml(d), encoding="utf-8")
    dump(out / "colors.yaml", {**SOURCE, "similarity": 93, "resources": colors})
    report = {"colors": len(colors), "funcs": 0, "needs_translation": [],
              "parse_errors": [], "unknown_refs": [], "unsupported": []}
    for f in sorted((common / "funcList").glob("*.ts")):
        source_text = f.read_text(encoding="utf-8-sig")
        identity = re.search(r"\bid\s*=\s*(\d+)\s*;", source_text)
        if func_ids is not None and (not identity or int(identity.group(1)) not in func_ids):
            continue
        func = convert_func(f, colors)
        if not func:
            continue
        dump(out / "funcs" / f"{func['id']:03d}.yaml", {**SOURCE, **func})
        report["funcs"] += 1
        if func["needs_translation"]:
            report["needs_translation"].append(f"{func['id']:03d} {func['name']}")
        if func["parse_error"]:
            report["parse_errors"].append(f"{func['id']:03d}: {func['parse_error']}")
        if func["config_error"]:
            report["parse_errors"].append(f"{func['id']:03d} config: {func['config_error']}")
        report["unknown_refs"].extend(
            f"{func['id']:03d} operator {item['index']}: {item['unknown_ref']}"
            for item in func["operators"] if item.get("unknown_ref"))
        report["unsupported"].extend(
            f"{func['id']:03d}: {message}" for message in func["unsupported"])
    definitions = scheme_definitions(common)
    schemes = {item["schemeName"]: item["list"] for item in definitions}
    dump(out / "schemes.yaml", {**SOURCE, "schemes": schemes, "definitions": definitions})
    report["schemes"] = len(schemes)
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
