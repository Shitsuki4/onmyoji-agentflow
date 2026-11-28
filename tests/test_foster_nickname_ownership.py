from onmyoji_agentflow.foster import FosterSelector, read_foster_friend_rows, selected_friend
from helpers import blank


FULL_ROI = (200, 145, 430, 460)
NICKNAME_ROI = (318, 145, 212, 460)


def _reader(full, nickname):
    def read(_image, region):
        return list(full if tuple(region) == FULL_ROI else nickname)
    return read


def _paint_two_row_highlight(image):
    image[169:173, 320:600] = (255, 10, 140)
    image[270:274, 320:600] = (255, 10, 140)
    return image


def test_numeric_nickname_survives_while_same_row_thumbnail_number_is_rejected():
    full = [("9999", 410, 221), ("9999", 569, 221)]
    nickname = [("9999", 410, 221), ("9999", 569, 221)]
    rows = read_foster_friend_rows(blank(), _reader(full, nickname))

    assert rows == [("9999", 410, 221)]
    assert selected_friend(_paint_two_row_highlight(blank()), rows) == "9999"
    assert selected_friend(_paint_two_row_highlight(blank()), full) is None


def test_duplicate_nicknames_remain_visible_and_block_highlight_selection():
    full = [("重复昵称", 400, 221), ("重复昵称", 402, 328)]
    nickname = [("重复昵称", 400, 222), ("重复昵称", 402, 327)]
    rows = read_foster_friend_rows(blank(), _reader(full, nickname))
    selector = FosterSelector(require_highlight=True)
    selector.phase = "scan"

    assert rows == full
    step = selector.step(rows, [], blank(), active_region=0)
    assert step["stop"]["result"] == "blocked"
    assert "重复昵称" in step["stop"]["reason"]


def test_fullwidth_punctuation_variant_is_corroborated_without_rewriting_source_text():
    full = [("Synthetic:Name", 405, 221)]
    nickname = [("Synthetic：Name", 405, 221)]

    rows = read_foster_friend_rows(blank(), _reader(full, nickname))

    assert rows == full


def test_width_normalized_duplicate_nicknames_are_still_rejected():
    full = [("Synthetic:Name", 405, 221), ("Synthetic：Name", 405, 328)]
    nickname = list(full)
    rows = read_foster_friend_rows(blank(), _reader(full, nickname))
    selector = FosterSelector(require_highlight=True)
    selector.phase = "scan"

    assert rows == full
    step = selector.step(rows, [], blank(), active_region=0)
    assert step["stop"]["result"] == "blocked"
    assert "重复昵称" in step["stop"]["reason"]


def test_real_punctuation_difference_between_ocr_passes_stays_blocking():
    full = [("Synthetic:Name", 405, 221)]
    nickname = [("Synthetic;Name", 405, 221)]
    rows = read_foster_friend_rows(blank(), _reader(full, nickname))
    selector = FosterSelector(require_highlight=True)
    selector.phase = "scan"

    assert full[0] in rows
    assert nickname[0] not in rows
    step = selector.step(rows, [], blank(), active_region=0)
    assert step["stop"]["result"] == "blocked"
    assert "click" not in step


def test_crossing_or_truncated_long_nickname_is_not_adopted_or_silenced():
    full = [("非常长的昵称跨过归属边界", 522, 221)]
    nickname = [("非常长的昵称跨过归属边", 518, 221)]
    rows = read_foster_friend_rows(blank(), _reader(full, nickname))
    selector = FosterSelector(require_highlight=True)
    selector.phase = "scan"

    assert full[0] in rows  # Original full-pass evidence remains intact.
    assert not any(row == nickname[0] for row in rows)
    step = selector.step(rows, [], blank(), active_region=0)
    assert step["stop"]["result"] == "blocked"
    assert "click" not in step


def test_complete_long_nickname_inside_owner_column_is_preserved_verbatim():
    complete_name = "一二三四五六七八九十甲乙丙丁"
    full = [(complete_name, 430, 328)]
    nickname = [(complete_name, 430, 328)]

    rows = read_foster_friend_rows(blank(), _reader(full, nickname))

    assert rows == full


def test_unmatched_owner_roi_name_is_reported_as_unresolved_not_used_as_identity():
    full = [("完整昵称", 400, 221)]
    nickname = [("截断昵称", 400, 221)]
    rows = read_foster_friend_rows(blank(), _reader(full, nickname))

    selector = FosterSelector(require_highlight=True)
    selector.phase = "scan"
    assert full[0] in rows
    assert not any(row == nickname[0] for row in rows)
    step = selector.step(rows, [], blank(), active_region=0)
    assert step["stop"]["result"] == "blocked"
    assert "click" not in step


def test_unowned_center_in_thumbnail_gap_blocks_before_any_selection_input():
    full = [("跨边界昵称", 536, 221)]
    rows = read_foster_friend_rows(blank(), _reader(full, []))
    selector = FosterSelector(require_highlight=True)

    step = selector.step(rows, [], blank(), active_region=0)
    assert step["stop"]["result"] == "blocked"
    assert "click" not in step


def _paint_label_pixels(image, y, left, color):
    for offset in (0, 7, 14, 21, 28, 35):
        image[y:y + 13, left + offset:left + offset + 3] = color
    return image


