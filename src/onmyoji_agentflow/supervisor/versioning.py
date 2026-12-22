"""The user's workspace: a git repository holding workflows and resources.

Layout::

    workspace/
      workflows/*.yaml
      resources/assttyys/colors.yaml, resources/oas/..., resources/captures/...

``main`` is what runs. Every automatic change is committed on its own branch
``agent/<workflow>-<kind>-<timestamp>``; it is merged into ``main`` only after
validation (and, depending on the kind, the user's approval). Rollbacks are
``git revert`` of the merge so the history stays complete.
"""
from __future__ import annotations

import shutil
import subprocess
import time
import tempfile
from pathlib import Path

from ..errors import AgentflowError
from ..runtime import WorkspaceLease
from ..workflow.schema import bundled_dir

GIT_ENV_ID = ["-c", "user.name=onmyoji-agentflow", "-c", "user.email=agent@onmyoji-agentflow.invalid",
              "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", "-c", "core.longpaths=true"]


def _state(raw: dict, state_id: str) -> dict | None:
    return next((item for item in raw.get("states", []) if item.get("id") == state_id), None)


def _migrate_daily_quests(raw: dict) -> bool:
    state = _state(raw, "courtyard_done")
    when = (state or {}).get("when")
    if when != {"text": "式神录", "region": [1080, 640, 110, 55]}:
        return False
    state["when"] = {"all": [
        {"expr": "opened >= 2"},
        {"text": "式神录", "region": [1080, 640, 110, 55]},
    ]}
    return True


def _migrate_daily_rewards(raw: dict) -> bool:
    state = _state(raw, "open_friends")
    when = (state or {}).get("when")
    if not isinstance(when, dict) or "all" not in when:
        return False
    terms = when["all"]
    if any(isinstance(item, dict) and item.get("expr") == "mail_done == 1" for item in terms):
        return False
    if not any(isinstance(item, dict) and item.get("expr") == "friend_done == 0" for item in terms):
        return False
    state["when"] = {"all": [{"expr": "mail_done == 1"}, *terms]}
    return True


def _migrate_exploration(raw: dict) -> bool:
    state = _state(raw, "nav_courtyard_sakura")
    when = (state or {}).get("when")
    if not isinstance(when, dict) or "all" not in when:
        return False
    terms = when["all"]
    if any(isinstance(item, dict) and "not" in item for item in terms):
        return False
    ids = {(item.get("text"), tuple(item.get("region", []))) for item in terms
           if isinstance(item, dict) and "text" in item and "region" in item}
    if {("加成", (345, 15, 80, 80)), ("召唤", (1000, 145, 150, 130)),
        ("探索", (590, 120, 170, 135))} - ids:
        return False
    courtyard = {"all": [
        {"text": "式神录", "region": [1080, 640, 110, 55]},
        {"text": "阴阳寮", "region": [515, 640, 120, 55]},
    ]}
    state["when"] = {"all": [terms[0], {"not": {"any": courtyard["all"]}}, *terms[1:]]}
    return True


def _migrate_courtyard_navigation(raw: dict) -> bool:
    state = _state(raw, "courtyard")
    when = (state or {}).get("when")
    canonical = [
        {"text": "式神录", "region": [1080, 640, 110, 55]},
        {"text": "阴阳寮", "region": [515, 640, 120, 55]},
        {"text": "探索", "region": [560, 110, 200, 180]},
    ]
    if when == {"text": "探索", "region": [560, 110, 200, 180]}:
        state["when"] = {"all": canonical}
        return True
    if when == {"all": [canonical[2], canonical[0], canonical[1]]}:
        state["when"] = {"all": canonical}
        return True
    return False


