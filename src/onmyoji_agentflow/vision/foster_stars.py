"""Experimental, fail-closed foster-star strip classifier; no I/O or integration.

Encoded bundled PNGs supply fixed source-anchored glyph references. Raw slots,
discriminative masked states, and masked common-offset geometry must agree.
Whole-template art is diagnostic only, except that an unambiguous native result
still vetoes conflicts. This is NOT a calibrated production recognizer.
Slots 1-3 lack same-position inactive exemplars; transferred gray references
and masks remain an experimental assumption. Every call requires explicit
opt-in. A result never establishes friend ownership or authorizes an action.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import hashlib
import math

import cv2
import numpy as np


# Frozen copies of foster.STAR_ORIGINS; deliberately no circular production import.
STAR_ORIGINS = {3: (835, 321), 4: (836, 322), 5: (834, 320), 6: (833, 320)}
TEMPLATE_SHAPES = {3: (25, 100, 3), 4: (25, 100, 3), 5: (26, 100, 3), 6: (27, 100, 3)}
TEMPLATE_SHA256 = {
    3: "86737913cd94e3fd6e912cd1d5a213e927f5b0246b5fa9cd94bc75787bc88fbb",
    4: "09bc688e3beb0e8a408780e70c93d608625af137d79d53bed4fc665e76ab4b82",
    5: "c90f5405713a771340c0a0253737eb39573d410f4641ba8887c29f57405ab463",
    6: "535b126a9581e69e8ebc4706ad6f97a7add5198d9333bf1cd284dac10ce8aec7",
}
# Half-open original-frame coordinates, independently inspected in the saved frame.
SLOT_RECTS = tuple((839 + 15 * i, 324, 853 + 15 * i, 344) for i in range(6))
LABEL_CARD_ROI = (760, 175, 245, 340)  # Native global x,y,width,height, not crop-local.
MIN_ACTIVE_SATURATION = 140.0
MAX_INACTIVE_SATURATION = 100.0
MIN_REFERENCE_SEPARATION = 0.10  # Mean absolute BGR difference / 255.
MIN_MASK_PIXELS = 16
MAX_SLOT_ALIGNMENT_REGRET = 0.01
NATIVE_SCORE_MIN = 0.85
NATIVE_MARGIN_MIN = 0.04


@dataclass(frozen=True)
class StarSlotThresholds:
    """Provisional safety bounds, not empirically calibrated probabilities."""

    min_slot_confidence: float = 0.90  # 1 - nearest-state raw BGR MAE / 255.
    min_slot_margin: float = 0.08  # Opposite-state MAE minus winning MAE, /255.
    min_whole_score: float = 0.93  # Retained diagnostic metadata; NEVER an acceptance gate.
    min_alignment_margin: float = 0.02  # Masked common-offset correlation margin.
    min_geometry_score: float = 0.90  # Per-slot spatial correlation, not whole-template score.
    min_value_ratio: float = 0.95
    max_value_ratio: float = 1.15


DEFAULT_THRESHOLDS = StarSlotThresholds()


@dataclass(frozen=True)
class FosterStarSlotResult:
    stars: int | None
    reason: str
    diagnostics: dict


@dataclass(frozen=True)
class _Reference:
    level: int
    slot: int
    image: np.ndarray


def _valid_thresholds(value):
    if not isinstance(value, StarSlotThresholds):
        return False
    fields = asdict(value)
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in fields.values()):
        return False
    floors = asdict(DEFAULT_THRESHOLDS)
    for key in fields:
        if key != "max_value_ratio" and not floors[key] <= fields[key] <= 1.0:
            return False
    return 1.0 <= value.max_value_ratio <= DEFAULT_THRESHOLDS.max_value_ratio


def _mae(left, right, mask=None):
    if mask is not None:
        left, right = left[mask], right[mask]
    return float(np.abs(left.astype(np.float32) - right.astype(np.float32)).mean()) / 255.0


def _hsv(image):
    return np.median(cv2.cvtColor(image, cv2.COLOR_BGR2HSV), axis=(0, 1))


def _slot_passes(confidence, margin, value_ratio, saturation, on, thresholds):
    """Policy boundary separated from measurement for deterministic unit tests."""
    return (
        all(math.isfinite(v) for v in (confidence, margin, value_ratio, saturation))
        and confidence >= thresholds.min_slot_confidence
        and margin >= thresholds.min_slot_margin
        and thresholds.min_value_ratio <= value_ratio <= thresholds.max_value_ratio
        and (saturation >= MIN_ACTIVE_SATURATION if on else saturation <= MAX_INACTIVE_SATURATION)
    )


def _slot_evidence(image, on_refs, off_refs, thresholds, mask=None):
    on_error, on_index = min((_mae(image, ref.image, mask), i) for i, ref in enumerate(on_refs))
    off_error, off_index = min((_mae(image, ref.image, mask), i) for i, ref in enumerate(off_refs))
    on = on_error < off_error
    ref = on_refs[on_index] if on else off_refs[off_index]
    confidence, margin = 1.0 - min(on_error, off_error), abs(on_error - off_error)
    hue, saturation, value = (float(v) for v in _hsv(image))
    ref_value = float(_hsv(ref.image)[2])
    ratio = value / ref_value if ref_value else 0.0
    accepted = _slot_passes(confidence, margin, ratio, saturation, on, thresholds)
    return {"state": ("on" if on else "off") if accepted else None,
            "accepted": accepted, "on_mae": on_error, "off_mae": off_error,
            "confidence": confidence, "margin": margin, "value_ratio": ratio,
            "hsv_median": [hue, saturation, value],
            "nearest_reference": {"level": ref.level, "slot": ref.slot}}


def _valid_card_roi(roi, shape):
    if (not isinstance(roi, (tuple, list)) or len(roi) != 4
            or any(type(v) is not int for v in roi) or tuple(roi) != LABEL_CARD_ROI):
        return False
    x, y, w, h = roi
    height, width = shape[:2]
    return (0 <= x < x + w <= width and 0 <= y < y + h <= height
            and all(x <= x0 - 2 and y <= y0 - 2 and x1 + 2 <= x + w and y1 + 2 <= y + h
                    for x0, y0, x1, y1 in SLOT_RECTS))


def _source_patch(decoded, level, slot):
    x0, y0, x1, y1 = SLOT_RECTS[slot - 1]
    ox, oy = STAR_ORIGINS[level]
    return decoded[level][y0 - oy:y1 - oy, x0 - ox:x1 - ox]


def _glyph_masks(decoded):
    """Query-independent orange/gray transition pixels, excluding probe borders.

    Slots 4-6 have exact same-position off/on source pairs 3/4, 4/5, 5/6.
    Slots 1-3 use a translated majority of those supports, intersected with
    their own active pixels in every source. No card-art or query fitting.
    """
    masks = []
    for slot in range(4, 7):
        off, on = _source_patch(decoded, slot - 1, slot), _source_patch(decoded, slot, slot)
        on_s = cv2.cvtColor(on, cv2.COLOR_BGR2HSV)[:, :, 1]
        off_s = cv2.cvtColor(off, cv2.COLOR_BGR2HSV)[:, :, 1]
        delta = np.abs(on.astype(np.float32) - off.astype(np.float32)).mean(axis=2)
        mask = ((on_s >= MIN_ACTIVE_SATURATION) & (off_s <= MAX_INACTIVE_SATURATION) & (delta >= 18))
        mask[[0, -1], :] = False
        mask[:, [0, -1]] = False
        masks.append(mask)
    common = np.count_nonzero(np.stack(masks), axis=0) >= 2
    first = []
    for slot in range(1, 4):
        mask = common.copy()
        for level in STAR_ORIGINS:
            saturation = cv2.cvtColor(_source_patch(decoded, level, slot), cv2.COLOR_BGR2HSV)[:, :, 1]
            mask &= saturation >= MIN_ACTIVE_SATURATION
        first.append(mask)
    result = tuple(first + masks)
    if any(int(mask.sum()) < MIN_MASK_PIXELS for mask in result):
        raise ValueError("insufficient_glyph_mask")
    return result


def _masked_correlation(query, reference, mask):
    # Center each channel across spatial pixels: flat orange/gray cannot score
    # as a glyph merely because its channel means agree. Raw brightness has a
    # separate unchanged veto; this metric measures spatial geometry only.
    a, b = query[mask].astype(np.float64), reference[mask].astype(np.float64)
    a -= a.mean(axis=0)
    b -= b.mean(axis=0)
    denominator = float(np.sqrt(np.sum(a * a) * np.sum(b * b)))
    if denominator <= 1e-8:
        return -1.0
    return float(np.clip(np.sum(a * b) / denominator, -1.0, 1.0))


def _masked_alignment(frame, decoded, masks, level, thresholds):
    """One shared offset; same prefix-labeled source held fixed at all 25 offsets.

    No per-offset source switching, slot translation, or whole-art scores.
    Per-slot grids also veto nonrigid arrangements hidden by an average peak.
    """
    grids, slots = [], []
    for slot, (rect, mask) in enumerate(zip(SLOT_RECTS, masks), 1):
        x0, y0, x1, y1 = rect
        reference = _source_patch(decoded, level, slot)
        grid = np.empty((5, 5), np.float64)
        for row, dy in enumerate(range(-2, 3)):
            for col, dx in enumerate(range(-2, 3)):
                query = frame[y0 + dy:y1 + dy, x0 + dx:x1 + dx]
                grid[row, col] = _masked_correlation(query, reference, mask)
        index = int(np.argmax(grid))
        row, col = divmod(index, 5)
        zero, best = float(grid[2, 2]), float(grid[row, col])
        grids.append(grid)
        slots.append({"slot": slot, "source_level": level, "mask_pixels": int(mask.sum()),
                      "score_at_zero": zero, "best_offset": [col - 2, row - 2],
                      "zero_regret": best - zero, "score_grid": grid.tolist()})
    common = np.mean(np.stack(grids), axis=0)
    index = int(np.argmax(common))
    row, col = divmod(index, 5)
    score = float(common[row, col])
    margin = score - float(np.delete(common.ravel(), index).max())
    offset = [col - 2, row - 2]
    failures = []
    if offset != [0, 0]:
        failures.append("misaligned")
    if margin < thresholds.min_alignment_margin:
        failures.append("ambiguous_alignment")
    if any(slot["score_at_zero"] < thresholds.min_geometry_score for slot in slots):
        failures.append("weak_slot_geometry")
    if any(slot["zero_regret"] > MAX_SLOT_ALIGNMENT_REGRET for slot in slots):
        failures.append("inconsistent_slot_geometry")
    return {"accepted": not failures, "reason": failures[0] if failures else "masked_alignment",
            "rejections": failures, "best_offset": offset, "score": score, "margin": margin,
            "score_at_zero": float(common[2, 2]), "score_grid": common.tolist(), "slots": slots}


def classify_foster_star_slots(
    frame: np.ndarray,
    templates: Mapping[int, bytes],
    *,
    enabled: bool = False,
    native_stars: int | None = None,
    thresholds: StarSlotThresholds = DEFAULT_THRESHOLDS,
    card_roi: tuple[int, int, int, int] = LABEL_CARD_ROI,
) -> FosterStarSlotResult:
    """Classify an explicitly enabled, globally anchored 1280x720 BGR star strip.

    This pure function never reads files, loads OCR, changes pixels, or calls a
    controller. ``templates`` contains encoded bytes of the four pinned PNGs
    keyed 3..6. Different assets/layouts require review, not silent retraining.
    ``card_roi`` is global xywh and must equal the native label-card ROI; it is
    a coordinate contract, NOT proof of current friend/card ownership.

    Native .85/.04 whole-template recognition is recomputed unchanged and any
    unambiguous conflict vetoes. Whole-template scores/winners otherwise remain
    diagnostic: surrounding card art must not decide glyph count or geometry.
    Both raw and masked states must give six clear contiguous slots. Masked
    source-anchored spatial comparisons must uniquely favor the shared zero
    offset, with meaningful margin and no strongly dissenting individual slot.
    No automatic fallback, rescaling, intensity correction, or income lookup.
    """
    details = {"experimental": True, "production_calibrated": False}

    def finish(reason, stars=None):
        return FosterStarSlotResult(stars, reason, details)

    if enabled is not True:
        return finish("disabled")
    if (not isinstance(frame, np.ndarray) or frame.shape != (720, 1280, 3)
            or frame.dtype != np.uint8):
        return finish("invalid_frame")
    if not _valid_card_roi(card_roi, frame.shape):
        return finish("invalid_card_roi")
    details["card_roi"] = list(card_roi)
    if native_stars is not None and (type(native_stars) is not int or not 1 <= native_stars <= 6):
        return finish("invalid_native_level")
    if not _valid_thresholds(thresholds):
        return finish("invalid_thresholds")
    details["thresholds"] = asdict(thresholds)
    if (not isinstance(templates, Mapping) or set(templates) != set(STAR_ORIGINS)
            or any(type(key) is not int for key in templates)):
        return finish("invalid_templates")
    decoded, hashes = {}, {}
    for level in STAR_ORIGINS:
        blob = templates[level]
        if type(blob) is not bytes:
            return finish("invalid_templates")
        hashes[level] = hashlib.sha256(blob).hexdigest()
        if hashes[level] != TEMPLATE_SHA256[level]:
            details["template_sha256"] = hashes
            return finish("template_hash_mismatch")
        image = cv2.imdecode(np.frombuffer(blob, np.uint8), cv2.IMREAD_UNCHANGED)
        if image is None or image.shape != TEMPLATE_SHAPES[level] or image.dtype != np.uint8:
            return finish("invalid_template_geometry")
        decoded[level] = image
    details["template_sha256"] = hashes
    details["strip_bgr_sha256"] = hashlib.sha256(frame[320:347, 833:936].tobytes()).hexdigest()

    # Verify every labeled patch has the actual expected visible color state.
    model = {slot: {True: [], False: []} for slot in range(1, 7)}
    for slot, (x0, y0, x1, y1) in enumerate(SLOT_RECTS, 1):
        for level, image in decoded.items():
            ox, oy = STAR_ORIGINS[level]
            patch = image[y0 - oy:y1 - oy, x0 - ox:x1 - ox]
            if patch.shape != (20, 14, 3):
                return finish("invalid_template_geometry")
            _, saturation, value = _hsv(patch)
            on = slot <= level
            if (value < 110 or (saturation < MIN_ACTIVE_SATURATION if on
                               else saturation > MAX_INACTIVE_SATURATION)):
                return finish("invalid_template_states")
            model[slot][on].append(_Reference(level, slot, patch))
    pooled_off = [ref for slot in range(4, 7) for ref in model[slot][False]]
    separations = {}
    for slot in model:
        if not model[slot][False]:
            model[slot][False] = pooled_off
        separations[slot] = min(_mae(a.image, b.image)
                                for a in model[slot][True] for b in model[slot][False])
        if separations[slot] < MIN_REFERENCE_SEPARATION:
            return finish("invalid_reference_separation")
    details["reference_separation"] = separations
    details["cross_slot_inactive_references"] = [1, 2, 3]
    try:
        masks = _glyph_masks(decoded)
    except ValueError as error:
        return finish(str(error))
    details["glyph_masks"] = [
        {"slot": slot, "rect": list(SLOT_RECTS[slot - 1]), "pixels": int(mask.sum()),
         "sha256": hashlib.sha256(mask.tobytes()).hexdigest(),
         "relative_yx": np.argwhere(mask).tolist(),
         "source_pair": [slot - 1, slot] if slot >= 4 else "translated-majority-of-4..6"}
        for slot, mask in enumerate(masks, 1)
    ]
    details["whole_gate"] = "diagnostic_only_except_native_conflict_veto"

    whole = {}
    for level, image in decoded.items():
        x, y = STAR_ORIGINS[level]
        h, w = image.shape[:2]
        response = cv2.matchTemplate(frame[y - 2:y + h + 2, x - 2:x + w + 2], image,
                                     cv2.TM_CCOEFF_NORMED)
        if response.shape != (5, 5) or not np.isfinite(response).all():
            return finish("invalid_whole_scores")
        index = int(np.argmax(response))
        row, col = divmod(index, 5)
        score = float(response[row, col])
        competitor = float(np.delete(response.ravel(), index).max())
        whole[level] = {"score": score, "origin": [x, y], "best_offset": [col - 2, row - 2],
                        "alignment_margin": score - competitor, "score_grid": response.tolist()}
    ranked = sorted(((entry["score"], level) for level, entry in whole.items()), reverse=True)
    native_margin = ranked[0][0] - ranked[1][0]
    native_level = ranked[0][1] if ranked[0][0] >= NATIVE_SCORE_MIN and native_margin >= NATIVE_MARGIN_MIN else None
    details["whole"] = whole
    details["native"] = {"level": native_level, "margin": native_margin,
                         "score_min": NATIVE_SCORE_MIN, "margin_min": NATIVE_MARGIN_MIN,
                         "supplied_level": native_stars}
    slots = []
    for slot, (rect, mask) in enumerate(zip(SLOT_RECTS, masks), 1):
        x0, y0, x1, y1 = rect
        patch = frame[y0:y1, x0:x1]
        raw = _slot_evidence(patch, model[slot][True], model[slot][False], thresholds)
        masked = _slot_evidence(patch, model[slot][True], model[slot][False], thresholds, mask)
        clear = raw["accepted"] and masked["accepted"] and raw["state"] == masked["state"]
        slots.append({"slot": slot, "rect": list(rect), **raw, "raw": raw, "masked": masked,
                      "accepted": clear, "state": raw["state"] if clear else None})
    details["slots"] = slots
    if native_stars is not None and native_level is not None and native_stars != native_level:
        return finish("native_conflict")
    if any(not slot["accepted"] for slot in slots):
        return finish("ambiguous_slots")
    states = [slot["state"] == "on" for slot in slots]
    count = sum(states)
    if states != [i < count for i in range(6)]:
        return finish("non_prefix")
    if count not in STAR_ORIGINS:
        return finish("unsupported_prefix")
    details["slot_prefix"] = count
    if any(known is not None and known != count for known in (native_level, native_stars)):
        return finish("native_conflict")
    alignment = _masked_alignment(frame, decoded, masks, count, thresholds)
    details["alignment"] = alignment
    if not alignment["accepted"]:
        return finish(alignment["reason"])
    return finish("experimental_slot_prefix", count)
