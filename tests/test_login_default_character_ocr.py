"""Synthetic model detections and ReplayDevice, not live role/account evidence.

Native OCR cases replace only the backend; separately named reader-injection
controls exercise Runner validation. Full filtering/geometry, schema, fresh
recheck and Controller dispatch are native. No upstream module is imported
or executed and no OCR model needs to be installed.
"""
import numpy as np
import pytest

from helpers import FakeClock, blank
from onmyoji_agentflow.device.base import Controller
from onmyoji_agentflow.device.replay import ReplayDevice
from onmyoji_agentflow.errors import WorkflowError
from onmyoji_agentflow.vision import ocr
from onmyoji_agentflow.workflow.engine import Runner
from onmyoji_agentflow.workflow.schema import load_workflow


ROLE_ROI = [110, 120, 350, 600]


def detection(x, y, width, height, text, score=.9):
    return [[[x, y], [x + width, y], [x + width, y + height], [x, y + height]], text, score]


def condition(**fields):
    return {"ocr_full": {"region": list(ROLE_ROI), "keyword": "", "empty_keyword": "source", **fields}}


def workflow(cond, *, fixed_click=False, **extra):
    # A negation control uses a legal fixed target so a false/absence bug
    # actually permits input, rather than failing later for lack of a found box.
    click = {"click": [10, 10, 20, 20]} if fixed_click else {"click_found": True, "use_match_size": True}
    return load_workflow({"format": 1, "name": "synthetic-source-empty-ocr", "states": [
        {"id": "hit", "when": cond, "do": [
            {**click, "recheck": True, "delay": 0},
            {"stop": "done"},
        ]},
    ], **extra})


@pytest.fixture
def model(monkeypatch):
    def install(rows):
        calls = []

        def detect(image, **options):
            calls.append((image.copy(), options))
            return rows, None

        monkeypatch.setattr(ocr, "_get_single_engine", lambda: detect)
        return calls

    return install


@pytest.mark.parametrize("reverse", [False, True])
def test_source_empty_selects_all_eligible_boxes_and_keeps_xywh_merge_quirk(model, reverse):
    rows = [detection(70, 10, 30, 18, "角色甲"),
            detection(20, 85, 145, 35, "角色乙", .6),
            detection(110, 180, 60, 70, "", .8),
            detection(1, 0, 300, 100, "低分", .599999)]
    calls = model(rows[::-1] if reverse else rows)
    frame = blank(9)
    frame[120:720, 110:460] = 37
    area = ocr.read_full(frame, ROLE_ROI, "", empty_keyword="source")
    # x/y/width/height come from different eligible boxes. Neither the first
    # sorted row nor their outer union has these dimensions. Even empty text
    # participates in source filter('', exact=False); the low score does not.
    assert area == (130, 130, 145, 70)
    assert isinstance(area, ocr.FullOcrArea) and area.keyword_complete is False
    [(padded, options)] = calls
    assert options == {"use_det": True, "use_cls": False, "use_rec": True}
    assert padded.shape == (608, 608, 3)
    assert np.all(padded[:600, :350] == 37)
    assert not padded[600:].any() and not padded[:, 350:].any()


@pytest.mark.parametrize("rows,expected", [
    ([], (0, 0, 0, 0)),
    ([detection(20, 30, 40, 25, "角色", .599999)], (0, 0, 0, 0)),
    ([detection(20, 30, 40, 25, "角色", .6)], (130, 150, 40, 25)),
])
def test_source_empty_absence_and_single_box_use_source_score_boundary(model, rows, expected):
    model(rows)
    area = ocr.read_full(blank(), ROLE_ROI, "", empty_keyword="source")
    assert area == expected and area.keyword_complete is False


@pytest.mark.parametrize("options", [
    {}, {"empty_keyword": True}, {"empty_keyword": "first"},
    {"empty_keyword": "source", "selection": "first_contains"},
    {"empty_keyword": "source", "selection": "unique_contains"},
    {"empty_keyword": "source", "selection": "unique_equals"},
])
def test_read_full_empty_policy_is_explicit_and_cannot_become_first_or_unique_selection(model, options):
    calls = model([detection(20, 30, 40, 25, "角色")])
    with pytest.raises(ValueError, match="ocr_full"):
        ocr.read_full(blank(), ROLE_ROI, "", **options)
    assert not calls


@pytest.mark.parametrize("fields", [
    {"empty_keyword": None}, {"empty_keyword": True}, {"empty_keyword": "first"},
    {"selection": "first_contains"}, {"selection": "unique_contains"},
    {"selection": "unique_equals"}, {"evidence": "complete_keyword"},
    {"evidence": "partial_keyword"},
])
def test_schema_rejects_invalid_or_conflated_source_empty_policy(fields):
    with pytest.raises(WorkflowError, match="ocr_full"):
        workflow(condition(**fields))


