"""Tests for the lazy OAS native compiler registry."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from onmyoji_agentflow.convert import oas_native


def test_registry_maps_all_native_candidate_entry_points():
    assert len(oas_native.OAS_NATIVE_REGISTRY) == 54
    hunt = oas_native.OAS_NATIVE_REGISTRY["Hunt"]
    assert isinstance(hunt, oas_native.NativeConverter)
    assert hunt.function_name == "compile_hunt_candidate"
    assert hunt.module.endswith(".oas_boss_and_zones")
    assert hunt.workflow_name == "oas_hunt_natively_staged"
    assert oas_native.OAS_NATIVE_WORKFLOWS["GoryouRealm"] == "oas_goryou_realm_natively_staged"
    assert oas_native.OAS_NATIVE_WORKFLOWS["TalismanPass"] == "oas_talisman_pass_natively_staged"
    assert oas_native.OAS_NATIVE_WORKFLOWS["KekkaiUtilize"] == "oas_kekkai_utilize_occupied_staged"
    assert len(set(oas_native.OAS_NATIVE_WORKFLOWS.values())) == 54


@pytest.mark.parametrize("task_name", oas_native.OAS_NATIVE_REGISTRY)
def test_registry_names_match_actual_builder_names_without_loading_upstream(task_name):
    converter = oas_native.OAS_NATIVE_REGISTRY[task_name]
    module_path = Path(oas_native.__file__).with_name(converter.module.rsplit(".", 1)[-1] + ".py")
    module = ast.parse(module_path.read_text(encoding="utf-8-sig"))
    function = next(node for node in module.body
                    if isinstance(node, ast.FunctionDef) and node.name == converter.function_name)
    if task_name == "TrueOrochi":
        # This builder reuses an owning-project constant for schedule wakeups.
        from onmyoji_agentflow.workflow.oas_schedule import WAKE_WORKFLOWS
        assert converter.workflow_name == WAKE_WORKFLOWS[task_name]
    else:
        names = {node.value for node in ast.walk(function)
                 if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        assert converter.workflow_name in names


def test_native_converter_load_is_lazy(monkeypatch):
    calls = []
    expected = lambda *_args, **_kwargs: {"name": "oas_fake"}

    def fake_import(name):
        calls.append(name)
        return type("Module", (), {"compile_fake_candidate": expected})

    monkeypatch.setattr(oas_native.importlib, "import_module", fake_import)
    converter = oas_native.NativeConverter(
        "FakeTask", "fake.module", "compile_fake_candidate", "oas_fake"
    )
    assert calls == []
    assert converter.load() is expected
    assert calls == ["fake.module"]


def test_compile_native_candidates_normalizes_shapes_and_isolates_failures(monkeypatch):
    seen = []

    def packet(source_root, resource_dir, *, calibrations=None):
        seen.append((source_root, resource_dir, calibrations))
        return {
            "workflow": {"format": 1, "name": "oas_packet", "states": []},
            "complete": False,
            "source_obligations": ["live"],
        }

    def raw(_source_root, _resource_dir, *, calibrations=None):
        assert calibrations == {"threshold": 0.9}
        return {"workflow": {"format": 1, "name": "oas_raw", "states": []}, "complete": True}

    def yaml_text(_source_root, _resource_dir, *, calibrations=None):
        return {"workflow": "format: 1\nname: oas_text\nstates: []\n", "complete": True}

    def broken(_source_root, _resource_dir, *, calibrations=None):
        raise RuntimeError("simulated converter failure")

    monkeypatch.setattr(
        oas_native,
        "OAS_NATIVE_REGISTRY",
        {
            "PacketTask": oas_native.NativeConverter(
                "PacketTask", "unused.packet", "packet", "oas_packet"
            ),
            "RawTask": raw,
            "YamlTask": yaml_text,
            "BrokenTask": broken,
        },
    )
    monkeypatch.setattr(oas_native.NativeConverter, "load", lambda self: packet)

    files, report = oas_native.compile_native_candidates(
        "source", "resources", calibrations={"threshold": 0.9}
    )

    assert "oas_packet.yaml" not in files
    assert files["oas_raw.yaml"]["name"] == "oas_raw"
    assert files["oas_text.yaml"].startswith("format: 1")
    assert [item[0:2] for item in seen] == [("source", "resources")]
    assert report["total"] == 4
    assert report["succeeded"] == 2
    assert report["failed_count"] == 2
    assert set(report["converted"]) == {"RawTask", "YamlTask"}
    assert report["failed"][0]["task"] == "PacketTask"
    assert "complete" in report["failed"][0]["error"]
    assert "complete" in report["failed"][0]["error"]
    assert report["failed"][1]["task"] == "BrokenTask"
    assert report["failed"][1]["error_type"] == "RuntimeError"
    assert report["tasks"]["BrokenTask"]["status"] == "failed"


@pytest.mark.parametrize("result", [
    {"format": 1, "name": "oas_unattested", "states": []},
    {"workflow": {"format": 1, "name": "oas_unattested", "states": []}},
    {"workflow": {"format": 1, "name": "oas_unattested", "states": []}, "complete": False},
])
def test_native_converter_requires_explicit_complete_metadata(monkeypatch, result):
    monkeypatch.setattr(oas_native, "OAS_NATIVE_REGISTRY", {"Unattested": lambda *_args, **_kwargs: result})

    files, report = oas_native.compile_native_candidates("source", "resources")

    assert files == {}
    assert report["failed_count"] == 1
    assert report["tasks"]["Unattested"]["status"] == "failed"
    assert "complete: true" in report["failed"][0]["error"]


def test_task_selection_only_loads_requested_converters_and_deduplicates(monkeypatch):
    calls = []

    def converter(task):
        def compile_task(*_args, **_kwargs):
            calls.append(task)
            return {"workflow": {"name": f"oas_{task}", "states": []}, "complete": True}
        return compile_task

    monkeypatch.setattr(oas_native, "OAS_NATIVE_REGISTRY", {
        "Changed": converter("Changed"), "Unchanged": converter("Unchanged"),
    })
    files, report = oas_native.compile_native_candidates(
        "source", "resources", tasks=["Changed", "Missing", "Changed"],
    )
    assert calls == ["Changed"]
    assert list(files) == ["oas_Changed.yaml"]
    assert report["registered"] == 2
    assert report["total"] == 2
    assert report["succeeded"] == 1
    assert report["failed_count"] == 1
    assert report["failed"][0]["task"] == "Missing"
    files, report = oas_native.compile_native_candidates("source", "resources", tasks=[])
    assert files == {}
    assert report["total"] == report["succeeded"] == report["failed_count"] == 0
    assert calls == ["Changed"]
    oas_native.compile_native_candidates("source", "resources", tasks="Unchanged")
    assert calls == ["Changed", "Unchanged"]


def test_registry_name_mismatch_is_an_isolated_failure(monkeypatch):
    converter = oas_native.NativeConverter("Wrong", "unused", "unused", "oas_expected")
    monkeypatch.setattr(oas_native, "OAS_NATIVE_REGISTRY", {"Wrong": converter})
    monkeypatch.setattr(oas_native.NativeConverter, "load",
                        lambda self: lambda *_args, **_kwargs: {
                            "workflow": {"name": "oas_other", "states": []}, "complete": True})
    files, report = oas_native.compile_native_candidates("source", "resources")
    assert files == {}
    assert report["failed_count"] == 1
    assert "workflow name mismatch" in report["failed"][0]["error"]


@pytest.mark.parametrize("name", ["../escape", "folder/escape", "folder\\escape", ".."])
def test_workflow_filename_cannot_escape_destination(monkeypatch, name):
    monkeypatch.setattr(oas_native, "OAS_NATIVE_REGISTRY", {
        "Bad": lambda *_args, **_kwargs: {"name": name, "states": []},
    })
    files, report = oas_native.compile_native_candidates("source", "resources")
    assert files == {}
    assert report["failed_count"] == 1
