"""Synthetic native-geometry checks; no OCR engine, upstream checkout or device."""
from __future__ import annotations

import cv2
import numpy as np
import pytest

from onmyoji_agentflow import foster


def forbidden(*args, **kwargs):
    raise AssertionError("unexpected fallback, card recognition or local-star call")


@pytest.fixture(autouse=True)
def no_card_or_star_recognition(monkeypatch):
    monkeypatch.setattr(foster, "read_card", forbidden)
    monkeypatch.setattr(foster, "_read_star_template", forbidden)


def blank():
    return np.full((720, 1280, 3), 40, dtype=np.uint8)


def colour(hsv=(135, 200, 200)):
    return cv2.cvtColor(np.array([[hsv]], dtype=np.uint8), cv2.COLOR_HSV2BGR)[0, 0]


def horizontal(frame, top, *, x0=210, x1=622, ink=None):
    ink = colour() if ink is None else ink
    frame[top:top + 4, x0:x1] = ink
    frame[top + 6:top + 10, x0:x1] = ink


def rectangle(frame, top=274, separation=99, *, occluded=True,
              left=True, right=True, ink=None):
    ink = colour() if ink is None else ink
    horizontal(frame, top, ink=ink)
    horizontal(frame, top + separation, ink=ink)
    if left:
        frame[top:top + separation + 10, 210:218] = ink
    if right:
        frame[top:top + separation + 10, 610:618] = ink
    if occluded:
        # The badge hides only the upper right span, not the fixed fallback
        # segment x=320:450. No production threshold is changed.
        frame[top:top + 10, 470:560] = (30, 170, 210)
    return frame


def test_normal_two_edge_path_does_not_invoke_fallback(monkeypatch):
    frame = rectangle(blank(), top=174, occluded=False)
    monkeypatch.setattr(foster, "_selected_friend_occluded_border", forbidden)
    assert foster.selected_friend(frame, [("first", 390, 228)]) == "first"


def test_badge_occlusion_recovers_actual_title_row_and_preserves_frame():
    frame = rectangle(blank())
    frame[305:315, 335:385] = colour()  # A compact purple title is not a frame.
    before = frame.copy()
    rows = [("first", 395, 221), ("title-owner", 401, 344),
            ("third", 375, 435), ("fourth", 389, 542)]
    assert foster.selected_friend(frame, rows) == "title-owner"
    np.testing.assert_array_equal(frame, before)


def test_geometry_not_requested_name_or_row_iteration_order():
    frame = rectangle(blank())
    rows = [("third", 375, 435), ("first", 395, 221),
            ("actual-owner", 401, 344)]
    assert foster.selected_friend(frame, rows) == "actual-owner"
    assert foster.selected_friend(frame, [("elsewhere", 390, 435)]) is None


def test_title_without_frame_is_not_a_selection():
    frame = blank()
    frame[305:315, 330:430] = colour()
    assert foster.selected_friend(frame, [("title-owner", 401, 344)]) is None


def test_two_horizontal_marks_without_side_walls_are_not_a_rectangle():
    frame = rectangle(blank(), left=False, right=False)
    assert foster.selected_friend(frame, [("owner", 401, 344)]) is None


@pytest.mark.parametrize("left,right", [(False, True), (True, False)])
def test_each_real_side_wall_is_required(left, right):
    frame = rectangle(blank(), left=left, right=right)
    assert foster.selected_friend(frame, [("owner", 401, 344)]) is None


@pytest.mark.parametrize("x0,x1", [(206, 222), (606, 622)])
def test_half_wall_cannot_meet_original_eighty_percent_coverage(x0, x1):
    frame = rectangle(blank())
    frame[286:330, x0:x1] = 40
    assert foster.selected_friend(frame, [("owner", 401, 344)]) is None


def test_scattered_purple_marks_cannot_replace_fixed_vertical_columns():
    frame = rectangle(blank())
    frame[286:369, 606:622] = 40
    ink = colour()
    for y in range(286, 369):
        offset = (y - 286) % 12
        frame[y, 606 + offset:609 + offset] = ink
    assert foster.selected_friend(frame, [("owner", 401, 344)]) is None


@pytest.mark.parametrize("separation", [70, 88, 113, 140])
def test_wrong_frame_height_is_rejected(separation):
    frame = rectangle(blank(), separation=separation)
    center = 274 + 4.5 + separation / 2
    assert foster.selected_friend(frame, [("owner", 401, int(center))]) is None


