"""Portable native-geometry regressions; no saved frames, OCR or device runtime."""
import cv2
import numpy as np
import pytest

from onmyoji_agentflow import foster


_ROWS = [("first", 429, 221), ("second", 375, 327),
         ("third", 375, 434), ("fourth", 429, 541)]
_PURPLE = cv2.cvtColor(np.array([[[136, 200, 220]]], dtype=np.uint8),
                       cv2.COLOR_HSV2BGR)[0, 0]


def _blank():
    return np.zeros((720, 1280, 3), dtype=np.uint8)


def _edge(frame, y):
    frame[y:y + 2, 206:622] = _PURPLE


def _walls(frame, start, stop):
    frame[start:stop, 206:222] = _PURPLE
    frame[start:stop, 606:622] = _PURPLE


def _rectangle(upper, lower):
    frame = _blank()
    _edge(frame, upper)
    _edge(frame, lower)
    _walls(frame, upper + 8, lower - 8)
    return frame


def _occluded_rectangle():
    frame = _rectangle(280, 380)
    frame[280:282, 470:560] = 0  # PR25: badge hides upper edge, not x=320:450.
    return frame


def test_top_remnants_return_none_without_binding_a_visible_friend():
    # At y=191 the inferred center 141.5 is within 24 of nickname y=155;
    # the short wall must still block that otherwise tempting ownership match.
    boundary_rows = [("boundary-first", 375, 155), *_ROWS[1:]]
    for edge_y in (162, 172, 191):
        # Inverted [164:154], empty [164:164], short [164:183] (19 rows).
        frame = _blank()
        _edge(frame, edge_y)
        _walls(frame, 162, 605)
        for rows in (_ROWS, boundary_rows):
            assert foster.selected_friend(frame, rows) is None, (edge_y, rows)


def test_bottom_remnants_return_none_without_binding_a_visible_friend():
    boundary_rows = [*_ROWS[:3], ("boundary-last", 375, 590)]
    for edge_y in (602, 595, 576):
        # Inverted [610:603], empty [603:603], short [584:603] (19 rows).
        frame = _blank()
        _edge(frame, edge_y)
        _walls(frame, 162, 605)
        for rows in (_ROWS, boundary_rows):
            assert foster.selected_friend(frame, rows) is None, (edge_y, rows)


def test_complete_highlight_still_identifies_each_actual_row():
    for expected, _x, y in _ROWS:
        frame = _rectangle(y - 50, y + 50)
        assert foster.selected_friend(frame, _ROWS) == expected


def test_valid_top_clipped_row_still_selects_its_owner():
    frame = _blank()
    _edge(frame, 230)
    _walls(frame, 164, 222)
    rows = [("top", 375, 181), ("second", 375, 288),
            ("third", 375, 395), ("fourth", 375, 502)]
    assert foster.selected_friend(frame, rows) == "top"


def test_valid_bottom_clipped_row_still_selects_its_owner():
    frame = _blank()
    _edge(frame, 530)
    _walls(frame, 538, 603)
    rows = [("first", 375, 259), ("second", 375, 366),
            ("third", 375, 473), ("bottom", 375, 580)]
    assert foster.selected_friend(frame, rows) == "bottom"


def test_clipped_rows_without_continuous_wall_remain_unknown():
    for edge_y, nickname_y in ((230, 181), (530, 580)):
        frame = _blank()
        _edge(frame, edge_y)
        assert foster.selected_friend(frame, [("owner", 375, nickname_y)]) is None


def test_PR25_occluded_upper_edge_still_recovers_the_unique_owner():
    assert foster.selected_friend(_occluded_rectangle(), _ROWS) == "second"


def test_PR25_occlusion_with_missing_right_wall_remains_unknown():
    frame = _occluded_rectangle()
    frame[288:372, 606:622] = 0
    assert foster.selected_friend(frame, _ROWS) is None


def test_PR25_extra_edge_is_not_discarded_to_fit_one_friend():
    frame = _occluded_rectangle()
    _edge(frame, 500)
    assert foster.selected_friend(frame, [("only-name", 375, 327)]) is None


def test_sentinel_duplicate_and_crowded_rows_still_block_selection():
    frame = _rectangle(277, 377)
    bad_rows = [
        [_ROWS[0], ("\x00FOSTER_UNRESOLVED_NICKNAME\x00second", 375, 327), *_ROWS[2:]],
        [_ROWS[0], (_ROWS[0][0], 375, 327), *_ROWS[2:]],
        [_ROWS[0], _ROWS[1], ("crowded", 375, 390), _ROWS[3]],
    ]
    for rows in bad_rows:
        assert foster.selected_friend(frame, rows) is None, rows


def test_unexpected_error_in_a_valid_wall_conversion_is_not_swallowed(monkeypatch):
    frame = _blank()
    _edge(frame, 230)
    _walls(frame, 164, 222)  # Valid, nonempty 58-row crop: not the remnant bug.
    original = cv2.cvtColor

    def fail_wall_conversion(image, *args, **kwargs):
        if image.shape[1] == 16:
            raise cv2.error("unexpected valid-wall conversion failure")
        return original(image, *args, **kwargs)

    monkeypatch.setattr(cv2, "cvtColor", fail_wall_conversion)
    with pytest.raises(cv2.error, match="unexpected valid-wall conversion failure"):
        foster.selected_friend(frame, [("top", 375, 181)])
