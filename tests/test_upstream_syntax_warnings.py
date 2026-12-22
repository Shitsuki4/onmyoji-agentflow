import warnings
from pathlib import Path

import pytest

from onmyoji_agentflow.convert.programs import _python_imports


def test_ast_parser_suppresses_syntax_warnings_from_upstream_literals(tmp_path):
    source = tmp_path / "module" / "example.py"
    source.parent.mkdir()
    source.write_text(
        '\"\"\"Example path C:\\Onmyoji\"\"\"\n'
        "message = 'registry HKEY_LOCAL_MACHINE\\SOFTWARE\\BlueStacks'\n",
        encoding="utf-8",
    )
    caught = []
    with warnings.catch_warnings(record=True) as observed:
        warnings.simplefilter("always")
        imports = list(_python_imports(tmp_path, source, source.read_text(encoding="utf-8")))
        caught = [item for item in observed if issubclass(item.category, SyntaxWarning)]

    assert imports == []
    assert caught == []


def test_ast_parser_keeps_real_syntax_errors_visible(tmp_path):
    source = tmp_path / "broken.py"
    source.write_text("def broken(:\n    pass\n", encoding="utf-8")

    with pytest.raises(SyntaxError):
        list(_python_imports(tmp_path, source, source.read_text(encoding="utf-8")))


def test_ast_parser_still_discovers_imports_and_dependency_edges(tmp_path):
    source = tmp_path / "tasks" / "Demo" / "script_task.py"
    dependency = tmp_path / "tasks" / "Component" / "Shared" / "worker.py"
    dependency.parent.mkdir(parents=True)
    source.parent.mkdir(parents=True)
    source.write_text("from tasks.Component.Shared.worker import run\n", encoding="utf-8")
    dependency.write_text("def run(): return None\n", encoding="utf-8")

    imports = list(_python_imports(tmp_path, source, source.read_text(encoding="utf-8")))

    assert imports == [dependency]
