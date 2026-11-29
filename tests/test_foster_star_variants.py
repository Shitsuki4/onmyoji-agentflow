"""CI contract tests: repository source PNGs + synthetic pixels, never captures."""
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import sys
from types import ModuleType

import cv2
import numpy as np
import pytest


OVERLAY = Path(__file__).resolve().parents[1]
GEOMETRY = {3: (835, 321, 100, 25), 4: (836, 322, 100, 25),
            5: (834, 320, 100, 26), 6: (833, 320, 100, 27)}


@pytest.fixture(scope="module")
def native():
    # Load the overlay file itself, without importing the repo's runtime/package.
    path = OVERLAY / "src/onmyoji_agentflow/foster.py"
    module = ModuleType("_foster_star_variants_under_test")
    module.__file__ = str(path)
    sys.modules[module.__name__] = module
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), module.__dict__)
    yield module
    sys.modules.pop(module.__name__, None)


@pytest.fixture(scope="module")
def source_assets():
    relative = Path("src/onmyoji_agentflow/data/resources/oas-foster")
    roots = [OVERLAY / relative, Path.cwd() / relative]
    if os.environ.get("OAF_STAR_TEST_ASSETS"):
        roots.insert(0, Path(os.environ["OAF_STAR_TEST_ASSETS"]))
    for root in roots:
        if all((root / f"utilize_u_big_{n}.png").is_file() for n in GEOMETRY):
            return {n: (root / f"utilize_u_big_{n}.png").read_bytes() for n in GEOMETRY}
    pytest.fail("Run from the repository root or set OAF_STAR_TEST_ASSETS to its oas-foster directory")


def record(level, name, blob):
    return {"file": name, "level": level, "rect_xywh": list(GEOMETRY[level]),
            "bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest()}


def png(image):
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    return encoded.tobytes()


def pattern(level=4):
    _, _, width, height = GEOMETRY[level]
    return np.random.default_rng(530 + level).integers(0, 256, (height, width, 3), dtype=np.uint8)


def render(image, level=4, offset=(0, 0)):
    frame = np.full((720, 1280, 3), 128, np.uint8)
    x, y, _, _ = GEOMETRY[level]
    x, y = x + offset[0], y + offset[1]
    height, width = image.shape[:2]
    frame[y:y + height, x:x + width] = image
    return frame


def write_manifest(root, manifest):
    (root / "star_variants.json").write_text(json.dumps(manifest), encoding="utf-8")


@pytest.fixture
def bank(tmp_path, source_assets):
    root = tmp_path / "bank"
    root.mkdir()
    entries = []
    for level, blob in source_assets.items():
        name = f"utilize_u_big_{level}.png"
        (root / name).write_bytes(blob)
        entries.append(record(level, name, blob))
    blob = png(pattern())
    (root / "synthetic-4.png").write_bytes(blob)
    entries.append(record(4, "synthetic-4.png", blob))
    manifest = {"version": 1, "templates": entries}
    write_manifest(root, manifest)
    return root, manifest


def legacy_reader(frame, template_dir):
    """The original four-file reader, retained as a differential oracle."""
    if frame.shape[:2] != (720, 1280):
        return None
    matches = []
    for level, (x, y, _, _) in GEOMETRY.items():
        path = Path(template_dir) / f"utilize_u_big_{level}.png"
        if not path.is_file():
            return None
        template = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
        if template is None:
            return None
        h, w = template.shape[:2]
        crop = frame[y - 2:y + h + 2, x - 2:x + w + 2]
        score = float(cv2.minMaxLoc(cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED))[1])
        matches.append((score, level))
    matches.sort(reverse=True)
    return matches[0][1] if matches[0][0] >= 0.85 and matches[0][0] - matches[1][0] >= 0.04 else None