_EXPLORE_MAP_RESOURCE_NAMES = (
    "探索地图界面",
    "探索地图界面_实机兼容",
    "探索地图界面_实机兼容_暗色",
)
_EXPLORE_MAP_COMPAT_RESOURCES = {
    "探索地图界面_实机兼容": {
        "type": "colors",
        "points": [[36, 36, "#f7e3a5"], [117, 26, "#f7efb5"],
                   [1164, 25, "#d6b289"], [1223, 23, "#d6ad86"],
                   [1165, 157, "#c4ae89"]],
        "desc": "MuMu 12 1280x720 探索地图兼容标记，避开动态角色或引导覆盖的像素点",
    },
    "探索地图界面_实机兼容_暗色": {
        "type": "colors",
        "points": [[36, 36, "#b8a97a"], [117, 26, "#bbb289"],
                   [1164, 25, "#a18566"], [1223, 23, "#9f8263"],
                   [1165, 157, "#938363"]],
        "desc": "MuMu 12 1280x720 暗色探索地图兼容标记，来自稳定实机截图",
    },
}
_LEGACY_HOME_EXPLORE_COLORS = [
    [29, 672, "#615a77"], [54, 60, "#dec38c"], [124, 26, "#f7eeb5"],
    [1163, 22, "#d7b288"], [1223, 21, "#d4ae84"],
]


def _normalize_explore_map_condition(condition):
    """Add all known exploration-map variants to an existing condition tree.

    This only rewrites exact resource predicates.  It leaves OCR, colors,
    expressions, actions, and user-defined resources unchanged.
    """
    if isinstance(condition, list):
        return [_normalize_explore_map_condition(item) for item in condition]
    if not isinstance(condition, dict):
        return condition
    if set(condition) == {"res"} and condition["res"] in _EXPLORE_MAP_RESOURCE_NAMES:
        return {"any": [{"res": name} for name in _EXPLORE_MAP_RESOURCE_NAMES]}
    if (set(condition) == {"any"} and isinstance(condition["any"], list)
            and condition["any"]
            and all(isinstance(item, dict) and set(item) == {"res"}
                    and item["res"] in _EXPLORE_MAP_RESOURCE_NAMES for item in condition["any"])):
        return {"any": [{"res": name} for name in _EXPLORE_MAP_RESOURCE_NAMES]}
    out = dict(condition)
    for key in ("all", "any"):
        if key not in out or not isinstance(out[key], list):
            continue
        out[key] = [_normalize_explore_map_condition(item) for item in out[key]]
    return out


def _add_explore_map_compat_resources(raw: dict) -> bool:
    """Upgrade old bundled workflows without replacing their user content."""
    states = raw.get("states") or []
    if not isinstance(states, list):
        return False
    changed = False
    inline = raw.setdefault("inline_resources", {})
    if not isinstance(inline, dict):
        return False
    for name, spec in _EXPLORE_MAP_COMPAT_RESOURCES.items():
        if name in inline:
            continue
        inline[name] = spec
        changed = True

    for state in states:
        if not isinstance(state, dict) or "when" not in state:
            continue
        before = state["when"]
        after = _normalize_explore_map_condition(before)
        if after != before:
            state["when"] = after
            changed = True

    # Very old home.yaml represented the chapter map with only a light colour
    # signature and had no named resource.  Preserve that signature as a
    # fallback while adding the three resource alternatives.
    home_state = _state(raw, "explore_chapter")
    if home_state and home_state.get("when") == {"colors": _LEGACY_HOME_EXPLORE_COLORS}:
        home_state["when"] = {"any": [
            {"colors": _LEGACY_HOME_EXPLORE_COLORS},
            *({"res": name} for name in _EXPLORE_MAP_RESOURCE_NAMES),
        ]}
        changed = True
    return changed


