"""YAML-backed configuration with pydantic validation."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ScopeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    frontend: list[str] = Field(default_factory=list)
    backend: list[str] = Field(default_factory=list)


class AdapterCliConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    codex_plan: list[str] = Field(default_factory=lambda: ["codex", "plan", "--json"])
    codex_review: list[str] = Field(default_factory=lambda: ["codex", "review", "--json"])
    claude_worker: list[str] = Field(default_factory=lambda: ["claude", "-p"])


class OrchestratorConfig(BaseModel):
    """Root orchestrator config.

    Note: ``use_worktrees`` has been removed in 0.2.0. Worker isolation is
    now handled via per-worker git state snapshotting (see GitAdapter.snapshot_state).
    If the repo is dirty at pipeline start, the pipeline fails fast.
    """

    model_config = ConfigDict(extra="forbid")

    repo_root: Path
    artifacts_dir: Path = Path("artifacts")
    state_db: Path = Path("artifacts/state.sqlite3")
    max_iterations: int = 3
    default_branch: str = "main"
    scopes: ScopeConfig = Field(default_factory=ScopeConfig)
    adapters: AdapterCliConfig = Field(default_factory=AdapterCliConfig)
    planner_retries: int = 1
    reviewer_retries: int = 1
    # If True, the pipeline refuses to start on a dirty repo. Defaults to
    # True: the safe choice. Flip to False only in tests that bring their
    # own snapshotting logic.
    require_clean_repo: bool = True

    @field_validator("repo_root", "artifacts_dir", "state_db", mode="after")
    @classmethod
    def _abs_paths(cls, value: Path) -> Path:
        # Paths должны быть абсолютными к моменту валидации (см. load_config).
        # Здесь лишь нормализуем уже абсолютный путь и раскрываем ~ как fallback
        # для случаев, когда конфиг строится напрямую в коде/тестах.
        value = value.expanduser()
        if not value.is_absolute():
            value = value.resolve()
        return value


class CheckSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    cwd: str = "."
    argv: list[str]
    scope: str = "always"
    timeout_sec: int = 600

    @field_validator("scope")
    @classmethod
    def _scope_allowed(cls, value: str) -> str:
        allowed = {"frontend", "backend", "always"}
        if value not in allowed:
            raise ValueError(f"scope must be one of {allowed}")
        return value


class ChecksConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checks: list[CheckSpec] = Field(default_factory=list)


class EnvironmentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    kind: str
    ssh_user: Optional[str] = None
    ssh_host: Optional[str] = None
    ssh_port: int = 22
    ssh_key: Optional[str] = None
    remote_cwd: Optional[str] = None
    allowlist: list[list[str]] = Field(default_factory=list)

    @field_validator("kind")
    @classmethod
    def _kind_allowed(cls, value: str) -> str:
        allowed = {"staging", "production"}
        if value not in allowed:
            raise ValueError(f"kind must be one of {allowed}")
        return value


class EnvironmentsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environments: list[EnvironmentConfig]

    def get(self, name: str) -> EnvironmentConfig:
        for env in self.environments:
            if env.name == name:
                return env
        raise KeyError(f"unknown environment: {name}")


class AppConfig(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    orchestrator: OrchestratorConfig
    checks: ChecksConfig
    environments: EnvironmentsConfig


def _load_yaml(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"config file not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"expected YAML mapping at top level of {path}")
    return data


_PATH_KEYS = ("repo_root", "artifacts_dir", "state_db")
_ADAPTER_KEYS = ("codex_plan", "codex_review", "claude_worker")

# Defaults which, when omitted from the YAML, must still be rebased to the
# config directory (otherwise we'd fall through to cwd-relative resolution).
_DEFAULT_RELATIVE_PATHS: dict[str, str] = {
    "artifacts_dir": "artifacts",
    "state_db": "artifacts/state.sqlite3",
}


def _rebase_path(value: object, base: Path) -> object:
    """Resolve ``value`` against ``base`` if it's a non-absolute filesystem path.

    Leaves ``None``/non-strings untouched so pydantic can produce proper errors
    if the config is malformed.
    """
    if not isinstance(value, (str, Path)):
        return value
    p = Path(value).expanduser()
    if p.is_absolute():
        return str(p)
    return str((base / p).resolve())


def _looks_like_relative_path(token: str) -> bool:
    """True for argv entries that look like relative file paths we should rebase.

    Matches tokens with a path separator or a leading ``./``/``../``. We
    intentionally avoid rebasing bare names like ``python3`` or ``claude``.
    """
    if not token:
        return False
    if token.startswith(("/", "~")):
        return False  # already absolute — handled separately
    return ("/" in token) or token.startswith(("./", "../"))


def _rebase_argv(argv: object, base: Path) -> object:
    """Rebase relative-path entries inside an adapter argv list."""
    if not isinstance(argv, list):
        return argv
    out: list[object] = []
    for token in argv:
        if isinstance(token, str):
            if token.startswith("~"):
                out.append(str(Path(token).expanduser()))
                continue
            if _looks_like_relative_path(token):
                candidate = (base / token).resolve()
                # Only rewrite when the target actually exists on disk —
                # otherwise leave the original token so pydantic/errors are
                # surfaced where the user expects them.
                if candidate.exists():
                    out.append(str(candidate))
                    continue
        out.append(token)
    return out


def _rebase_orchestrator_section(data: dict, base: Path) -> dict:
    """Return a shallow-copied orchestrator section with paths rebased to ``base``."""
    rebased = dict(data)
    for key in _PATH_KEYS:
        if key in rebased:
            rebased[key] = _rebase_path(rebased[key], base)
        elif key in _DEFAULT_RELATIVE_PATHS:
            rebased[key] = _rebase_path(_DEFAULT_RELATIVE_PATHS[key], base)
    adapters = rebased.get("adapters")
    if isinstance(adapters, dict):
        new_adapters = dict(adapters)
        for key in _ADAPTER_KEYS:
            if key in new_adapters:
                new_adapters[key] = _rebase_argv(new_adapters[key], base)
        rebased["adapters"] = new_adapters
    return rebased


def load_config(
    app_yaml: Path,
    checks_yaml: Path,
    environments_yaml: Path,
) -> AppConfig:
    app_yaml = Path(app_yaml)
    raw_orch = _load_yaml(app_yaml)
    config_dir = app_yaml.resolve().parent
    rebased = _rebase_orchestrator_section(raw_orch, config_dir)
    orch = OrchestratorConfig.model_validate(rebased)
    checks = ChecksConfig.model_validate(_load_yaml(checks_yaml))
    envs = EnvironmentsConfig.model_validate(_load_yaml(environments_yaml))
    return AppConfig(orchestrator=orch, checks=checks, environments=envs)
