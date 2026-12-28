"""Preferences live outside this repository, in WF_HOME (default ~/.config/workflow-factory). Runs live in WF_DATA."""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAGE_KINDS = ("explore", "plan", "gate", "execute", "review", "deliver")
CLAUDE_MODELS = ("haiku", "sonnet", "opus", "fable")


class SetupError(Exception):
    """The preferences, a project or a flow is wrong: nothing ran."""


@dataclass(frozen=True)
class Role:
    model: str
    effort: str = ""


@dataclass(frozen=True)
class Step:
    agent: str
    attempts: int


@dataclass
class Settings:
    home: Path
    data: Path
    claude: str
    runner: Path
    bins: list[Path]
    local_profile: Path | None
    max_usd: float
    timeout_s: int
    roles: dict[str, Role]
    ladder: list[Step]
    agents: dict[str, dict]
    git: dict[str, str]
    rules: str


@dataclass
class Project:
    name: str
    repo: str
    base: str
    allow: list[str]
    deny: list[str]
    gates: dict[str, dict[str, str]]
    check: dict[str, list[str]]
    context: list[str]
    setup: str
    gate_timeout: int
    hidden_copy_to: str
    hidden_command: str
    hidden_show: str
    hidden_fails_with: str
    deliver: str
    rules: str
    max_files: int = 5
    git: dict[str, str] = field(default_factory=dict)


def read_toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise SetupError(f"{path}: {e}") from e


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.is_file() else ""


def home_dir() -> Path:
    return Path(os.environ.get("WF_HOME", "~/.config/workflow-factory")).expanduser()


def data_dir() -> Path:
    return Path(os.environ.get("WF_DATA", "~/.local/share/workflow-factory")).expanduser()


def load_settings() -> Settings:
    home = home_dir()
    raw = read_toml(home / "preferences.toml")

    def where(value: str) -> Path:
        return (home / Path(value).expanduser()).resolve()

    try:
        ladder = [Step(s["agent"], int(s.get("attempts", 1))) for s in raw["ladder"]]
        roles = {name: Role(r["model"], r.get("effort", "")) for name, r in raw["roles"].items()}
        local = raw.get("local", {}).get("profile")
        s = Settings(
            home=home, data=data_dir(), claude=str(Path(raw.get("claude", "claude")).expanduser()),
            runner=where(raw["runner"]), bins=[where(b) for b in raw.get("bins", [])],
            local_profile=where(local) if local else None, max_usd=float(raw.get("max_usd_per_run", 5)),
            timeout_s=int(raw.get("stage_timeout_s", 900)), roles=roles, ladder=ladder, agents=raw.get("agents", {}),
            git=raw.get("git", {}), rules=text(home / "rules.md"),
        )
    except KeyError as e:
        raise SetupError(f"{home / 'preferences.toml'}: missing {e}") from e
    missing = [r for r in ("explore", "plan", "review") if r not in roles]
    if missing:
        raise SetupError(f"preferences.toml: missing [roles.{missing[0]}]")
    if not (s.runner / "run_task.py").is_file():
        raise SetupError(f"runner: {s.runner} is not local-agent-factory's pipelines/repo-tasks")
    if not ladder or any(step.attempts < 1 for step in ladder):
        raise SetupError("preferences.toml: [[ladder]] needs at least one step, each with attempts >= 1")
    for step in ladder:
        if step.agent == "local" and not s.local_profile:
            raise SetupError("the ladder uses 'local' but [local] profile is not set")
        if step.agent != "local" and step.agent not in CLAUDE_MODELS and step.agent not in s.agents:
            raise SetupError(f"ladder: unknown agent {step.agent!r}; add it under [agents]")
    return s


def load_project(s: Settings, name: str) -> Project:
    if not re.fullmatch(r"[\w-]+", name):
        raise SetupError(f"bad project name {name!r}")
    path = s.home / "projects" / f"{name}.toml"
    raw = read_toml(path)
    hidden = raw.get("hidden_tests", {})
    try:
        repo = str(raw["repo"])
        p = Project(
            name=name, repo=repo if "://" in repo or repo.startswith("git@") else str(Path(repo).expanduser().resolve()),
            base=raw.get("base", "main"), allow=list(raw["files"]["allow"]), deny=list(raw["files"].get("deny", [])),
            gates={k: dict(v) for k, v in raw["gates"].items()}, check=dict(raw.get("check", {})),
            context=list(raw.get("context", [])), setup=raw.get("setup", ""), gate_timeout=int(raw.get("gate_timeout_s", 600)),
            hidden_copy_to=hidden.get("copy_to", ""), hidden_command=hidden.get("command", ""),
            hidden_show=hidden.get("show", ""), hidden_fails_with=hidden.get("fails_with", ""), deliver=raw.get("deliver", "branch"),
            rules=text(s.home / "projects" / f"{name}.md"), max_files=int(raw.get("max_files_per_task", 5)),
            git={**s.git, **raw.get("git", {})},
        )
    except KeyError as e:
        raise SetupError(f"{path}: missing {e}") from e
    if p.deliver not in ("branch", "draft-pr"):
        raise SetupError(f"{path}: deliver must be 'branch' or 'draft-pr'")
    if bool(p.hidden_copy_to) != bool(p.hidden_command):
        raise SetupError(f"{path}: [hidden_tests] needs both copy_to and command")
    return p


def load_flow(name: str) -> list[dict]:
    path = ROOT / "flows" / f"{name}.toml"
    if not re.fullmatch(r"[\w-]+", name) or not path.is_file():
        raise SetupError(f"no flow called {name!r} in {ROOT / 'flows'}")
    stages = read_toml(path).get("stage", [])
    for st in stages:
        if st.get("kind") not in STAGE_KINDS or not st.get("id"):
            raise SetupError(f"{path}: every stage needs an id and a kind from {', '.join(STAGE_KINDS)}")
    if not stages:
        raise SetupError(f"{path}: no stages")
    return stages