def fake_scores(monkeypatch, values):
    values = iter(values)

    def match(crop, template, method):
        assert method == cv2.TM_CCOEFF_NORMED
        assert crop.shape == (template.shape[0] + 4, template.shape[1] + 4, 3)
        return np.full((5, 5), next(values), dtype=np.float64)

    monkeypatch.setattr(cv2, "matchTemplate", match)


@pytest.mark.parametrize("level", [3, 4, 5, 6])
@pytest.mark.parametrize("offset", [(0, 0), (-2, -2), (2, 2), (-2, 2), (2, -2)])
def test_no_manifest_keeps_legacy_paths_and_results(native, bank, source_assets, monkeypatch, level, offset):
    root, _ = bank
    (root / "star_variants.json").unlink()
    # Even a valid extra PNG must not activate calibration on its own.
    monkeypatch.setattr(native, "_load_star_variants", lambda _: pytest.fail("loader used without manifest"))
    image = cv2.imdecode(np.frombuffer(source_assets[level], np.uint8), cv2.IMREAD_COLOR)
    frame = render(image, level, offset)
    assert native._read_star_template(frame, root) == legacy_reader(frame, root)


@pytest.mark.parametrize("broken", ["missing", "undecodable", "wrong_frame_size", "blank"])
def test_legacy_negative_results_unchanged(native, bank, broken):
    root, _ = bank
    (root / "star_variants.json").unlink()
    frame = np.full((720, 1280, 3), 128, np.uint8)
    if broken == "missing":
        (root / "utilize_u_big_3.png").unlink()
    elif broken == "undecodable":
        (root / "utilize_u_big_3.png").write_bytes(b"not a PNG")
    elif broken == "wrong_frame_size":
        frame = frame[:719]
    assert native._read_star_template(frame, root) == legacy_reader(frame, root)


def test_bank_is_loaded_and_scores_real_synthetic_pixels(native, bank):
    root, _ = bank
    loaded = native._load_star_variants(root)
    assert [level for level, _ in loaded] == [3, 4, 5, 6, 4]
    assert native._read_star_template(render(pattern()), root) == 4


def test_valid_manifest_can_contain_only_the_four_originals(native, bank, source_assets):
    root, manifest = bank
    manifest["templates"] = manifest["templates"][:4]
    write_manifest(root, manifest)
    assert [level for level, _ in native._load_star_variants(root)] == [3, 4, 5, 6]
    image = cv2.imdecode(np.frombuffer(source_assets[4], np.uint8), cv2.IMREAD_COLOR)
    frame = render(image)
    assert native._read_star_template(frame, root) == legacy_reader(frame, root)


@pytest.mark.parametrize("level", [3, 4, 5, 6])
@pytest.mark.parametrize("offset", [(-2, -2), (2, 2), (-2, 2), (2, -2)])
def test_variants_use_their_own_level_geometry_without_card_filter(native, bank, level, offset):
    root, manifest = bank
    blob = png(pattern(level))
    name = f"synthetic-level-{level}.png"
    (root / name).write_bytes(blob)
    manifest["templates"] = manifest["templates"][:4] + [record(level, name, blob)]
    write_manifest(root, manifest)
    assert native._read_star_template(render(pattern(level), level, offset), root) == level


def test_identical_same_level_variants_are_not_runner_up(native, bank):
    root, manifest = bank
    blob = (root / "synthetic-4.png").read_bytes()
    (root / "synthetic-4-copy.png").write_bytes(blob)
    manifest["templates"].append(record(4, "synthetic-4-copy.png", blob))
    write_manifest(root, manifest)
    # Two exact 1.0 matches at level 4; a template-wise margin would reject.
    assert native._read_star_template(render(pattern()), root) == 4


@pytest.mark.parametrize("same_level_scores", [(0.98, 0.92), (0.92, 0.98)])
def test_level_aggregation_is_max_not_last(native, bank, monkeypatch, same_level_scores):
    root, manifest = bank
    blob = (root / "synthetic-4.png").read_bytes()
    (root / "synthetic-4-copy.png").write_bytes(blob)
    manifest["templates"].append(record(4, "synthetic-4-copy.png", blob))
    write_manifest(root, manifest)
    fake_scores(monkeypatch, [0.3, 0.4, 0.91, 0.2, *same_level_scores])
    assert native._read_star_template(render(pattern()), root) == 4