@pytest.mark.parametrize("key,text_key", [("ocr_full", "keyword"), ("ocr_single", "equals")])
def test_schema_still_rejects_literal_empty_keywords_without_full_opt_in(key, text_key):
    with pytest.raises(WorkflowError, match=key):
        workflow({key: {"region": list(ROLE_ROI), text_key: ""}})
    if key == "ocr_single":
        with pytest.raises(WorkflowError, match=key):
            workflow({key: {"region": list(ROLE_ROI), text_key: "", "empty_keyword": "source"}})


def test_explicit_dynamic_empty_policy_is_forwarded_and_cached_without_weakening_other_bindings(model):
    calls = model([detection(70, 10, 30, 18, "角色"), detection(20, 85, 145, 35, "其他")])
    spec = {"region": list(ROLE_ROI), "keyword_var": "character"}
    approved = {"ocr_full": {**spec, "empty_keyword": "source"}}
    wf = workflow(approved, params={"character": {"default": ""}})
    runner = Runner(wf, Controller(ReplayDevice([blank()]), sleep=lambda _: None))
    frame = blank()
    assert runner._match(approved, frame) and runner._match(approved, frame)
    assert runner._found_box == (130, 130, 145, 35) and len(calls) == 1
    with pytest.raises(WorkflowError, match="nonempty string"):
        runner._match({"ocr_full": spec}, frame)
    assert len(calls) == 1  # Cached explicit acceptance cannot bypass the binding check.
    runner.params["character"] = "角色"
    assert runner._match(approved, frame)
    assert runner._found_box == (180, 130, 30, 18) and len(calls) == 2


@pytest.mark.parametrize("value", [None, 1, False, ["角色"]])
def test_explicit_empty_policy_does_not_allow_nonstring_dynamic_values_or_negated_input(value):
    cond = {"ocr_full": {"region": list(ROLE_ROI), "keyword_var": "character", "empty_keyword": "source"}}
    wf = workflow({"not": cond}, vars={"character": value})
    device = ReplayDevice([blank()])
    ctl = Controller(device, sleep=lambda _: None)
    result = Runner(wf, ctl, clock=FakeClock(),
                    full_ocr_reader=lambda *_args, **_kwargs: pytest.fail("binding must fail before OCR")).run()
    assert result.status == "failed" and result.failure_kind == "workflow_error"
    assert result.actions == 0 and not device.inputs and not ctl.ops


@pytest.mark.parametrize("bad", [
    detection(-111, 10, 30, 20, "负坐标"),
    detection(0, 590, 30, 30, "越界"),
    detection(20, 30, 0, 25, "零宽"),
    detection(float("nan"), 30, 40, 25, "非有限"),
    detection(20, 30, 40, 25, "置信度非法", True),
])
@pytest.mark.parametrize("negated", [False, True])
def test_source_empty_malformed_geometry_is_not_absence_or_permission_to_click(model, bad, negated):
    model([bad])
    cond = condition()
    wf = workflow({"not": cond} if negated else cond)
    device = ReplayDevice([blank()])
    ctl = Controller(device, sleep=lambda _: None)
    result = Runner(wf, ctl, clock=FakeClock()).run()
    assert result.status == "failed" and result.failure_kind == "workflow_error"
    assert result.actions == 0 and not device.inputs and not ctl.ops


@pytest.mark.parametrize("rows", [
    [detection(400, 30, 20, 25, "右侧填充")],
    [detection(-1, 30, 20, 25, "ROI左侧")],
    [detection(340, 30, 20, 25, "跨越右边界")],
    [detection(20, -1, 40, 25, "ROI上侧")],
    [detection(20, 10, 145, 70, "正常"), detection(400, 30, 20, 25, "隐藏位置")],
    [detection(20, 10, 145, 70, "正常"), detection(60, 30, 0, 25, "隐藏零宽")],
    [detection(20, 10, 145, 70, "正常"), detection(60, 30, -10, 25, "隐藏负宽")],
    [detection(20, 10, 145, 70, "正常"), detection(60, 30, 20, 0, "隐藏零高")],
    [detection(20, 10, 145, 70, "正常"), detection(60, 30, 20, -10, "隐藏负高")],
    [[[[20, 30], [60, 30], [60, 55], [-1, 55]], "XYWH隐藏越界角点", .9]],
], ids=["right-padding", "left-minus-one", "cross-right", "top-minus-one", "mixed-padding",
        "mixed-zero-width", "mixed-negative-width", "mixed-zero-height", "mixed-negative-height", "corner"])
@pytest.mark.parametrize("negated", [False, True])
def test_source_empty_checks_each_selected_roi_box_before_merge_or_negation(model, rows, negated):
    model(rows)
    # A mismatch must not hide bad geometry as negative evidence. The fixed
    # target makes an erroneous False result under not dispatch a real replay tap.
    cond = condition(**({"box_equals": [130, 150, 1, 1]} if negated else {}))
    wf = workflow({"not": cond} if negated else cond, fixed_click=negated)
    device = ReplayDevice([blank()])
    ctl = Controller(device, sleep=lambda _: None)
    result = Runner(wf, ctl, clock=FakeClock()).run()
    assert result.status == "failed" and result.failure_kind == "workflow_error", result.summary()
    assert "WorkflowError" in result.reason
    assert result.actions == 0 and not device.inputs and not ctl.ops


