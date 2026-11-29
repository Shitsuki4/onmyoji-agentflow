"""Pure foster-candidate ranking; device code only supplies OCR/colour evidence."""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata


CARD_PRIORITY = {"太鼓": 0, "斗鱼": 1, "伞室内": 2, "其他变异结界卡": 3, "太阴": 4}
STAR_ORIGINS = {3: (835, 321), 4: (836, 322), 5: (834, 320), 6: (833, 320)}


@dataclass(frozen=True)
class FosterCandidate:
    friend: str
    stars: int | None
    card_type: str | None
    remaining_s: int | None = None
    region: str | None = None
    evidence: dict | None = None

    @property
    def recognized(self) -> bool:
        return (type(self.stars) is int and 1 <= self.stars <= 6 and self.card_type in CARD_PRIORITY
                and (self.remaining_s is None or self.remaining_s > 0))


def foster_sort_key(candidate: FosterCandidate):
    """Return descending star order then user's same-star card preference."""
    return (-int(candidate.stars or 0), CARD_PRIORITY.get(candidate.card_type or "", 99),
            -(int(candidate.remaining_s or 0)))


def choose_foster(candidates: list[FosterCandidate]) -> FosterCandidate | None:
    known = [c for c in candidates if c.recognized]
    return min(known, key=foster_sort_key) if known else None


def read_countdown(text: str | None) -> int | None:
    """Parse a visible ``HH:MM:SS`` countdown without guessing a due time."""
    if not text:
        return None
    match = re.search(r"(?<!\d)(\d{1,2})\s*[:：]\s*(\d{2})\s*[:：]\s*(\d{2})(?!\d)", str(text))
    if not match:
        return None
    hours, minutes, seconds = (int(value) for value in match.groups())
    if minutes > 59 or seconds > 59:
        return None
    return hours * 3600 + minutes * 60 + seconds