@pytest.mark.parametrize("top,runner,expected", [
    (0.85, 0.4, 3), (0.849999, 0.4, None),
    (1.0, 0.96, 3), (1.0, 0.960001, None),
    (0.95, 0.93, None), (0.9, 0.9, None),
])
def test_frozen_score_and_distinct_level_margin(native, bank, monkeypatch, top, runner, expected):
    root, _ = bank
    fake_scores(monkeypatch, [top, runner, 0.2, 0.1, 0.3])
    assert native._read_star_template(render(pattern()), root) == expected


@pytest.mark.parametrize("invalid", [np.nan, np.inf, -np.inf])
def test_every_score_map_entry_must_be_finite(native, bank, monkeypatch, invalid):
    scores = np.full((5, 5), 0.99, np.float32)
    scores[0, 0] = invalid  # Reject even when minMaxLoc could find a finite maximum.
    monkeypatch.setattr(cv2, "matchTemplate", lambda *args: scores)
    assert native._read_star_template(render(pattern()), bank[0]) is None


def test_score_map_geometry_must_match_frozen_search(native, bank, monkeypatch):
    monkeypatch.setattr(cv2, "matchTemplate", lambda *args: np.ones((4, 5), np.float32))
    assert native._read_star_template(render(pattern()), bank[0]) is None


@pytest.mark.parametrize("field,value", [
    ("sha256", "0" * 64), ("sha256", "not-a-digest"), ("bytes", 1), ("bytes", True),
    ("rect_xywh", [837, 322, 100, 25]), ("rect_xywh", [836, 322, 99, 25]),
    ("rect_xywh", [836.0, 322, 100, 25]), ("level", 2), ("level", True), ("level", "4"),
])
def test_invalid_record_rejected_without_legacy_fallback(native, bank, field, value):
    root, manifest = bank
    manifest["templates"][-1][field] = value
    write_manifest(root, manifest)
    with pytest.raises(ValueError):
        native._load_star_variants(root)
    assert native._read_star_template(render(pattern()), root) is None


@pytest.mark.parametrize("name", [
    "../escape.png", "sub/variant.png", "./variant.png", "/tmp/variant.png",
    "C:/variant.png", r"C:\variant.png", r"\\HOST\share\variant.png", r"..\escape.png",
    "variant.png:stream", "file:///variant.png", "variant.PNG", None,
])
def test_only_local_basenames_are_accepted(native, bank, name):
    root, manifest = bank
    manifest["templates"][-1]["file"] = name
    write_manifest(root, manifest)
    assert native._read_star_template(render(pattern()), root) is None


@pytest.mark.parametrize("version", [0, 2, True, 1.0, "1", None])
def test_manifest_version_is_exact_integer_one(native, bank, version):
    root, manifest = bank
    manifest["version"] = version
    write_manifest(root, manifest)
    assert native._read_star_template(render(pattern()), root) is None


@pytest.mark.parametrize("payload", [
    "{", "[]", '{"version":1,"version":1,"templates":[]}',
    '{"version":1,"templates":[],"policy":{"score_gte":0}}',
])
def test_malformed_or_ambiguous_manifest_rejected(native, bank, payload):
    root, _ = bank
    (root / "star_variants.json").write_text(payload, encoding="utf-8")
    assert native._read_star_template(render(pattern()), root) is None


