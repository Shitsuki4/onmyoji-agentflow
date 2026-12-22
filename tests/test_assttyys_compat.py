from __future__ import annotations

from onmyoji_agentflow.convert.assttyys import _parse_literal_with_array_spreads, convert_func


def test_config_expands_only_local_array_spreads():
    source = "const choices: string[] = ['A', 'B'];"
    literal = "[{data: ['all', ...choices]}]"

    assert _parse_literal_with_array_spreads(literal, source) == [
        {"data": ["all", "A", "B"]}
    ]


def test_func_reports_unknown_refs_and_preserves_long_press_and_random_steps(tmp_path):
    source = """\
export class Func401 {
 id = 401;
 name = 'compat';
 operator: IFuncOperatorOrigin[] = [{
   desc: 'missing_color',
   oper: [[1, 1280, 720, 10, 20, 30, 40, 500, 25]],
   operStepRandom: [[[1, 1280, 720, 50, 60, 70, 80, 600, 35]]],
 }];
}
"""
    path = tmp_path / "401_compat.ts"
    path.write_text(source, encoding="utf-8")

    converted = convert_func(path, {})

    assert converted["unsupported"] == []
    assert converted["operators"][0]["unknown_ref"] == "missing_color"
    assert converted["operators"][0]["oper"][0]["press_ms"] == 25
    assert converted["operators"][0]["oper_step_random"][0][0]["press_ms"] == 35


def test_func_marks_malformed_operations_as_unsupported(tmp_path):
    source = """\
export class Func401 {
 id = 401;
 name = 'compat';
 operator: IFuncOperatorOrigin[] = [{desc: [1280, 720, []], oper: [[1, 2, 3]]}];
}
"""
    path = tmp_path / "401_malformed.ts"
    path.write_text(source, encoding="utf-8")

    converted = convert_func(path, {})

    assert converted["unsupported"]
    assert "malformed oper" in converted["unsupported"][0]
