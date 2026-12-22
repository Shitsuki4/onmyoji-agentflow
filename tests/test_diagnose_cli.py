"""Offline CLI diagnostics using synthetic screenshots and local workflows."""

import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from onmyoji_agentflow import cli
from onmyoji_agentflow.vision.ocr import OcrUnavailable
from onmyoji_agentflow.workflow.engine import Runner
from onmyoji_agentflow.workflow.schema import Workflow


@pytest.fixture
def diagnose_env(tmp_path, monkeypatch):
    workflow = Workflow({
        "format": 1, "name": "demo",
        "params": {
            "limit": {"default": 2, "min": 1, "max": 9},
            "enabled": {"default": True},
            "label": {"default": "庭院"},
        },
        "vars": {"runs": 0},
        "states": [{
            "id": "ready",
            "when": {"all": [
                {"expr": "runs == 0 and limit == 2 and enabled"},
                {"colors": [[5, 5, "#123456"]]},
            ]},
            "do": [{"click": [10, 10, 20, 20]}, {"inc": "runs"}],
        }],
    })
    image = np.zeros((32, 48, 3), np.uint8)
    image[5, 5] = (0x56, 0x34, 0x12)
    image_path = tmp_path / "正常庭院.png"
    cv2.imencode(".png", image)[1].tofile(str(image_path))
    calls = []

    def load(name):
        calls.append(("load", name))
        return workflow

    def controller(instance, observe=False):
        calls.append(("controller", instance, observe))
        return SimpleNamespace(screenshot=lambda: image.copy())

    app = SimpleNamespace(supervisor=SimpleNamespace(load=load), controller=controller)
    monkeypatch.setattr(cli, "_app", lambda args: app)

    def forbid_input(*args, **kwargs):
        pytest.fail("diagnose must not execute a workflow or send device input")

    monkeypatch.setattr(Runner, "_do", forbid_input)
    monkeypatch.setattr(Runner, "run", forbid_input)
    return SimpleNamespace(workflow=workflow, image=image, image_path=image_path, calls=calls)


def diagnose(env, *options):
    # An explicit instance avoids touching the caller's default configuration.
    return cli.main(["diagnose", "demo", "--instance", "main",
                     "--image", str(env.image_path), *options])


def test_parser_supports_json_and_repeatable_params():
    args = cli.build_parser().parse_args([
        "diagnose", "home", "--image", "frame.png", "--json",
        "--param", "max_runs=5", "-p", "enabled=false",
    ])
    assert args.json is True
    assert args.param == ["max_runs=5", "enabled=false"]


def test_text_success_preserves_state_listing_and_never_uses_device(diagnose_env, capsys):
    assert diagnose(diagnose_env) == 0
    captured = capsys.readouterr()
    assert "[✓] ready" in captured.out
    assert not captured.err
    assert diagnose_env.calls == [("load", "demo")]
    assert diagnose_env.workflow.raw["vars"] == {"runs": 0}


def test_json_success_has_stable_fields_and_initialized_defaults(diagnose_env, capsys):
    assert diagnose(diagnose_env, "--json") == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert set(result) == {"workflow", "image_size", "params", "first_match", "states"}
    assert result["workflow"] == "demo"
    assert result["image_size"] == [48, 32]
    assert result["params"] == {"limit": 2, "enabled": True, "label": "庭院"}
    assert result["states"][0]["match"] is True
    assert not captured.err


@pytest.mark.parametrize("json_output", [False, True])
def test_no_match_returns_one(diagnose_env, capsys, json_output):
    diagnose_env.workflow.raw["states"][0]["when"] = {"expr": "False"}
    assert diagnose(diagnose_env, *(["--json"] if json_output else [])) == 1
    captured = capsys.readouterr()
    if json_output:
        result = json.loads(captured.out)
        assert result["first_match"] is None
        assert not result["states"][0]["match"]
        assert not captured.err
    else:
        assert "[ ] ready" in captured.out
        assert "没有匹配" in captured.err


@pytest.mark.parametrize("contents", [b"", b"this is not an image"])
@pytest.mark.parametrize("json_output", [False, True])
def test_invalid_image_returns_two_without_traceback(diagnose_env, capsys, contents, json_output):
    diagnose_env.image_path.write_bytes(contents)
    assert diagnose(diagnose_env, *(["--json"] if json_output else [])) == 2
    captured = capsys.readouterr()
    assert "Traceback" not in captured.out + captured.err
    if json_output:
        result = json.loads(captured.out)
        assert result["image_size"] is None
        assert result["states"] == []
        assert "图片" in result["error"]
        assert not captured.err
    else:
        assert "图片" in captured.err


