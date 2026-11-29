"""V2 offline contracts: source-art reconstructions are NOT captured labels.

Three separately labeled, hash-locked real PNGs may be supplied externally.
Nothing captures frames, loads a device/workflow, or treats asset names as
new real-world observations. Geometry failures must fail, not tune thresholds.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import math
import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from onmyoji_agentflow.foster import STAR_ORIGINS as NATIVE_ORIGINS, _read_star_template
from onmyoji_agentflow.vision.foster_stars import (
    DEFAULT_THRESHOLDS, LABEL_CARD_ROI, MAX_SLOT_ALIGNMENT_REGRET, MIN_MASK_PIXELS,
    SLOT_RECTS, STAR_ORIGINS, TEMPLATE_SHA256, TEMPLATE_SHAPES,
    _glyph_masks, _masked_alignment, _slot_passes, _source_patch,
    classify_foster_star_slots,
)

BUNDLED = Path(__file__).resolve().parents[1] / "src/onmyoji_agentflow/data/resources/oas-foster"


@pytest.fixture(scope="module")
def assets():
    blobs = {level: (BUNDLED / f"utilize_u_big_{level}.png").read_bytes() for level in range(3, 7)}
    decoded = {level: cv2.imdecode(np.frombuffer(blob, np.uint8), cv2.IMREAD_UNCHANGED)
               for level, blob in blobs.items()}
    return blobs, decoded


def _render(assets, level, offset=(0, 0)):
    """Explicit synthetic reference reconstruction, never a captured card."""
    image = assets[1][level]
    frame = np.full((720, 1280, 3), 128, np.uint8)
    x, y = STAR_ORIGINS[level]
    x, y = x + offset[0], y + offset[1]
    h, w = image.shape[:2]
    frame[y:y + h, x:x + w] = image
    return frame


def _put(frame, slot, patch):
    x0, y0, x1, y1 = SLOT_RECTS[slot - 1]
    frame[y0:y1, x0:x1] = patch


def _jittered(assets):
    frame = _render(assets, 4)
    patch = _source_patch(assets[1], 4, 4).astype(np.int16)
    checker = (np.indices((20, 14)).sum(axis=0) % 2 * 2 - 1)[:, :, None] * 3
    _put(frame, 4, np.clip(patch + checker, 0, 255).astype(np.uint8))
    return frame


def test_pinned_assets_origins_and_query_independent_mask_support(assets):
    assert STAR_ORIGINS == NATIVE_ORIGINS
    first = _glyph_masks(assets[1])
    second = _glyph_masks({k: v.copy() for k, v in assets[1].items()})
    for level, blob in assets[0].items():
        assert hashlib.sha256(blob).hexdigest() == TEMPLATE_SHA256[level]
        assert assets[1][level].shape == TEMPLATE_SHAPES[level]
    for a, b in zip(first, second):
        assert a.shape == (20, 14) and a.dtype == np.bool_
        assert np.array_equal(a, b) and a.sum() >= MIN_MASK_PIXELS
        assert not (a[0].any() or a[-1].any() or a[:, 0].any() or a[:, -1].any())
    for slot in (4, 5, 6):
        on = cv2.cvtColor(_source_patch(assets[1], slot, slot), cv2.COLOR_BGR2HSV)
        off = cv2.cvtColor(_source_patch(assets[1], slot - 1, slot), cv2.COLOR_BGR2HSV)
        mask = first[slot - 1]
        assert (on[:, :, 1][mask] >= 140).all()
        assert (off[:, :, 1][mask] <= 100).all()


def test_opt_in_remains_exact_and_default_off(assets):
    for flag in (False, None, 1, "yes", np.bool_(True)):
        result = classify_foster_star_slots(None, {}, enabled=flag)
        assert result.stars is None and result.reason == "disabled"
    assert classify_foster_star_slots(_render(assets, 4), assets[0], native_stars=4).stars is None


@pytest.mark.parametrize("level", [3, 4, 5, 6])
def test_reference_reconstruction_runs_both_states_and_masked_geometry(assets, level):
    frame = _render(assets, level)
    result = classify_foster_star_slots(frame, assets[0], enabled=True)
    d = result.diagnostics
    assert result.stars == level, (result.reason, d)
    assert [s["state"] for s in d["slots"]] == ["on"] * level + ["off"] * (6 - level)
    assert all(s["raw"]["accepted"] and s["masked"]["accepted"] for s in d["slots"])
    assert all(s["raw"]["state"] == s["masked"]["state"] for s in d["slots"])
    assert d["alignment"]["accepted"] and d["alignment"]["best_offset"] == [0, 0]
    assert d["alignment"]["margin"] >= DEFAULT_THRESHOLDS.min_alignment_margin
    assert len(d["alignment"]["slots"]) == 6
    assert d["native"]["level"] == _read_star_template(frame, BUNDLED)
    assert d["whole_gate"] == "diagnostic_only_except_native_conflict_veto"
    assert d["production_calibrated"] is False


@pytest.mark.parametrize("offset", [(1, 0), (-1, 0), (2, 0), (-2, 0),
                                     (0, 1), (0, -1), (0, 2), (0, -2)])
def test_real_pixel_alignment_grid_finds_shift_but_never_registers_it(assets, offset):
    frame = _render(assets, 4, offset)
    geometry = _masked_alignment(frame, assets[1], _glyph_masks(assets[1]), 4, DEFAULT_THRESHOLDS)
    assert geometry["best_offset"] == list(offset), geometry
    assert not geometry["accepted"] and "misaligned" in geometry["rejections"]
    assert all(np.asarray(s["score_grid"]).shape == (5, 5) for s in geometry["slots"])
    assert classify_foster_star_slots(frame, assets[0], enabled=True).stars is None


def test_individually_moved_glyph_cannot_hide_behind_average_alignment(assets):
    frame = _render(assets, 4)
    x0, y0, x1, y1 = SLOT_RECTS[3]
    patch = _source_patch(assets[1], 4, 4).copy()
    frame[y0:y1, x0:x1 + 2] = 128
    frame[y0:y1, x0 + 2:x1 + 2] = patch
    geometry = _masked_alignment(frame, assets[1], _glyph_masks(assets[1]), 4, DEFAULT_THRESHOLDS)
    moved = geometry["slots"][3]
    assert moved["best_offset"] == [2, 0], geometry
    assert moved["zero_regret"] > MAX_SLOT_ALIGNMENT_REGRET
    assert not geometry["accepted"] and "inconsistent_slot_geometry" in geometry["rejections"]
    assert classify_foster_star_slots(frame, assets[0], enabled=True).stars is None


def test_alignment_does_not_use_card_art_outside_glyph_search_support(assets):
    frame = _render(assets, 4)
    masks = _glyph_masks(assets[1])
    before = _masked_alignment(frame, assets[1], masks, 4, DEFAULT_THRESHOLDS)
    protected = np.zeros(frame.shape[:2], bool)
    for (x0, y0, x1, y1), mask in zip(SLOT_RECTS, masks):
        # Protect exactly the union of queried mask pixels at all 25 offsets.
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                protected[y0 + dy:y1 + dy, x0 + dx:x1 + dx] |= mask
    edited = frame.copy()
    edited[~protected] = (17, 230, 51)
    after = _masked_alignment(edited, assets[1], masks, 4, DEFAULT_THRESHOLDS)
    assert before == after  # Includes every slot's full offset grid.
    # Full classifier still retains conservative raw-patch/color guards.


def test_flat_spatial_data_cannot_be_a_unique_glyph_alignment(assets):
    flat = np.full((720, 1280, 3), 128, np.uint8)
    geometry = _masked_alignment(flat, assets[1], _glyph_masks(assets[1]), 4, DEFAULT_THRESHOLDS)
    assert not geometry["accepted"] and geometry["margin"] == 0
    assert "weak_slot_geometry" in geometry["rejections"]


def test_diagnostic_whole_threshold_is_not_a_hidden_acceptance_gate(assets):
    frame = _jittered(assets)
    result = classify_foster_star_slots(frame, assets[0], enabled=True)
    assert result.stars == 4, (result.reason, result.diagnostics)
    assert result.diagnostics["whole"][4]["score"] < 1.0
    strict_metadata = replace(DEFAULT_THRESHOLDS, min_whole_score=1.0)
    again = classify_foster_star_slots(frame, assets[0], enabled=True, thresholds=strict_metadata)
    assert again.stars == 4, (again.reason, again.diagnostics)
    assert DEFAULT_THRESHOLDS.min_whole_score == .93  # Not lowered; retired as a gate.


def test_nonprefix_and_unsupported_prefix_do_not_reach_success(assets):
    frame = _render(assets, 4)
    _put(frame, 6, _source_patch(assets[1], 6, 6))
    nonprefix = classify_foster_star_slots(frame, assets[0], enabled=True)
    assert nonprefix.stars is None and nonprefix.reason == "non_prefix"
    off = _render(assets, 3)
    for slot in range(1, 4):
        _put(off, slot, _source_patch(assets[1], 3, 4))
    unsupported = classify_foster_star_slots(off, assets[0], enabled=True)
    assert unsupported.stars is None and unsupported.reason == "unsupported_prefix"


def test_near_tie_occlusion_and_noise_remain_unknown(assets):
    frame = _render(assets, 4)
    off = _source_patch(assets[1], 4, 5).astype(np.float32)
    on = _source_patch(assets[1], 5, 5).astype(np.float32)
    _put(frame, 5, np.rint((on + off) / 2).astype(np.uint8))
    tied = classify_foster_star_slots(frame, assets[0], enabled=True)
    assert tied.stars is None and not tied.diagnostics["slots"][4]["accepted"]
    for slot in (1, 6):
        occluded = _render(assets, 4)
        _put(occluded, slot, np.zeros((20, 14, 3), np.uint8))
        assert classify_foster_star_slots(occluded, assets[0], enabled=True).stars is None
    noisy = _render(assets, 4)
    checker = (np.indices((20, 14)).sum(axis=0) % 2 * 255).astype(np.uint8)
    _put(noisy, 2, np.repeat(checker[:, :, None], 3, axis=2))
    assert classify_foster_star_slots(noisy, assets[0], enabled=True).stars is None


@pytest.mark.parametrize("factor", [.5, .8, .9])
def test_dark_strip_is_unknown_even_with_normalized_geometry_and_native_level(assets, factor):
    frame = _render(assets, 4)
    x, y = STAR_ORIGINS[4]
    h, w = assets[1][4].shape[:2]
    frame[y:y + h, x:x + w] = np.rint(assets[1][4].astype(np.float32) * factor).astype(np.uint8)
    result = classify_foster_star_slots(frame, assets[0], enabled=True, native_stars=4)
    assert result.diagnostics["whole"][4]["score"] > .99
    assert any(s["raw"]["value_ratio"] < .95 for s in result.diagnostics["slots"])
    assert result.stars is None


def test_invalid_frames_global_roi_and_assets_are_unknown(assets):
    for image in (None, np.zeros((1280, 720, 3), np.uint8), np.zeros((720, 1280), np.uint8),
                  np.zeros((720, 1280, 4), np.uint8), np.zeros((720, 1280, 3), np.float32)):
        assert classify_foster_star_slots(image, assets[0], enabled=True).reason == "invalid_frame"
    frame = _render(assets, 4)
    for roi in ((0, 0, 245, 340), (761, 175, 245, 340), (760, 175, 340, 245), None):
        result = classify_foster_star_slots(frame, assets[0], enabled=True, card_roi=roi)
        assert result.stars is None and result.reason == "invalid_card_roi"
    assert classify_foster_star_slots(frame, assets[0], enabled=True, card_roi=list(LABEL_CARD_ROI)).stars == 4
    for blobs in ({}, {k: v for k, v in assets[0].items() if k != 3},
                  {**assets[0], 3: b"not PNG"}, {**assets[0], 3: assets[1][3]}):
        assert classify_foster_star_slots(frame, blobs, enabled=True).stars is None


def test_native_evidence_veto_and_no_native_only_fallback(assets):
    frame = _render(assets, 4)
    for native in (1, 2, 3, 5, 6):
        result = classify_foster_star_slots(frame, assets[0], enabled=True, native_stars=native)
        assert result.stars is None and result.reason == "native_conflict"
    for invalid in (False, 0, 7, "4", np.int64(4)):
        assert classify_foster_star_slots(frame, assets[0], enabled=True, native_stars=invalid).reason == "invalid_native_level"
    _put(frame, 4, np.zeros((20, 14, 3), np.uint8))
    assert classify_foster_star_slots(frame, assets[0], enabled=True, native_stars=4).stars is None


def test_exact_slot_policy_boundaries_remain_inclusive():
    t = DEFAULT_THRESHOLDS
    assert _slot_passes(.90, .08, .95, 140., True, t)
    assert _slot_passes(.90, .08, 1.15, 100., False, t)
    assert not _slot_passes(math.nextafter(.90, -math.inf), .08, 1., 180., True, t)
    assert not _slot_passes(1., math.nextafter(.08, -math.inf), 1., 180., True, t)
    assert not _slot_passes(1., 1., math.nextafter(.95, -math.inf), 180., True, t)
    assert not _slot_passes(1., 1., math.nextafter(1.15, math.inf), 180., True, t)
    assert not _slot_passes(math.nan, 1., 1., 180., True, t)


def test_thresholds_cannot_be_loosened_or_nonfinite(assets):
    frame = _render(assets, 4)
    for field, value in (("min_slot_confidence", .89), ("min_slot_margin", .079),
                         ("min_alignment_margin", .019), ("min_geometry_score", .89),
                         ("min_value_ratio", .94), ("max_value_ratio", 1.16),
                         ("min_whole_score", .92), ("min_slot_margin", math.nan),
                         ("min_geometry_score", math.inf), ("min_slot_confidence", True)):
        result = classify_foster_star_slots(frame, assets[0], enabled=True,
                                           thresholds=replace(DEFAULT_THRESHOLDS, **{field: value}))
        assert result.stars is None and result.reason == "invalid_thresholds"


@pytest.mark.parametrize("field,reason", [("min_slot_confidence", "ambiguous_slots"),
                                          ("min_slot_margin", "ambiguous_slots"),
                                          ("min_alignment_margin", "ambiguous_alignment"),
                                          ("min_geometry_score", "weak_slot_geometry")])
def test_actual_v2_threshold_edge_and_stricter_veto(assets, field, reason):
    frame = _jittered(assets)
    base = classify_foster_star_slots(frame, assets[0], enabled=True)
    assert base.stars == 4, (base.reason, base.diagnostics)
    if field.startswith("min_slot_"):
        key = "confidence" if field == "min_slot_confidence" else "margin"
        edge = min(s[kind][key] for s in base.diagnostics["slots"] for kind in ("raw", "masked"))
    elif field == "min_alignment_margin":
        edge = base.diagnostics["alignment"]["margin"]
    else:
        edge = min(s["score_at_zero"] for s in base.diagnostics["alignment"]["slots"])
    assert getattr(DEFAULT_THRESHOLDS, field) <= edge < 1.0
    equal = replace(DEFAULT_THRESHOLDS, **{field: edge})
    stricter = replace(DEFAULT_THRESHOLDS, **{field: math.nextafter(edge, math.inf)})
    assert classify_foster_star_slots(frame, assets[0], enabled=True, thresholds=equal).stars == 4
    rejected = classify_foster_star_slots(frame, assets[0], enabled=True, thresholds=stricter)
    assert rejected.stars is None and rejected.reason == reason


def test_inputs_remain_unchanged(assets):
    frame = _render(assets, 4)
    before, blobs = frame.copy(), dict(assets[0])
    classify_foster_star_slots(frame, blobs, enabled=True)
    assert np.array_equal(frame, before) and blobs == assets[0]


# Separate manually inspected captured labels, not labels inferred from asset filenames.
CAPTURE_CASES = [
    pytest.param("OAF_FOSTER_STAR_FRAME", "ea769b4ad3fd51de9759d4b3a5b0238a5797167b627549c4ccc217e53b8f980b", 4, id="captured-4-fish"),
    pytest.param("OAF_FOSTER_STAR_FRAME_3", "45eb8608b35d6f77d967ae6e80a59bf58b339f3b626eab500ec23772c98ee1e4", 3, id="captured-3-fish"),
    pytest.param("OAF_FOSTER_STAR_FRAME_6", "129aec4dbcd125de9d8a8c159bd77a234e1da3e0c43a770fdd4f8f4ee0e9fc82", 6, id="captured-6-taiko"),
]


@pytest.mark.parametrize("variable,digest,expected", CAPTURE_CASES)
def test_optional_hash_locked_captured_v2_path(assets, variable, digest, expected):
    path = os.environ.get(variable)
    if not path:
        pytest.skip(f"Set {variable} to the external hash-locked saved PNG")
    data = Path(path).read_bytes()
    assert hashlib.sha256(data).hexdigest() == digest
    frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    assert _read_star_template(frame, BUNDLED) is None
    assert classify_foster_star_slots(frame, assets[0]).stars is None
    result = classify_foster_star_slots(frame, assets[0], enabled=True)
    d = result.diagnostics
    assert result.stars == expected, (result.reason, d)  # Fails honestly if measured geometry is insufficient.
    assert d["native"]["level"] is None
    assert all(s["raw"]["accepted"] and s["masked"]["accepted"] for s in d["slots"])
    assert [s["state"] for s in d["slots"]] == ["on"] * expected + ["off"] * (6 - expected)
    assert d["alignment"]["accepted"] and d["alignment"]["best_offset"] == [0, 0]
    if expected == 3:
        assert max(d["whole"], key=lambda k: d["whole"][k]["score"]) == 4
    if expected == 6:
        assert d["whole"][6]["score"] < .85
