"""Use this editable checkout's installed runtime for a real global CLI call.

Call before CLI parsing or stdio setup. Explicit argument lists and interpreters
already running in a virtual environment keep their selected runtime.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


_DISTRIBUTION = "onmyoji-agentflow"
_REEXEC_ENV = "_OAF_PROJECT_RUNTIME_REEXEC"


def _same_editable_project(distribution, project: Path) -> bool:
    """Read PEP 610 metadata without importing code from the target runtime."""
    from urllib.parse import urlsplit
    from urllib.request import url2pathname

    try:
        name = distribution.metadata.get("Name", "")
        if name.lower().replace("_", "-").replace(".", "-") != _DISTRIBUTION:
            return False
        record = json.loads(distribution.read_text("direct_url.json") or "null")
        if not isinstance(record, dict):
            return False
        directory = record.get("dir_info")
        if not isinstance(directory, dict) or directory.get("editable") is not True:
            return False
        url = record.get("url")
        if not isinstance(url, str):
            return False
        parts = urlsplit(url)
        if (parts.scheme != "file" or parts.netloc.lower() not in ("", "localhost")
                or parts.query or parts.fragment):
            return False
        path = Path(url2pathname(parts.path))
        return path.is_absolute() and path.resolve() == project
    except (OSError, ValueError, TypeError, RuntimeError):
        return False


def maybe_use_project_runtime(argv: list[str] | None = None) -> int | None:
    """Return a child CLI's status, or ``None`` to continue in this process.

    Only a global interpreter's ``main()`` call can switch. Both interpreters
    must have editable installation metadata identifying this exact checkout.
    Missing, foreign or ambiguous target installations leave the caller alone.
    No interpreter is started just to inspect it, and no parent environment,
    working directory or standard stream is changed.
    """
    if (argv is not None or os.environ.get(_REEXEC_ENV)
            or sys.prefix != sys.base_prefix):
        return None

    try:
        project = Path(__file__).resolve().parents[2]
        venv = project / ".venv"
        if not (project / "pyproject.toml").is_file() or not (venv / "pyvenv.cfg").is_file():
            return None
        if os.name == "nt":
            python = venv / "Scripts" / "python.exe"
            sites = [venv / "Lib" / "site-packages"]
        else:
            python = venv / "bin" / "python"
            sites = list((venv / "lib").glob("python*/site-packages"))
        if not python.is_file() or Path(sys.executable).absolute() == python.absolute():
            return None

        from importlib import metadata

        if not _same_editable_project(metadata.distribution(_DISTRIBUTION), project):
            return None
        # An explicit search path only reads metadata. Target .pth files and
        # Python modules are never evaluated during this check.
        installed = list(metadata.distributions(
            name=_DISTRIBUTION, path=[str(site) for site in sites]))
        if len(installed) != 1 or not _same_editable_project(installed[0], project):
            return None
    except (OSError, ValueError, RuntimeError, ImportError):
        return None

    import subprocess

    environment = os.environ.copy()
    environment[_REEXEC_ENV] = "1"
    try:
        result = subprocess.run(
            [str(python), "-m", "onmyoji_agentflow", *sys.argv[1:]],
            env=environment, shell=False, check=False,
        )
    except OSError:
        # The runtime may have disappeared between checking and starting it.
        return None
    except KeyboardInterrupt:
        return 130
    return result.returncode