def test_source_empty_roi_checks_ignore_filtered_boxes_and_accept_exact_roi_edges(model):
    model([detection(0, 0, 350, 600, "边界", .6),
           detection(400, 30, 20, 25, "低分填充", .599999),
           detection(60, 30, -10, 0, "低分非法尺寸", .599999)])
    assert ocr.read_full(blank(), ROLE_ROI, "", empty_keyword="source") == tuple(ROLE_ROI)


@pytest.mark.parametrize("area", [(510, 150, 20, 25), (109, 150, 20, 25),
                                 (450, 150, 20, 25), (130, 119, 20, 25)])
@pytest.mark.parametrize("typed", [False, True])
@pytest.mark.parametrize("negated", [False, True])
def test_runner_rejects_injected_outside_roi_empty_area_before_box_filter_or_negation(area, typed, negated):
    cond = condition(**({"box_equals": [130, 150, 1, 1]} if negated else {}))
    wf = workflow({"not": cond} if negated else cond, fixed_click=negated)
    device = ReplayDevice([blank()])
    ctl = Controller(device, sleep=lambda _: None)
    calls = []

    def injected(_image, region, keyword, score, **options):
        calls.append((region, keyword, score, options))
        return ocr.FullOcrArea(area, keyword_complete=False) if typed else list(area)

    result = Runner(wf, ctl, clock=FakeClock(), full_ocr_reader=injected).run()
    assert result.status == "failed" and result.failure_kind == "workflow_error", result.summary()
    assert "outside its source ROI" in result.reason
    assert calls == [(tuple(ROLE_ROI), "", .6, {"empty_keyword": "source"})]
    assert result.actions == 0 and not device.inputs and not ctl.ops


@pytest.mark.parametrize("typed", [False, True])
def test_injected_empty_area_leaving_roi_on_fresh_recheck_sends_zero_input(typed):
    before, fresh = blank(30), blank(31)
    device = ReplayDevice([before, fresh], advance_on_input=True)
    ctl = Controller(device, sleep=lambda _: None)
    calls, selected = [], []

    def injected(image, region, keyword, score, **options):
        key = int(image[0, 0, 0])
        calls.append((key, region, keyword, score, options))
        area = (130, 150, 20, 25) if key == 30 else (510, 150, 20, 25)
        return ocr.FullOcrArea(area, keyword_complete=False) if typed else list(area)

    def move_before_recheck(kind, data):
        if kind == "state":
            selected.append(data["state"])
            device.index = 1

    result = Runner(workflow(condition()), ctl, clock=FakeClock(), full_ocr_reader=injected,
                    on_event=move_before_recheck).run()
    assert result.status == "failed" and result.failure_kind == "workflow_error", result.summary()
    assert "outside its source ROI" in result.reason and selected == ["hit"]
    assert calls == [(key, tuple(ROLE_ROI), "", .6, {"empty_keyword": "source"}) for key in (30, 31)]
    assert result.actions == 0 and not device.inputs and not ctl.ops


@pytest.mark.parametrize("opted_in", [False, True])
def test_roi_ownership_guard_does_not_change_nonempty_source_keyword_behavior(model, opted_in):
    model([detection(400, 30, 20, 25, "角色")])
    options = {"empty_keyword": "source"} if opted_in else {}
    assert ocr.read_full(blank(), ROLE_ROI, "角色", **options) == (510, 150, 20, 25)
    cond = {"ocr_full": {"region": list(ROLE_ROI), "keyword": "角色", **options}}
    device = ReplayDevice([blank()])
    runner = Runner(workflow(cond), Controller(device, sleep=lambda _: None))
    assert runner._match(cond, blank()) and runner._found_box == (510, 150, 20, 25)
    assert not device.inputs


def test_nonempty_source_keyword_keeps_literal_matching_and_complete_or_partial_provenance(model):
    model([detection(70, 10, 30, 18, "角色[.*]"), detection(20, 85, 145, 35, "其他")])
    complete = ocr.read_full(blank(), ROLE_ROI, "角色[.*]")
    assert complete == (180, 130, 30, 18) and complete.keyword_complete is True
    partial = ocr.read_full(blank(), ROLE_ROI, "角色甲")
    assert partial == complete and partial.keyword_complete is False
    named = {"ocr_full": {"region": list(ROLE_ROI), "keyword": "角色甲", "evidence": "complete_keyword"}}
    device = ReplayDevice([blank()])
    ctl = Controller(device, sleep=lambda _: None)
    runner = Runner(workflow(named), ctl)
    assert not runner._match(named, blank())
    assert not device.inputs and not ctl.ops