def test_missing_image_is_a_json_error(diagnose_env, capsys):
    diagnose_env.image_path.unlink()
    assert diagnose(diagnose_env, "--json") == 2
    result = json.loads(capsys.readouterr().out)
    assert str(diagnose_env.image_path) in result["error"]
    assert result["first_match"] is None
    assert result["states"] == []


def test_decoder_exception_returns_two(diagnose_env, monkeypatch, capsys):
    def fail_decode(*args):
        raise cv2.error("invalid image buffer")

    monkeypatch.setattr(cv2, "imdecode", fail_decode)
    assert diagnose(diagnose_env, "--json") == 2
    assert "无法解码" in json.loads(capsys.readouterr().out)["error"]


@pytest.mark.parametrize("json_output", [False, True])
@pytest.mark.parametrize("error", [OcrUnavailable("未安装 OCR"), RuntimeError("recognition failed")])
def test_recognition_row_error_overrides_a_match(diagnose_env, monkeypatch, capsys, error, json_output):
    diagnose_env.workflow.raw["states"].append({
        "id": "ocr_state", "when": {"text": "庭院"}, "do": [],
    })

    def fail_ocr(*args, **kwargs):
        raise error

    monkeypatch.setattr("onmyoji_agentflow.vision.ocr.read_boxes", fail_ocr)
    assert diagnose(diagnose_env, *(["--json"] if json_output else [])) == 2
    captured = capsys.readouterr()
    if json_output:
        result = json.loads(captured.out)
        assert result["states"][0]["match"] is True
        assert result["states"][1]["error"] == str(error)
        assert not captured.err
    else:
        assert "[✓] ready" in captured.out
        assert str(error) in captured.out
        assert "识别错误" in captured.err


def test_recognition_error_without_matches_returns_two(diagnose_env, monkeypatch, capsys):
    diagnose_env.workflow.raw["states"][0]["when"] = {"text": "庭院"}

    def fail_ocr(*args, **kwargs):
        raise OcrUnavailable("未安装 OCR")

    monkeypatch.setattr("onmyoji_agentflow.vision.ocr.read_boxes", fail_ocr)
    assert diagnose(diagnose_env, "--json") == 2
    assert json.loads(capsys.readouterr().out)["states"][0]["match"] is False


def test_unhandled_recognition_exception_is_json_error(diagnose_env, monkeypatch, capsys):
    def fail_diagnose(self, image):
        raise RuntimeError("image recognition backend failed")

    monkeypatch.setattr(Runner, "diagnose_frame", fail_diagnose)
    assert diagnose(diagnose_env, "--json") == 2
    result = json.loads(capsys.readouterr().out)
    assert result["image_size"] == [48, 32]
    assert result["error"] == "image recognition backend failed"


def test_params_change_matching_with_runner_initialized_vars(diagnose_env, capsys):
    diagnose_env.workflow.raw["vars"]["runs"] = 3
    diagnose_env.workflow.raw["states"][0]["when"] = {
        "expr": "runs == 3 and elapsed_ms == 0 and limit == 4 and not enabled and label == '外出=控制'",
    }
    assert diagnose(diagnose_env, "--json", "--param", "limit=4",
                    "--param", "enabled=false", "--param", "label=外出=控制") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["params"] == {"limit": 4, "enabled": False, "label": "外出=控制"}
    assert result["states"][0]["match"] is True


@pytest.mark.parametrize("param", ["limit", "=4", "limit=zero", "limit=0", "unknown=4"])
def test_bad_params_are_json_errors(diagnose_env, capsys, param):
    assert diagnose(diagnose_env, "--json", "--param", param) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["error"]
    assert result["states"] == []


@pytest.fixture
def evidence_rows(monkeypatch):
    rows = [
        {"id": "shadowed", "match": True, "selected": False, "shadowed": True,
         "eligible": True, "found": [12, 16], "found_box": [12, 16, 4, 4],
         "click_targets": [{"action_index": 0, "kind": "click",
                            "rect": [10, 12, 14, 20], "in_bounds": True}],
         "action_preview": [{"action_index": 0, "kind": "click", "rects": [[10, 12, 14, 20]]}]},
        {"id": "selected", "match": True, "selected": True, "shadowed": False,
         "eligible": True, "found": [30, 18], "found_box": [30, 18, 4, 4],
         "click_targets": [{"action_index": 0, "kind": "click",
                            "rect": [28, 16, 32, 20], "in_bounds": True}],
         "action_preview": [{"action_index": 0, "kind": "click", "rects": [[28, 16, 32, 20]]}]},
        {"id": "blocker:missing_profile", "match": True, "selected": False},
    ]
    monkeypatch.setattr(Runner, "diagnose_frame", lambda self, image: rows)
    return rows