class Workspace:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    # ------------------------------------------------------------------ git
    def git(self, *args, check: bool = True, input_text: str | None = None) -> str:
        if shutil.which("git") is None:
            raise AgentflowError("需要安装 git（https://git-scm.com/）才能使用自动修复和回滚")
        res = subprocess.run(["git", *GIT_ENV_ID, *args], cwd=self.path, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", input=input_text)
        if check and res.returncode != 0:
            raise AgentflowError(f"git {' '.join(args)} 失败: {res.stderr.strip() or res.stdout.strip()}")
        return res.stdout.strip()

    @property
    def initialized(self) -> bool:
        return (self.path / ".git").exists()

    def init(self, source: Path | None = None) -> None:
        """Create the workspace from the bundled workflows/resources (or ``source``)."""
        src = Path(source) if source else bundled_dir()
        self.path.mkdir(parents=True, exist_ok=True)
        for sub in ("workflows", "resources"):
            if (src / sub).exists() and not (self.path / sub).exists():
                shutil.copytree(src / sub, self.path / sub)
        (self.path / ".gitattributes").write_text("* -text\n", encoding="utf-8")
        if not self.initialized:
            self.git("init", "-q")
            self.git("checkout", "-q", "-B", "main")
        if (src / "workflows").is_dir():
            names = sorted(p.name for p in (src / "workflows").glob("*.yaml"))
            (self.path / self.KNOWN_FILE).write_text("\n".join(names) + "\n", encoding="utf-8")
        self.git("add", "-A")
        if self.git("status", "--porcelain"):
            self.git("commit", "-q", "-m", "初始化工作流与识别资源")

    def ensure(self) -> "Workspace":
        with WorkspaceLease(self.path):
            return self._ensure()

    def _ensure(self) -> "Workspace":
        if not self.initialized:
            self.init()
        else:
            self.add_new_bundled()
            self.migrate_safety_defaults()
        return self

    KNOWN_FILE = ".oaf-bundled-known"

    def add_new_bundled(self, source: Path | None = None) -> list[str]:
        """Copy workflows a newer version ships that this workspace has never seen.

        An upgraded install keeps its old workspace, so workflows added in a later release (home,
        daily_rewards, event_boss, ...) would otherwise be missing and ``oaf marathon`` would fail
        on them. Existing files are never touched, and a workflow the user deleted is not brought
        back: every bundled name ever offered is remembered in ``.oaf-bundled-known``.
        """
        src = Path(source) if source else bundled_dir()
        wf_src = src / "workflows"
        if not wf_src.is_dir():
            return []
        try:
            if self.current_branch() != "main":
                return []
        except AgentflowError:
            return []
        known_path = self.path / self.KNOWN_FILE
        known = set()
        if known_path.exists():
            known = {ln.strip() for ln in known_path.read_text(encoding="utf-8").splitlines() if ln.strip()}
        bundled = sorted(p.name for p in wf_src.glob("*.yaml"))
        added = []
        for name in bundled:
            dst = self.path / "workflows" / name
            if name in known or dst.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(wf_src / name, dst)
            added.append(name)
        if not added and known >= set(bundled):
            return []
        known_path.write_text("\n".join(sorted(known | set(bundled))) + "\n", encoding="utf-8")
        paths = [self.KNOWN_FILE, *[f"workflows/{name}" for name in added]]
        self.git("add", "--", *paths)
        if self.git("diff", "--cached", "--name-only", "--", *paths):
            msg = "补上新版内置工作流: " + ", ".join(n[:-5] for n in added) if added else "记录已提供的内置工作流"
            self.git("commit", "-q", "--only", "-m", msg, "--", *paths)
        return added

    def migrate_safety_defaults(self, source: Path | None = None) -> list[str]:
        """Apply narrowly-scoped safety migrations to untouched legacy defaults.

        User-edited workflows remain untouched.  The former home fallback pressed Back on every
        unknown screen, so an exact legacy signature is upgraded to the pause-on-unknown version.
        """
        from ..yamlio import load_yaml, dump_yaml
        if self.current_branch() != "main" or self.git("status", "--porcelain"):
            return []
        src = Path(source) if source else bundled_dir()
        old = "从任意界面按返回键（最多 8 次，结算画面先点掉，探索地图先确认退出）回到庭院；连续日常 oaf marathon 在两项之间用它。"
        changed = []
        home = self.path / "workflows" / "home.yaml"
        bundled = src / "workflows" / "home.yaml"
        if home.exists() and bundled.exists():
            text = home.read_text(encoding="utf-8")
            if old in text and "- id: back\n" in text and "expr: backs < 8" in text:
                raw = load_yaml(text)
                raw["states"] = [state for state in raw["states"] if state["id"] != "back"]
                raw["desc"] = load_yaml(bundled)["desc"]
                home.write_text(dump_yaml(raw), encoding="utf-8")
                changed.append("workflows/home.yaml")

        # Older installed workspaces contain the first generated versions of the
        # courtyard entry states.  They are structurally recognizable, so update
        # only those exact legacy forms.  A user-edited state has a different
        # shape and is left untouched.
        compatibility = {
            "daily_quests.yaml": _migrate_daily_quests,
            "daily_rewards.yaml": _migrate_daily_rewards,
            "exploration.yaml": _migrate_exploration,
            "delegation.yaml": _migrate_courtyard_navigation,
            "regional_boss.yaml": _migrate_courtyard_navigation,
        }
        for name, migrate in compatibility.items():
            target = self.path / "workflows" / name
            if not target.is_file():
                continue
            raw = load_yaml(target)
            if migrate(raw):
                target.write_text(dump_yaml(raw), encoding="utf-8")
                changed.append(f"workflows/{name}")

        # The exploration-map palette changed on the real MuMu device.  Add
        # compatibility resources and expand only exact old resource
        # predicates.  The migration is deliberately limited to a clean main
        # workspace above, so a user-edited workflow is never rewritten here.
        for name in ("home.yaml", "daily_rewards.yaml", "exploration.yaml", "orochi.yaml", "realm_raid.yaml"):
            target = self.path / "workflows" / name
            if not target.is_file():
                continue
            raw = load_yaml(target)
            if _add_explore_map_compat_resources(raw):
                target.write_text(dump_yaml(raw), encoding="utf-8")
                changed.append(f"workflows/{name}")
        changed = list(dict.fromkeys(changed))
        if changed:
            self.git("add", "--", *changed)
            self.git("commit", "-q", "--only", "-m", "升级未知画面安全边界", "--", *changed)
        return changed

    def current_branch(self) -> str:
        return self.git("rev-parse", "--abbrev-ref", "HEAD")

    def head(self, ref: str = "HEAD") -> str:
        return self.git("rev-parse", ref)

    def workflow_path(self, name: str) -> Path:
        return self.path / "workflows" / f"{name}.yaml"

    def read(self, rel: str, ref: str = "main") -> str:
        return self.git("show", f"{ref}:{rel}")

    # ------------------------------------------------------------------ changes
    def require_clean(self) -> None:
        if self.git("status", "--porcelain", "--untracked-files=all"):
            raise AgentflowError("工作区有未提交的改动，请先提交或暂存后再尝试；未改动工作区文件")

    def propose(self, workflow: str, kind: str, files: dict[str, str | bytes | None], message: str,
                base: str = "main", prefix: str = "agent") -> tuple[str, str]:
        with WorkspaceLease(self.path):
            return self._propose(workflow, kind, files, message, base, prefix)

    def _propose(self, workflow: str, kind: str, files: dict[str, str | bytes | None], message: str,
                 base: str = "main", prefix: str = "agent") -> tuple[str, str]:
        """Commit ``files`` (relative path -> content, ``None`` deletes) on a new branch from ``base``.

        Returns (branch, commit)."""
        self.require_clean()
        branch = f"{prefix}/{workflow}-{kind}-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}"
        temporary = Path(tempfile.mkdtemp(prefix="oaf-proposal-"))
        target = temporary / "workspace"
        self.git("worktree", "add", "-q", "-b", branch, str(target), base)
        isolated = Workspace(target)
        try:
            for rel, content in files.items():
                p = (target / rel).resolve()
                if not p.is_relative_to(target.resolve()) or ".git" in Path(rel).parts:
                    raise AgentflowError("候选文件不能位于工作区以外或修改 git 元数据")
                if content is None:
                    if p.exists():
                        p.unlink()
                    continue
                p.parent.mkdir(parents=True, exist_ok=True)
                if isinstance(content, bytes):
                    p.write_bytes(content)
                else:
                    p.write_text(content, encoding="utf-8")
            # A full upstream conversion can produce thousands of files. Passing every path as
            # a CreateProcess argument exceeds Windows' command-line limit, so stream NUL-
            # separated pathspecs to git instead.
            isolated.git("add", "--pathspec-from-file=-", "--pathspec-file-nul", "--",
                         input_text="\0".join(files))
            isolated.git("commit", "-q", "--allow-empty", "-m", message)
            commit = isolated.head()
        except Exception:
            raise
        finally:
            self.git("worktree", "remove", "--force", str(target), check=False)
            if temporary.resolve().parent == Path(tempfile.gettempdir()).resolve():
                shutil.rmtree(temporary, ignore_errors=True)
        return branch, commit

    def read_bytes(self, rel: str, ref: str = "main") -> bytes | None:
        """Raw bytes of ``rel`` at ``ref`` (``None`` when the file does not exist there)."""
        res = subprocess.run(["git", "cat-file", "blob", f"{ref}:{rel}"], cwd=self.path, capture_output=True)
        return res.stdout if res.returncode == 0 else None

    def list_files(self, prefix: str, ref: str = "main") -> list[str]:
        out = self.git("ls-tree", "-r", "--name-only", ref, "--", prefix, check=False)
        return [x for x in out.splitlines() if x]

    def file_at(self, branch: str, rel: str) -> str:
        return self.git("show", f"{branch}:{rel}")

    def checkout_tmp(self, branch: str, dest: Path) -> Path:
        """Materialise a branch into ``dest`` (a plain copy, for validation runs)."""
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        archive = subprocess.run(["git", "archive", branch], cwd=self.path, capture_output=True, check=True).stdout
        import io
        import tarfile
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(dest, filter="data") if hasattr(tarfile, "data_filter") else tar.extractall(dest)
        return dest

    def merge(self, branch: str, message: str) -> str:
        with WorkspaceLease(self.path):
            self.require_clean()
            self.git("checkout", "-q", "main")
            self.git("merge", "-q", "--no-ff", "-m", message, branch)
            return self.head()

    def revert(self, merge_commit: str, message: str) -> str:
        with WorkspaceLease(self.path):
            self.require_clean()
            self.git("checkout", "-q", "main")
            try:
                self.git("revert", "--no-edit", "-m", "1", merge_commit)
            except AgentflowError as e:
                self.git("revert", "--abort", check=False)
                raise AgentflowError(f"回滚 {merge_commit[:8]} 时和后来的改动冲突，没有回滚：{e}") from e
            self.git("commit", "--amend", "-q", "-m", message)
            return self.head()

    def delete_branch(self, branch: str) -> None:
        self.git("branch", "-D", branch, check=False)

    def revert_many(self, commits: list[str], message: str) -> str:
        """Atomically revert a release's merge commits, newest first.

        All inverse changes are prepared in an isolated worktree. A conflict
        leaves main untouched, including when an earlier inverse succeeded.
        """
        commits = list(dict.fromkeys(commits))
        if not commits:
            raise AgentflowError("没有可回滚的发布提交")
        if len(commits) == 1:
            return self.revert(commits[0], message)
        with WorkspaceLease(self.path):
            self.require_clean()
            branch = f"rollback/release-{time.time_ns()}"
            with tempfile.TemporaryDirectory(prefix="oaf-rollback-") as temporary:
                target = Path(temporary) / "workspace"
                self.git("worktree", "add", "-q", "-b", branch, str(target), "main")
                isolated = Workspace(target)
                try:
                    for commit in commits:
                        parents = isolated.git("rev-list", "--parents", "-n", "1", commit).split()
                        args = ["revert", "--no-commit"]
                        if len(parents) > 2:
                            args += ["-m", "1"]
                        isolated.git(*args, commit)
                    isolated.git("commit", "-q", "-m", message)
                    self.git("checkout", "-q", "main")
                    self.git("merge", "-q", "--ff-only", branch)
                    return self.head()
                except AgentflowError as error:
                    isolated.git("revert", "--abort", check=False)
                    raise AgentflowError(f"发布回滚与后来的改动冲突，main 保持原样 {error}") from error
                finally:
                    self.git("worktree", "remove", "--force", str(target), check=False)
                    self.delete_branch(branch)

    def log(self, n: int = 20) -> list[str]:
        out = self.git("log", f"-{n}", "--format=%h %ad %s", "--date=format:%m-%d %H:%M", "main")
        return out.splitlines() if out else []
