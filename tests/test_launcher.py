"""Offline launcher checks using installation metadata and disposable runtimes."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from importlib import metadata
from pathlib import Path
from types import SimpleNamespace

import pytest

from onmyoji_agentflow import launcher


def write_distribution(site, project, *, version="1.0", editable=True, name="onmyoji-agentflow"):
    info = site / f"onmyoji_agentflow-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", encoding="utf-8")
    direct_url = info / "direct_url.json"
    direct_url.write_text(json.dumps({
        "url": project.as_uri(), "dir_info": {"editable": editable},
    }), encoding="utf-8")
    return SimpleNamespace(distribution=metadata.Distribution.at(info), info=info, url=direct_url)


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    root = tmp_path / "project space 庭院 #1"
    source = root / "src" / "onmyoji_agentflow" / "launcher.py"
    source.parent.mkdir(parents=True)
    source.touch()
    (root / "pyproject.toml").write_text("[project]\nname = 'onmyoji-agentflow'\n", encoding="utf-8")
    venv = root / ".venv"
    if os.name == "nt":
        python = venv / "Scripts" / "python.exe"
        site = venv / "Lib" / "site-packages"
    else:
        python = venv / "bin" / "python"
        site = venv / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
    python.parent.mkdir(parents=True)
    python.touch()
    (venv / "pyvenv.cfg").write_text("include-system-site-packages = false\n", encoding="utf-8")
    current = write_distribution(tmp_path / "global-site", root)
    target = write_distribution(site, root)
    monkeypatch.setattr(launcher, "__file__", str(source))
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "global-python"))
    monkeypatch.setattr(sys, "base_prefix", sys.prefix)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "global-python" / "python.exe"))
    monkeypatch.setattr(sys, "argv", ["oaf", "--help"])
    monkeypatch.delenv(launcher._REEXEC_ENV, raising=False)
    monkeypatch.setattr(metadata, "distribution", lambda name: current.distribution)
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", run)
    return SimpleNamespace(
        root=root, source=source, venv=venv, python=python, site=site,
        current=current, target=target, calls=calls,
    )


@pytest.mark.parametrize("argv", [[], ["--help"], ["diagnose", "home"]])
def test_explicit_arguments_do_not_even_inspect_installations(checkout, monkeypatch, argv):
    monkeypatch.setattr(metadata, "distribution", lambda *_: pytest.fail("inspected explicit API call"))
    assert launcher.maybe_use_project_runtime(argv) is None
    assert checkout.calls == []


@pytest.mark.parametrize("same_project", [True, False])
def test_an_existing_virtual_environment_keeps_its_interpreter(checkout, monkeypatch, same_project):
    monkeypatch.setattr(sys, "prefix", str(checkout.venv if same_project else checkout.root / "other-venv"))
    monkeypatch.setattr(metadata, "distribution", lambda *_: pytest.fail("inspected current venv"))
    assert launcher.maybe_use_project_runtime() is None
    assert checkout.calls == []


def test_same_interpreter_path_does_not_relaunch(checkout, monkeypatch):
    monkeypatch.setattr(sys, "executable", str(checkout.python))
    monkeypatch.setattr(metadata, "distribution", lambda *_: pytest.fail("inspected current interpreter"))
    assert launcher.maybe_use_project_runtime() is None
    assert checkout.calls == []


def test_recursion_guard_applies_even_if_child_prefix_is_incorrect(checkout, monkeypatch):
    monkeypatch.setenv(launcher._REEXEC_ENV, "1")
    monkeypatch.setattr(metadata, "distribution", lambda *_: pytest.fail("recursion guard failed"))
    assert launcher.maybe_use_project_runtime() is None
    assert checkout.calls == []


@pytest.mark.parametrize("exit_code", [0, 1, 2, 23, 130])
def test_forwarding_is_one_process_with_all_arguments_and_inherited_stdio(
        checkout, monkeypatch, capsys, exit_code):
    arguments = [
        "--home", "relative home", "diagnose", "home", "--image",
        "截图 space\"quoted\".png", "--json", "--param", "title=庭院 & $(literal)",
        "--", "", "trailing\\",
    ]
    monkeypatch.setattr(sys, "argv", ["C:/global/Scripts/oaf.exe", *arguments])
    parent_environment = dict(os.environ)
    parent_cwd = Path.cwd()
    streams = (sys.stdin, sys.stdout, sys.stderr)

    def run(command, **kwargs):
        checkout.calls.append((command, kwargs))
        return SimpleNamespace(returncode=exit_code)

    monkeypatch.setattr(subprocess, "run", run)
    assert launcher.maybe_use_project_runtime() == exit_code
    assert len(checkout.calls) == 1
    command, options = checkout.calls[0]
    assert command == [str(checkout.python), "-m", "onmyoji_agentflow", *arguments]
    assert options == {
        "env": {**parent_environment, launcher._REEXEC_ENV: "1"},
        "shell": False, "check": False,
    }
    # No pipes, capture, stream replacement, cwd change or parent env mutation.
    assert dict(os.environ) == parent_environment
    assert Path.cwd() == parent_cwd
    assert (sys.stdin, sys.stdout, sys.stderr) == streams
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("missing", ["python", "pyvenv.cfg", "pyproject.toml"])
def test_missing_runtime_paths_leave_global_cli_alone(checkout, missing):
    path = {
        "python": checkout.python, "pyvenv.cfg": checkout.venv / "pyvenv.cfg",
        "pyproject.toml": checkout.root / "pyproject.toml",
    }[missing]
    path.unlink()
    assert launcher.maybe_use_project_runtime() is None
    assert checkout.calls == []


@pytest.mark.parametrize("side", ["current", "target"])
@pytest.mark.parametrize("record", [
    None, "{broken", "null", "[]",
    '{"url":"https://example.invalid/project","dir_info":{"editable":true}}',
    '{"url":"file:///elsewhere","dir_info":{"editable":true}}',
    '{"url":"file:///elsewhere","dir_info":{"editable":"true"}}',
    '{"url":17,"dir_info":{"editable":true}}',
    '{"url":"file:///elsewhere","dir_info":[]}',
])
def test_untrusted_installation_records_never_start_a_runtime(checkout, side, record):
    path = getattr(checkout, side).url
    if record is None:
        path.unlink()
    else:
        path.write_text(record, encoding="utf-8")
    assert launcher.maybe_use_project_runtime() is None
    assert checkout.calls == []


@pytest.mark.parametrize("side", ["current", "target"])
@pytest.mark.parametrize("change", ["noneditable", "wrong-project", "remote-host", "query", "fragment", "relative"])
def test_only_local_editable_urls_for_this_project_are_accepted(checkout, side, change):
    url = checkout.root.as_uri()
    record = {"url": url, "dir_info": {"editable": True}}
    if change == "noneditable":
        record["dir_info"]["editable"] = False
    elif change == "wrong-project":
        record["url"] = checkout.root.parent.as_uri()
    elif change == "remote-host":
        record["url"] = url.replace("file:///", "file://remote-host/", 1)
    elif change == "relative":
        record["url"] = "file:relative/path"
    else:
        record["url"] += "?download=1" if change == "query" else "#fragment"
    getattr(checkout, side).url.write_text(json.dumps(record), encoding="utf-8")
    assert launcher.maybe_use_project_runtime() is None
    assert checkout.calls == []


def test_missing_current_distribution_falls_back(checkout, monkeypatch):
    def missing(_name):
        raise metadata.PackageNotFoundError("onmyoji-agentflow")

    monkeypatch.setattr(metadata, "distribution", missing)
    assert launcher.maybe_use_project_runtime() is None
    assert checkout.calls == []


def test_python_file_alone_is_not_an_installed_project_runtime(checkout):
    checkout.target.url.unlink()
    checkout.target.info.joinpath("METADATA").unlink()
    checkout.target.info.rmdir()
    assert launcher.maybe_use_project_runtime() is None
    assert checkout.calls == []


def test_misnamed_target_metadata_is_rejected(checkout):
    checkout.target.info.joinpath("METADATA").write_text(
        "Metadata-Version: 2.1\nName: other-project\nVersion: 1.0\n", encoding="utf-8")
    assert launcher.maybe_use_project_runtime() is None
    assert checkout.calls == []


def test_ambiguous_target_installations_are_rejected(checkout):
    write_distribution(checkout.site, checkout.root, version="2.0")
    assert launcher.maybe_use_project_runtime() is None
    assert checkout.calls == []


def test_target_pth_is_not_executed_when_inspecting_metadata(checkout):
    marker = checkout.root / "unwanted-side-effect"
    checkout.site.joinpath("side_effect.pth").write_text(
        f"import pathlib; pathlib.Path({str(marker)!r}).touch()\n", encoding="utf-8")
    assert launcher.maybe_use_project_runtime() == 0
    assert not marker.exists()
    assert len(checkout.calls) == 1


@pytest.mark.parametrize("error", [FileNotFoundError("removed runtime"), PermissionError("denied")])
def test_process_start_failure_leaves_global_cli_alone(checkout, monkeypatch, error):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(subprocess, "run", fail)
    assert launcher.maybe_use_project_runtime() is None


def test_interrupt_returns_standard_cli_status(checkout, monkeypatch):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess, "run", interrupt)
    assert launcher.maybe_use_project_runtime() == 130