def test_json_preserves_engine_evidence_and_selected_order(diagnose_env, evidence_rows, capsys):
    assert diagnose(diagnose_env, "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["first_match"] == "selected"
    assert result["states"] == evidence_rows


def test_text_displays_engine_selection_and_click_targets(diagnose_env, evidence_rows, capsys):
    assert diagnose(diagnose_env) == 0
    output = capsys.readouterr().out
    assert output.index("[✓] shadowed") < output.index("[✓] selected")
    assert "first_match=selected" in output
    assert "click_targets=" + json.dumps(evidence_rows[1]["click_targets"]) in output
    assert "eligible=true" in output
    assert "found=[30, 18]" in output
    assert "found_box=[30, 18, 4, 4]" in output
    assert "action_preview=" in output


def test_real_engine_selection_and_click_evidence(diagnose_env, capsys):
    diagnose_env.workflow.raw["states"].append({
        "id": "alternative", "when": {"expr": "True"},
        "do": [{"click": [22, 10, 28, 16]}],
    })
    assert diagnose(diagnose_env, "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["first_match"] == "ready"
    assert [row["id"] for row in result["states"]] == ["ready", "alternative"]
    selected, shadowed = result["states"]
    assert selected["selected"] is True
    assert selected["shadowed"] is False
    assert selected["eligible"] is True
    assert selected["found"] is None
    assert selected["found_box"] is None
    assert selected["click_targets"] == [{
        "action_index": 0, "kind": "click", "rect": [10, 10, 20, 20], "in_bounds": True,
    }]
    assert selected["action_preview"][0] == {
        "action_index": 0, "kind": "click", "rects": [[10, 10, 20, 20]],
    }
    assert shadowed["selected"] is False
    assert shadowed["shadowed"] is True
    assert shadowed["click_targets"][0]["rect"] == [22, 10, 28, 16]
    assert diagnose_env.workflow.raw["vars"] == {"runs": 0}
    assert diagnose_env.calls == [("load", "demo")]


@pytest.mark.parametrize("json_output", [False, True])
@pytest.mark.parametrize("shadowed", [False, True])
def test_real_engine_action_preview_error_returns_two(diagnose_env, capsys, json_output, shadowed):
    if shadowed:
        diagnose_env.workflow.raw["states"].append({
            "id": "invalid_click", "when": {"expr": "True"}, "do": [{"click_found": True}],
        })
    else:
        diagnose_env.workflow.raw["states"][0]["do"] = [{"click_found": True}]
    assert diagnose(diagnose_env, *(["--json"] if json_output else [])) == 2
    captured = capsys.readouterr()
    if json_output:
        result = json.loads(captured.out)
        assert result["first_match"] == "ready"
        row = result["states"][-1]
        assert row["match"] is True
        assert row["selected"] is not shadowed
        assert row["shadowed"] is shadowed
        assert "error" not in row
        assert row["action_preview"][0]["error"]
        assert row["click_targets"] == []
        assert not captured.err
    else:
        assert "click_found" in captured.out
        assert "action_preview=" in captured.out
        assert "动作预览错误" in captured.err
    assert diagnose_env.calls == [("load", "demo")]


@pytest.mark.parametrize("preview_error,expected", [(None, 0), ("", 2), ("missing target", 2)])
def test_action_preview_error_field_handling(diagnose_env, monkeypatch, capsys, preview_error, expected):
    rows = [{
        "id": "ready", "match": True, "selected": True, "error": None,
        "action_preview": [{"action_index": 0, "kind": "click", "error": preview_error}],
    }]
    monkeypatch.setattr(Runner, "diagnose_frame", lambda self, image: rows)
    assert diagnose(diagnose_env, "--json") == expected
    result = json.loads(capsys.readouterr().out)
    assert result["first_match"] == "ready"
    assert result["states"] == rows


def test_no_selection_evidence_is_not_inferred_from_match(diagnose_env, monkeypatch, capsys):
    rows = [{"id": "candidate", "match": True}]
    monkeypatch.setattr(Runner, "diagnose_frame", lambda self, image: rows)
    assert diagnose(diagnose_env, "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["first_match"] is None
    assert result["states"] == rows


def test_live_diagnose_requests_observation_only(diagnose_env, capsys):
    assert cli.main(["diagnose", "demo", "--instance", "main", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["image_size"] == [48, 32]
    assert diagnose_env.calls == [("load", "demo"), ("controller", "main", True)]