def test_same_region_colored_titles_are_removed_only_with_unique_nickname_owner():
    image = blank()
    _paint_label_pixels(image, 184, 478, (0, 180, 255))  # Existing recent-foster badge.
    _paint_label_pixels(image, 310, 340, (180, 30, 180))  # The colored [魂王] label.
    full = [
        ("最近寄养", 515, 192),
        ("合成好友甲", 428, 221),
        ("[魂王]", 365, 316),
        ("合成好友乙", 401, 344),
        ("合成好友丙", 365, 435),
    ]
    observed_views = []

    def read(view, region):
        observed_views.append((view, tuple(region)))
        assert view is image
        if tuple(region) == FULL_ROI:
            return list(full)
        assert tuple(region) == NICKNAME_ROI
        return [("最近寄", 502, 192), *full[1:]]

    rows = read_foster_friend_rows(image, read)

    assert tuple(image[310, 340]) == (180, 30, 180)
    assert [view for view, _region in observed_views] == [image, image]
    assert [region for _view, region in observed_views] == [FULL_ROI, NICKNAME_ROI]
    assert set(rows) == {full[0], full[1], full[3], full[4]}
    selector = FosterSelector(require_highlight=True)
    selector.phase = "scan"
    step = selector.step(rows, [], blank(), active_region=0)
    assert step.get("click") == [340, 211, 510, 231]
    assert selector.pending == "合成好友甲"
    selected = blank()
    selected[280:284, 320:600] = (255, 10, 140)
    selected[373:377, 320:600] = (255, 10, 140)
    assert selected_friend(selected, [full[1], full[3], full[4]]) == "合成好友乙"


def test_complete_recent_badge_agreement_in_both_rois_has_one_geometric_owner():
    badge = ("最近寄养", 515, 192)
    rows = read_foster_friend_rows(blank(), _reader([badge], [badge]))

    assert rows == [badge]


def test_recent_badge_prefix_is_not_removed_without_exact_geometric_anchor():
    complete_name = "最近寄养玩家"
    full = [(complete_name, 420, 328)]
    nickname = [full[0]]

    rows = read_foster_friend_rows(blank(), _reader(full, nickname))

    assert rows == full


def test_badge_fragment_at_wrong_geometry_stays_unresolved_and_blocks():
    badge = ("最近寄养", 515, 192)
    full = [badge]
    nickname = [("最近寄", 480, 192)]
    rows = read_foster_friend_rows(blank(), _reader(full, nickname))
    selector = FosterSelector(require_highlight=True)
    selector.phase = "scan"

    assert badge in rows
    step = selector.step(rows, [], blank(), active_region=0)
    assert step["stop"]["result"] == "blocked"
    assert "click" not in step


def test_badge_fragment_with_nickname_line_collision_stays_blocking():
    full = [("最近寄养", 515, 192), ("AmeName", 400, 192)]
    nickname = [("最近寄", 502, 192), ("AmeName", 400, 192)]
    rows = read_foster_friend_rows(blank(), _reader(full, nickname))
    selector = FosterSelector(require_highlight=True)
    selector.phase = "scan"

    assert full[1] in rows
    step = selector.step(rows, [], blank(), active_region=0)
    assert step["stop"]["result"] == "blocked"
    assert "click" not in step


def test_colored_text_without_unique_nickname_owner_remains_blocking_evidence():
    image = blank()
    _paint_label_pixels(image, 310, 340, (180, 30, 180))
    full = [("可见彩色文字", 365, 316)]
    rows = read_foster_friend_rows(image, _reader(full, []))
    selector = FosterSelector(require_highlight=True)
    selector.phase = "scan"

    assert full[0] in rows
    step = selector.step(rows, [], blank(), active_region=0)
    assert step["stop"]["result"] == "blocked"
    assert "click" not in step


def test_clipped_highlight_still_requires_the_continuous_edge_wall():
    image = blank()
    rows = [("最后一行", 398, 562)]
    image[504:512, 320:600] = (255, 10, 140)
    assert selected_friend(image, rows) is None

    image[504:604, 209:215] = (255, 10, 140)
    assert selected_friend(image, rows) == "最后一行"
    assert selected_friend(image, [*rows, ("图标数字", 569, 565)]) is None


def test_cross_region_still_masks_colored_labels_before_both_ocr_passes():
    image = blank()
    image[220, 400] = (0, 0, 255)
    seen = []

    def read(masked, region):
        seen.append((masked, tuple(region)))
        assert masked is not image
        assert tuple(masked[220, 400]) == (255, 255, 255)
        boxes = [("跨区昵称", 400, 328), ("99999", 573, 351), ("60", 241, 197)]
        return boxes

    rows = read_foster_friend_rows(image, read, cross_region=True)

    assert [region for _masked, region in seen] == [FULL_ROI, NICKNAME_ROI]
    assert rows == [("跨区昵称", 400, 328)]
    assert tuple(image[220, 400]) == (0, 0, 255)


def test_corroboration_requires_geometric_same_row_association():
    full = [("好友甲", 400, 221)]
    nickname = [("好友甲", 400, 245)]
    rows = read_foster_friend_rows(blank(), _reader(full, nickname))

    selector = FosterSelector(require_highlight=True)
    selector.phase = "scan"
    assert full[0] in rows
    step = selector.step(rows, [], blank(), active_region=0)
    assert step["stop"]["result"] == "blocked"
    assert "click" not in step