def _load_star_variants(template_dir):
    """Validate an explicitly selected v1 bank; return no partially loaded bank."""
    import hashlib
    import json
    from pathlib import Path

    import cv2
    import numpy as np

    sources = {
        3: (25, 6124, "86737913cd94e3fd6e912cd1d5a213e927f5b0246b5fa9cd94bc75787bc88fbb"),
        4: (25, 6136, "09bc688e3beb0e8a408780e70c93d608625af137d79d53bed4fc665e76ab4b82"),
        5: (26, 6418, "c90f5405713a771340c0a0253737eb39573d410f4641ba8887c29f57405ab463"),
        6: (27, 6611, "535b126a9581e69e8ebc4706ad6f97a7add5198d9333bf1cd284dac10ce8aec7"),
    }

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate star manifest key")
            result[key] = value
        return result

    root = Path(template_dir).resolve(strict=True)
    manifest = root / "star_variants.json"
    if manifest.is_symlink() or manifest.resolve(strict=True).parent != root:
        raise ValueError("star manifest must be local")
    payload = manifest.read_bytes()
    if len(payload) > 65536:
        raise ValueError("star manifest too large")
    bank = json.loads(payload.decode("utf-8"), object_pairs_hook=unique)
    if (not isinstance(bank, dict) or set(bank) != {"version", "templates"}
            or type(bank["version"]) is not int or bank["version"] != 1):
        raise ValueError("unsupported star manifest")
    entries = bank["templates"]
    if not isinstance(entries, list) or not 4 <= len(entries) <= 64:
        raise ValueError("invalid star template count")
    templates, names, originals = [], set(), set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"file", "level", "rect_xywh", "bytes", "sha256"}:
            raise ValueError("invalid star template record")
        name, level = entry["file"], entry["level"]
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*\.png", name)
                or type(level) is not int or level not in sources or name.casefold() in names):
            raise ValueError("invalid star template name or level")
        height, source_bytes, source_sha = sources[level]
        rect = entry["rect_xywh"]
        if (not isinstance(rect, list) or any(type(value) is not int for value in rect)
                or rect != [*STAR_ORIGINS[level], 100, height]
                or type(entry["bytes"]) is not int or not 0 < entry["bytes"] <= 1048576
                or not isinstance(entry["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])):
            raise ValueError("invalid star template geometry or digest")
        names.add(name.casefold())
        path = root / name
        if path.is_symlink() or path.resolve(strict=True).parent != root:
            raise ValueError("star template must be local")
        blob = path.read_bytes()
        if (len(blob) != entry["bytes"] or hashlib.sha256(blob).hexdigest() != entry["sha256"]
                or not blob.startswith(b"\x89PNG\r\n\x1a\n")):
            raise ValueError("star template bytes differ")
        image = cv2.imdecode(np.frombuffer(blob, np.uint8), cv2.IMREAD_UNCHANGED)
        if (image is None or image.shape != (height, 100, 3) or image.dtype != np.uint8
                or not np.any(np.ptp(image, axis=(0, 1)))):
            raise ValueError("invalid star template pixels")
        if name == f"utilize_u_big_{level}.png":
            if (entry["bytes"], entry["sha256"]) != (source_bytes, source_sha):
                raise ValueError("original star template changed")
            originals.add(level)
        templates.append((level, image))
    if originals != set(sources):
        raise ValueError("all four original star templates are required")
    return tuple(templates)

def _read_star_template(frame, template_dir):
    from pathlib import Path

    import cv2
    import numpy as np

    if frame.shape[:2] != (720, 1280):
        return None
    manifest = Path(template_dir) / "star_variants.json"
    if manifest.exists() or manifest.is_symlink():
        try:
            level_scores = {}
            for level, template in _load_star_variants(template_dir):
                x, y = STAR_ORIGINS[level]
                h, w = template.shape[:2]
                crop = frame[y - 2:y + h + 2, x - 2:x + w + 2]
                scores = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
                if scores.shape != (5, 5) or not np.isfinite(scores).all():
                    return None
                score = float(cv2.minMaxLoc(scores)[1])
                level_scores[level] = max(level_scores.get(level, -1.0), score)
            matches = sorted(((score, level) for level, score in level_scores.items()), reverse=True)
            return matches[0][1] if matches[0][0] >= 0.85 and matches[0][0] - matches[1][0] >= 0.04 else None
        except (OSError, ValueError, TypeError, RuntimeError, cv2.error):
            return None
    matches = []
    for level, (x, y) in STAR_ORIGINS.items():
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


def read_card(boxes, frame=None, template_dir=None):
    values = [re.sub(r"\s", "", value) for value, _, _ in boxes]
    text = " ".join(values)
    if "已占用" in text:
        return None, "occupied"
    if "未放置" in text:
        return None, "empty"
    card_types = {name for name in CARD_PRIORITY if name in text}
    if "伞内室" in text:
        card_types.add("伞室内")
    if not card_types and any(name in text for name in ("变异", "美食", "胧车", "口水蛙", "葫芦酒", "孟婆汤", "绵绵冰")):
        card_types.add("其他变异结界卡")
    if len(card_types) != 1:
        return None, "unknown"
    ocr_stars = {int(value) for value in re.findall(r"(?<!\d)([1-6])\s*星", text)}
    if len(ocr_stars) > 1:
        return None, "unknown"
    image_stars = _read_star_template(frame, template_dir) if frame is not None and template_dir is not None else None
    stars = next(iter(ocr_stars), None)
    if image_stars is not None and stars is not None and image_stars != stars:
        return None, "unknown"
    stars = stars or image_stars
    if stars is None:
        return None, "unknown"
    remaining = read_countdown(text)
    if remaining == 0:
        return None, "expired"
    return FosterCandidate("", stars, card_types.pop(), remaining), "known"


# Native friend-panel ownership contract, in original 1280x720 coordinates.
# Thumbnail assets begin at x=530..543. The full pass preserves the legacy
# context; the second pass applies the explicit nickname-column ROI. A box in
# the intervening strip is unresolved, never shortened to fit.
_FRIEND_ROI = (200, 145, 430, 460)
_FRIEND_NICKNAME_ROI = (318, 145, 212, 460)
_FRIEND_COLUMNS = ((200, 318), (318, 530), (543, 616))
_FRIEND_ROW_Y = (155, 590)
_FRIEND_ROW_MATCH_X_TOLERANCE = 8
_FRIEND_ROW_MATCH_Y_TOLERANCE = 8
_UNRESOLVED_FRIEND_NICKNAME = "\x00FOSTER_UNRESOLVED_NICKNAME\x00"


def _friend_box(box):
    try:
        name, x, y = box
        name, x, y = str(name), int(x), int(y)
    except (TypeError, ValueError):
        return None
    if not name.strip():
        return None
    return name, x, y


def _colored_friend_label_bands(frame):
    """Find compact, saturated text bands in the name column from pixels only."""
    if frame is None or frame.shape != (720, 1280, 3):
        return []
    import cv2
    import numpy as np

    x0, x1 = _FRIEND_COLUMNS[1]
    y0, y1 = 145, 605
    hsv = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    colored = cv2.inRange(hsv, (0, 65, 65), (179, 255, 255))
    active = np.flatnonzero(np.count_nonzero(colored, axis=1) > 0)
    groups = np.split(active, np.flatnonzero(np.diff(active) > 2) + 1) if len(active) else []
    bands = []
    for group in groups:
        top, bottom = int(group[0]), int(group[-1]) + 1
        height = bottom - top
        band = colored[top:bottom]
        ys, xs = np.nonzero(band)
        if not 7 <= height <= 28 or len(xs) < 18:
            continue
        left, right = int(xs.min()) + x0, int(xs.max()) + x0 + 1
        if not 8 <= right - left <= 110:
            continue
        if int(np.max(np.count_nonzero(band, axis=1))) > 100:
            continue
        bands.append((left, top + y0, right, bottom + y0))
    return bands


def _corroborated_friend_rows(full_boxes, nickname_boxes, colored_label_bands=()):
    """Keep one-to-one OCR agreements; exclude only geometrically owned color labels."""
    full = []
    recent_badges = []
    unresolved_full = []
    unresolved = set()
    left, right = _FRIEND_COLUMNS[1]
    icon_left = _FRIEND_COLUMNS[2][0]
    icon_right = _FRIEND_COLUMNS[2][1]
    y_min, y_max = _FRIEND_ROW_Y

    for raw in full_boxes:
        box = _friend_box(raw)
        if box is None:
            continue
        name, x, y = box
        if not y_min <= y <= y_max:
            continue
        # The badge is anchored at the row's upper-right label position; the
        # same text in the nickname column remains ordinary OCR evidence.
        if "".join(name.split()) == "最近寄养" and 480 <= x < right:
            recent_badges.append(box)
        elif left <= x < right:
            full.append(box)
        elif right <= x < icon_left:
            unresolved_full.append(box)
            unresolved.add((name.strip(), y))
        # The portrait/badge and thumbnail columns have separate owners.
        # Their OCR is not nickname evidence, including when it is numeric.
        elif icon_left <= x < icon_right or _FRIEND_COLUMNS[0][0] <= x < left:
            continue

    nickname = []
    for raw in nickname_boxes:
        box = _friend_box(raw)
        if box is None:
            continue
        name, x, y = box
        if left <= x < right and y_min <= y <= y_max:
            nickname.append(box)

    badge_fragments = set()
    for nickname_index, (nickname_name, nickname_x, nickname_y) in enumerate(nickname):
        fragment = "".join(nickname_name.split())
        if not fragment:
            continue
        for badge_name, badge_x, badge_y in recent_badges:
            badge = "".join(badge_name.split())
            if (not badge.startswith(fragment)
                    or abs(nickname_x - badge_x) > 24 or abs(nickname_y - badge_y) > 3):
                continue
            nickname_collision = any(
                abs(full_y - nickname_y) <= 12 for _full_name, _full_x, full_y in full
            )
            if not nickname_collision:
                badge_fragments.add(nickname_index)
                break
    nickname = [box for index, box in enumerate(nickname) if index not in badge_fragments]

    title_links = {}
    for nickname_index, (nickname_name, nickname_x, nickname_y) in enumerate(nickname):
        own_full = [index for index, (name, x, y) in enumerate(full)
                    if foster_friend_key(name) == foster_friend_key(nickname_name)
                    and abs(x - nickname_x) <= _FRIEND_ROW_MATCH_X_TOLERANCE
                    and abs(y - nickname_y) <= _FRIEND_ROW_MATCH_Y_TOLERANCE]
        if len(own_full) != 1:
            continue
        possible_bands = [band for band in colored_label_bands
                          if band[0] - 4 <= nickname_x < band[2] + 4
                          and band[1] - 3 <= nickname_y <= band[3] + 3]
        if possible_bands:
            continue
        attached_titles = []
        for full_index, (_name, x, y) in enumerate(full):
            color_bands = [band for band in colored_label_bands
                           if band[0] - 4 <= x < band[2] + 4
                           and band[1] - 3 <= y <= band[3] + 3]
            if (len(color_bands) == 1 and 16 <= nickname_y - y <= 48
                    and abs(nickname_x - x) <= 110):
                attached_titles.append(full_index)
        if len(attached_titles) == 1:
            title_links.setdefault(attached_titles[0], []).append(nickname_index)

    proven_titles = {full_index for full_index, owners in title_links.items() if len(owners) == 1}
    removed_title_boxes = [full[index] for index in proven_titles]
    full = [box for index, box in enumerate(full) if index not in proven_titles]
    nickname = [box for box in nickname if not any(
        foster_friend_key(box[0]) == foster_friend_key(title[0])
        and abs(box[1] - title[1]) <= _FRIEND_ROW_MATCH_X_TOLERANCE
        and abs(box[2] - title[2]) <= _FRIEND_ROW_MATCH_Y_TOLERANCE
        for title in removed_title_boxes)]

    edges = []
    reverse_edges = [[] for _ in nickname]
    for full_index, (full_name, full_x, full_y) in enumerate(full):
        matches = [index for index, (name, nickname_x, nickname_y) in enumerate(nickname)
                   if foster_friend_key(full_name) == foster_friend_key(name)
                   and abs(full_x - nickname_x) <= _FRIEND_ROW_MATCH_X_TOLERANCE
                   and abs(full_y - nickname_y) <= _FRIEND_ROW_MATCH_Y_TOLERANCE]
        edges.append(matches)
        for index in matches:
            reverse_edges[index].append(full_index)

    accepted = []
    for full_index, box in enumerate(full):
        matches = edges[full_index]
        if len(matches) == 1 and len(reverse_edges[matches[0]]) == 1:
            accepted.append(box)
        else:
            unresolved_full.append(box)
            unresolved.add((box[0].strip(), box[2]))
    for nickname_index, box in enumerate(nickname):
        if len(reverse_edges[nickname_index]) != 1:
            unresolved.add((box[0].strip(), box[2]))

    accepted.extend(recent_badges)
    accepted.extend(unresolved_full)
    accepted.extend((_UNRESOLVED_FRIEND_NICKNAME + name, right, y)
                    for name, y in sorted(unresolved))
    return accepted


def _exclusive_friend_rows(rows):
    centers = sorted(y for _, _, y in rows)
    return (all(name.strip() and 318 <= x < 530 and 155 <= y <= 590 for name, x, y in rows)
            and all(lower - upper >= 89 for upper, lower in zip(centers, centers[1:])))


def _selected_friend_occluded_border(frame, rows, full_bands):
    """Recover one complete native row; never search around a requested name."""
    import cv2
    import numpy as np

    # Fixed 1280x720 UI geometry, not connected-component fitting.
    # Evidence: e1fc41892ff742cb9c133f921f479ad4/frame-002..004.png.
    # The recent-foster badge obscures the upper edge within x=470..560.
    # x=320:450 avoids it; both actual side walls must independently agree.
    top, bottom = 162, 605
    if len(full_bands) > 2:
        return None
    hsv = cv2.cvtColor(frame[top:bottom, 206:622], cv2.COLOR_BGR2HSV)
    purple = cv2.inRange(hsv, (116, 105, 115), (157, 255, 255))
    segment = purple[:, 320 - 206:450 - 206]
    lines = np.flatnonzero(
        np.count_nonzero(segment, axis=1) >= segment.shape[1] * .8
    ) + top
    bands = [band for band in np.split(
        lines, np.flatnonzero(np.diff(lines) > 8) + 1
    ) if len(band) >= 2]
    # Inspect the entire panel, before using any nickname position. Extra
    # bands, a second rectangle or an incomplete rectangle are not discarded.
    if len(bands) != 2:
        return None
    upper, lower = [float(np.mean(band)) for band in bands]
    if not 89 <= lower - upper <= 112:
        return None

    # Every original full-width observation must agree one-to-one with the
    # recovered edges. Do not ignore contradictory original colour evidence.
    owners = []
    for band in full_bands:
        matches = [index for index, edge in enumerate((upper, lower))
                   if abs(float(np.mean(band)) - edge) <= 8]
        if len(matches) != 1:
            return None
        owners.append(matches[0])
    if len(set(owners)) != len(owners):
        return None

    wall_top, wall_bottom = int(upper) + 8, int(lower) - 8
    if wall_bottom - wall_top < 20:
        return None
    for left, right in ((206, 222), (606, 622)):
        wall = purple[wall_top - top:wall_bottom - top,
                      left - 206:right - 206]
        # Original >=3 purple pixels on >=80% of wall rows, corroborated
        # by >=3 fixed columns spanning >=80% of the same wall height.
        # The column check prevents scattered purple marks imitating a wall.
        if (np.mean(np.count_nonzero(wall, axis=1) >= 3) < .8
                or np.count_nonzero(
                    np.count_nonzero(wall, axis=0) >= wall.shape[0] * .8
                ) < 3):
            return None

    center = (upper + lower) / 2
    matches = [name for name, _, y in rows if abs(y - center) <= 24]
    return matches[0] if len(matches) == 1 else None


def selected_friend(frame, rows):
    """Read the nickname inside the unique highlighted row on the 1280x720 friend panel."""
    import cv2
    import numpy as np

    if frame is None or frame.shape != (720, 1280, 3):
        return None
    rows = list(rows)
    if (not _exclusive_friend_rows(rows)
            or len({foster_friend_key(name) for name, _, _ in rows}) != len(rows)
            or any("\x00" in name or "FOSTER_UNRESOLVED_NICKNAME" in name
                   for name, _, _ in rows)):
        return None
    top, bottom = 162, 605
    panel = cv2.cvtColor(frame[top:bottom, 320:600], cv2.COLOR_BGR2HSV)
    purple = cv2.inRange(panel, (116, 105, 115), (157, 255, 255))
    lines = np.flatnonzero(np.count_nonzero(purple, axis=1) >= panel.shape[1] * 0.8) + top
    bands = [band for band in np.split(lines, np.flatnonzero(np.diff(lines) > 8) + 1) if len(band) >= 2]
    if len(bands) == 2:
        upper, lower = [float(np.mean(band)) for band in bands]
        if not 89 <= lower - upper <= 112:
            return _selected_friend_occluded_border(frame, rows, bands)
        center = (upper + lower) / 2
    elif len(bands) == 1:
        border = float(np.mean(bands[0]))
        # The list can clip one edge of the highlighted top or bottom row.
        # Require a continuous coloured wall toward the clipping edge as well.
        row_height = 100
        if border + row_height >= bottom - 4:
            wall_top, wall_bottom, center = int(border) + 8, bottom - 2, border + row_height / 2
        elif border - 89 < top:
            wall_top, wall_bottom, center = top + 2, int(border) - 8, border - row_height / 2
        else:
            return _selected_friend_occluded_border(frame, rows, bands)
        # A clipped edge can leave an inverted/empty or too-short wall.
        # Reject before cvtColor; do not clamp or invent a selected row.
        if not (top <= wall_top < wall_bottom <= bottom) or wall_bottom - wall_top < 20:
            return None
        wall = cv2.cvtColor(frame[wall_top:wall_bottom, 206:222], cv2.COLOR_BGR2HSV)
        if wall.shape[0] < 20:
            return None
        wall_purple = cv2.inRange(wall, (116, 105, 115), (157, 255, 255))
        if np.mean(np.count_nonzero(wall_purple, axis=1) >= 3) < .8:
            return None
    else:
        return _selected_friend_occluded_border(frame, rows, bands)
    matches = [name for name, _, y in rows if abs(y - center) <= 24]
    return matches[0] if len(matches) == 1 else None


def foster_friend_key(name):
    """Unify OCR width variants while retaining the nickname and its punctuation."""
    return "".join(unicodedata.normalize("NFKC", char)
                   if unicodedata.east_asian_width(char) in {"F", "H"} else char for char in name).strip()


def read_foster_friend_rows(frame, reader, *, cross_region=False):
    """Read nicknames only when the legacy and owner-column OCR agree."""
    if cross_region and frame.shape == (720, 1280, 3):
        import cv2

        frame = frame.copy()
        labels = frame[145:605, 318:611]
        hsv = cv2.cvtColor(labels, cv2.COLOR_BGR2HSV)
        text = cv2.inRange(hsv, (0, 0, 0), (179, 102, 124))
        labels[text == 0] = 255
    colored_label_bands = _colored_friend_label_bands(frame)
    full_boxes = reader(frame, list(_FRIEND_ROI))
    nickname_boxes = reader(frame, list(_FRIEND_NICKNAME_ROI))
    return _corroborated_friend_rows(full_boxes, nickname_boxes, colored_label_bands)


def _unread_cross_friend_centers(frame, rows):
    """Locate visible dark nickname lines without a recognized OCR row."""
    if frame.shape != (720, 1280, 3):
        return []
    import cv2
    import numpy as np

    top = 165
    area = cv2.cvtColor(frame[top:599, 330:590], cv2.COLOR_BGR2HSV)
    text = cv2.inRange(area, (0, 0, 0), (179, 102, 124))
    ink = np.count_nonzero(text, axis=1)
    lines = np.flatnonzero(ink >= 8)
    groups = np.split(lines, np.flatnonzero(np.diff(lines) > 4) + 1)
    centers = [top + (int(group[0]) + int(group[-1])) / 2
               for group in groups if 8 <= len(group) <= 33 and sum(ink[group]) >= 180]
    return [center for center in centers if 180 <= center <= 590
            and not any(315 <= x <= 610 and abs(y - center) <= 15 for _name, x, y in rows)]


def missing_cross_friend_rows(frame, rows):
    """Count visible dark nickname lines without a recognized OCR row."""
    return len(_unread_cross_friend_centers(frame, rows))


def supplement_cross_friend_rows(frame, rows, nickname_templates):
    """Use local nickname calibrations only for unique, otherwise unread rows."""
    from .vision.template import match_template

    centers = _unread_cross_friend_centers(frame, rows)
    recognized = {foster_friend_key(name) for name, x, _ in rows if 315 <= x <= 610}
    matched = {center: [] for center in centers}
    for name, path in nickname_templates.items():
        if foster_friend_key(name) in recognized:
            continue
        hits = []
        for center in centers:
            hit, _, box = match_template(frame, path, (318, int(center) - 22, 284, 45),
                                         threshold=.95, strict_roi=True)
            if hit:
                hits.append((center, box[0] + box[2] // 2))
        if len(hits) == 1:
            center, x = hits[0]
            matched[center].append((name, x, int(center)))
    return [*rows, *(hits[0] for hits in matched.values() if len(hits) == 1)]


class FosterSelector:
    """Inspect every visible friend in both tabs before choosing; one input per step."""

    def __init__(self, max_pages=30, *, require_highlight=False):
        self.max_pages = max_pages
        self.require_highlight = require_highlight
        self.phase = "tab"
        self.region = 0
        self.page = 0
        self.seen = set()
        self.candidates = []
        self.pending = None
        self.best = None
        self.unknown = []
        self.previous_page = None
        self.selection_checks = 0

    def step(self, boxes, card_boxes, frame=None, template_dir=None, *, active_region=None):
        from dataclasses import replace
        tabs = [[250, 115, 285, 135], [370, 115, 405, 135]]
        boxes = list(boxes)
        if any(str(name).startswith(_UNRESOLVED_FRIEND_NICKNAME) for name, _, _ in boxes):
            return {"stop": {"reason": "好友昵称归属存在歧义，暂停核对", "result": "blocked"}}
        rows = [(text.strip(), coord_x, coord_y) for text, coord_x, coord_y in boxes
                if 318 <= coord_x < 530 and 155 <= coord_y <= 590 and text.strip()]
        if self.require_highlight:
            rows = [(foster_friend_key(name), x, y) for name, x, y in rows if "最近寄养" not in name.replace(" ", "")]
            if len({row[0] for row in rows}) != len(rows):
                return {"stop": {"reason": "当前好友列表有重复昵称，暂停核对寄养", "result": "blocked"}}
            if not _exclusive_friend_rows(rows):
                return {"stop": {"reason": "好友昵称未能独占匹配列表行，暂停核对", "result": "blocked"}}
        rows.sort(key=lambda box: box[2])
        if self.require_highlight and active_region is None:
            return {"stop": {"reason": "未能明确识别当前好友列表标签", "result": "blocked"}}
        if self.phase == "tab":
            if self.require_highlight and active_region != self.region:
                return {"click": tabs[self.region], "delay": 1000}
            self.phase = "reset"
            if not self.require_highlight:
                return {"click": tabs[self.region], "delay": 1000}
        if self.require_highlight and active_region != self.region:
            return {"stop": {"reason": "好友列表切换后归属未通过核对", "result": "blocked"}}
        if self.phase == "reset":
            self.phase = "locate" if self.best else "scan"
            return {"click": [184, 185, 193, 196], "delay": 1200}
        if self.require_highlight and self.phase in ("detail", "verify"):
            expected = self.pending if self.phase == "detail" else self.best.friend
            if selected_friend(frame, rows) != expected:
                self.selection_checks += 1
                if self.selection_checks < 4:
                    return {"wait": 300}
                return {"stop": {"reason": "选中框与本次目标好友不符，未采用当前卡片", "result": "blocked"}}
            self.selection_checks = 0
        if self.phase == "detail":
            card, status = read_card(card_boxes, frame, template_dir)
            if card:
                self.candidates.append(replace(card, friend=self.pending, region=str(self.region),
                                                evidence={"page": self.page}))
            elif status == "unknown":
                self.unknown.append((self.region, self.pending))
            self.phase = "scan"
        if self.phase == "verify":
            card, status = read_card(card_boxes, frame, template_dir)
            if status != "known" or (card.stars, card.card_type) != (self.best.stars, self.best.card_type):
                return {"stop": {"reason": "候选结界卡已变化或无法复核，暂停寄养", "result": "blocked"}}
            self.phase = "previewed"
        if self.phase == "previewed":
            reason = ("最佳候选好友、卡型和星级已复核，等待核对空位与寄养式神" if self.require_highlight else
                      "最佳候选卡型和星级已复核，等待核对好友归属和白达摩等级")
            return {"stop": {"reason": reason,
                             "result": "blocked", "evidence": {"stars": self.best.stars,
                             "card_type": self.best.card_type, "region": self.best.region}}}
        if self.phase == "locate":
            for name, _, row_y in rows:
                if name == self.best.friend:
                    self.phase = "verify"
                    return {"click": [340, row_y - 10, 510, row_y + 10], "delay": 900}
            self.page += 1
            if self.page >= self.max_pages:
                return {"stop": {"reason": "重新定位最佳好友失败", "result": "blocked"}}
            return {"swipe": {"from": [400, 520, 420, 535], "to": [400, 205, 420, 220]}, "delay": 1000}
        if not rows:
            return {"stop": {"reason": "好友列表昵称识别不足，暂停选卡", "result": "blocked"}}
        fingerprint = tuple(row[0] for row in rows)
        if self.require_highlight and self.previous_page is not None and not set(fingerprint).intersection(self.previous_page):
            return {"stop": {"reason": "滚动后两屏好友没有重叠，无法确认所有结界卡均已检查", "result": "blocked"}}
        for name, _, row_y in rows:
            key = (self.region, name)
            if key not in self.seen:
                self.seen.add(key)
                self.pending = name
                self.phase = "detail"
                return {"click": [340, row_y - 10, 510, row_y + 10], "delay": 900}
        ended = self.previous_page == fingerprint
        self.previous_page = fingerprint
        if ended:
            if self.region == 0:
                self.region = 1
                self.phase = "tab"
                self.page = 0
                self.previous_page = None
                return self.step(boxes, card_boxes, frame, template_dir, active_region=active_region)
            if self.unknown:
                return {"stop": {"reason": f"{len(self.unknown)} 个候选卡型或星级未识别，不能确认全局最优", "result": "blocked"}}
            self.best = choose_foster(self.candidates)
            if self.best is None:
                return {"stop": {"reason": "同区和跨区均未找到有效结界卡，不使用基础经验寄养", "result": "skipped"}}
            self.region = int(self.best.region)
            self.page = 0
            self.phase = "tab"
            return self.step(boxes, card_boxes, frame, template_dir, active_region=active_region)
        self.page += 1
        if self.page >= self.max_pages:
            return {"stop": {"reason": "好友列表扫描达到上限，尚未完整比较", "result": "blocked"}}
        if self.require_highlight:
            return {"swipe": {"from": [400, 480, 420, 490], "to": [400, 340, 420, 350]},
                    "duration_ms": [650, 700], "delay": 1100}
        return {"swipe": {"from": [400, 525, 420, 540], "to": [400, 205, 420, 220]}, "delay": 1000}