@pytest.mark.parametrize("first_occluded,second_occluded", [
    (False, False), (True, False), (True, True),
])
def test_two_frames_are_not_reduced_to_the_row_that_has_a_nickname(
        first_occluded, second_occluded):
    frame = rectangle(blank(), top=174, occluded=first_occluded)
    rectangle(frame, top=410, occluded=second_occluded)
    # Only one OCR row is supplied: geometry must still reject both frames.
    assert foster.selected_friend(frame, [("one-visible-name", 390, 464)]) is None


@pytest.mark.parametrize("rows", [
    [("same", 390, 344), ("same", 390, 435)],
    [("Ａ", 390, 344), ("A", 390, 435)],
    [("owner", 390, 344), ("too-close", 390, 400)],
    [("owner", 530, 344)],
    [("", 390, 344)],
    [("   ", 390, 344)],
])
def test_original_exclusive_and_unique_row_guards_remain(rows):
    assert foster.selected_friend(rectangle(blank()), rows) is None


@pytest.mark.parametrize("occluded", [False, True])
@pytest.mark.parametrize("name", [
    "\x00FOSTER_UNRESOLVED_NICKNAME\x00owner",
    "FOSTER_UNRESOLVED_NICKNAMEowner",
    "owner\x00",
])
def test_sentinel_cannot_become_an_ordinary_selected_nickname(occluded, name):
    frame = rectangle(blank(), occluded=occluded)
    assert foster.selected_friend(frame, [(name, 401, 344)]) is None


@pytest.mark.parametrize("nickname_y,expected", [
    (304, "owner"), (352, "owner"), (303, None), (353, None),
])
def test_original_twenty_four_pixel_ownership_limit_is_not_widened(
        nickname_y, expected):
    # Band means 278.5 and 377.5 give the exact center 328.
    assert foster.selected_friend(
        rectangle(blank()), [("owner", 401, nickname_y)]
    ) == expected


@pytest.mark.parametrize("hsv", [
    (110, 200, 200), (163, 200, 200), (135, 100, 200), (135, 200, 110),
])
def test_original_hsv_limits_are_not_relaxed(hsv):
    frame = rectangle(blank(), ink=colour(hsv))
    # Leave quantization margin and check the final BGR fixture, not the input HSV.
    round_trip_hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    assert not np.any(cv2.inRange(
        round_trip_hsv, (116, 105, 115), (157, 255, 255)
    )), f"negative fixture entered original HSV limits after BGR quantization: {hsv}"
    assert foster.selected_friend(frame, [("owner", 401, 344)]) is None


@pytest.mark.parametrize("edge_y,nickname_y,wall_top,wall_bottom", [
    (220, 175, 164, 216),
    (520, 575, 532, 603),
])
def test_existing_top_and_bottom_clipping_paths_do_not_use_fallback(
        monkeypatch, edge_y, nickname_y, wall_top, wall_bottom):
    frame = blank()
    horizontal(frame, edge_y)
    frame[wall_top:wall_bottom, 210:218] = colour()
    # No right wall: the original clipping path only requires its original
    # left-wall proof. The new complete-rectangle fallback must not run.
    monkeypatch.setattr(foster, "_selected_friend_occluded_border", forbidden)
    assert foster.selected_friend(frame, [("clipped", 390, nickname_y)]) == "clipped"


@pytest.mark.parametrize("edge_y,nickname_y", [(220, 175), (520, 575)])
def test_identified_clipping_with_failed_wall_is_not_rescued(
        monkeypatch, edge_y, nickname_y):
    frame = blank()
    horizontal(frame, edge_y)
    monkeypatch.setattr(foster, "_selected_friend_occluded_border", forbidden)
    assert foster.selected_friend(frame, [("clipped", 390, nickname_y)]) is None


def test_lone_interior_edge_remains_insufficient():
    frame = blank()
    horizontal(frame, 373)
    frame[280:373, 210:218] = colour()
    frame[280:373, 610:618] = colour()
    assert foster.selected_friend(frame, [("owner", 401, 344)]) is None


@pytest.mark.parametrize("frame", [None, np.zeros((1080, 1920, 3), dtype=np.uint8)])
def test_non_native_geometry_remains_rejected(frame):
    assert foster.selected_friend(frame, [("owner", 401, 344)]) is None