@pytest.mark.parametrize("failure", ["missing_file", "missing_source", "renamed_source", "duplicate_file", "changed_source"])
def test_four_original_byte_identities_are_required(native, bank, failure):
    root, manifest = bank
    source = manifest["templates"][0]
    if failure == "missing_file":
        (root / source["file"]).unlink()
    elif failure == "missing_source":
        manifest["templates"].pop(0)
    elif failure == "renamed_source":
        blob = (root / source["file"]).read_bytes()
        (root / "renamed-source.png").write_bytes(blob)
        source["file"] = "renamed-source.png"
    elif failure == "duplicate_file":
        manifest["templates"].append(dict(source))
    elif failure == "changed_source":
        blob = png(pattern(3))
        (root / source["file"]).write_bytes(blob)
        manifest["templates"][0] = record(3, source["file"], blob)
    write_manifest(root, manifest)
    assert native._read_star_template(render(pattern()), root) is None


@pytest.mark.parametrize("pixels", ["wrong_width", "wrong_height", "grayscale", "constant", "16bit", "undecodable"])
def test_verified_encoded_bytes_do_not_bypass_pixel_validation(native, bank, pixels):
    root, manifest = bank
    image = pattern()
    if pixels == "wrong_width":
        image = image[:, :99]
    elif pixels == "wrong_height":
        image = image[:24]
    elif pixels == "grayscale":
        image = image[:, :, 0]
    elif pixels == "constant":
        image = np.full_like(image, 128)
    elif pixels == "16bit":
        image = image.astype(np.uint16) * 257
    blob = b"\x89PNG\r\n\x1a\nnot-a-decoded-image" if pixels == "undecodable" else png(image)
    (root / "synthetic-4.png").write_bytes(blob)
    manifest["templates"][-1] = record(4, "synthetic-4.png", blob)
    write_manifest(root, manifest)
    assert native._read_star_template(render(pattern()), root) is None


@pytest.mark.parametrize("target", ["template", "manifest", "dangling_manifest"])
def test_symlinks_do_not_escape_bank(native, bank, tmp_path, target):
    root, _ = bank
    name = "synthetic-4.png" if target == "template" else "star_variants.json"
    local = root / name
    outside = tmp_path / ("external.png" if target == "template" else "external.json")
    if target != "dangling_manifest":
        outside.write_bytes(local.read_bytes())
    local.unlink()
    try:
        local.symlink_to(outside)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable on this runner: {exc}")
    assert native._read_star_template(render(pattern()), root) is None


def test_ocr_image_conflict_remains_unknown(native, bank):
    frame = render(pattern())
    assert native._read_star_template(frame, bank[0]) == 4
    assert native.read_card([["5星太鼓", 880, 371]], frame, bank[0]) == (None, "unknown")
    candidate, status = native.read_card([["4星太鼓", 880, 371]], frame, bank[0])
    assert status == "known"
    assert asdict(candidate) == {"friend": "", "stars": 4, "card_type": "太鼓",
                                 "remaining_s": None, "region": None, "evidence": None}


def test_invalid_bank_does_not_change_ocr_only_contract(native, bank):
    root, manifest = bank
    manifest["templates"][-1]["sha256"] = "0" * 64
    write_manifest(root, manifest)
    frame = render(pattern())
    assert native.read_card([["太鼓", 880, 371]], frame, root) == (None, "unknown")
    candidate, status = native.read_card([["5星太鼓", 880, 371]], frame, root)
    assert status == "known" and candidate.stars == 5  # Unchanged read_card fallback.


def test_no_template_dir_does_not_enable_image_reading(native, bank):
    assert native.read_card([["太鼓", 880, 371]], render(pattern())) == (None, "unknown")


@pytest.mark.parametrize("text,expected", [
    ("已占用 太鼓 4星", "occupied"), ("未放置", "empty"),
    ("太鼓 4星 5星", "unknown"), ("太鼓 斗鱼 4星", "unknown"),
    ("太鼓 4星 00:00:00", "expired"),
])
def test_existing_card_status_short_circuits_preserved(native, bank, text, expected):
    assert native.read_card([[text, 880, 371]], render(pattern()), bank[0]) == (None, expected)
