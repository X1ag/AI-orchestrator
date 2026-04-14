"""T1: relative paths in YAML config must resolve against the config file directory.

Regression test for a bug where ``load_config`` resolved relative paths
(repo_root, artifacts_dir, state_db, adapter argv script paths) against the
caller's ``cwd`` instead of the directory of the config file itself. That made
it impossible to invoke the orchestrator from anywhere other than the project
root without breakage.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.config import load_config


def _write_yaml(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


@pytest.fixture
def config_tree(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    """Build a self-contained config + repo + adapter script tree under tmp_path."""
    cfg_dir = tmp_path / "cfg"
    repo_dir = tmp_path / "my_repo"
    scripts_dir = cfg_dir / "scripts"
    (repo_dir).mkdir(parents=True)
    scripts_dir.mkdir(parents=True)

    # A tiny adapter script referenced via a RELATIVE path in app.yaml.
    (scripts_dir / "stub_codex.py").write_text("# stub\n", encoding="utf-8")
    (scripts_dir / "stub_claude.py").write_text("# stub\n", encoding="utf-8")

    _write_yaml(
        cfg_dir / "app.yaml",
        """
repo_root: "../my_repo"
artifacts_dir: "artifacts"
state_db: "artifacts/state.sqlite3"
max_iterations: 1
require_clean_repo: false

adapters:
  codex_plan: ["python3", "scripts/stub_codex.py", "plan"]
  codex_review: ["python3", "scripts/stub_codex.py", "review"]
  claude_worker: ["python3", "scripts/stub_claude.py"]
""".lstrip(),
    )

    _write_yaml(cfg_dir / "checks.yaml", "checks: []\n")
    _write_yaml(
        cfg_dir / "environments.yaml",
        """
environments:
  - name: staging
    kind: staging
    ssh_user: deploy
    ssh_host: staging.local
""".lstrip(),
    )

    return (
        cfg_dir / "app.yaml",
        cfg_dir / "checks.yaml",
        cfg_dir / "environments.yaml",
        cfg_dir,
        repo_dir,
    )


def test_load_config_resolves_paths_against_config_dir(
    tmp_path: Path,
    config_tree: tuple[Path, Path, Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app_yaml, checks_yaml, envs_yaml, cfg_dir, repo_dir = config_tree

    # Точка входа — из совершенно чужой рабочей директории.
    foreign_cwd = tmp_path / "foreign"
    foreign_cwd.mkdir()
    monkeypatch.chdir(foreign_cwd)

    cfg = load_config(app_yaml, checks_yaml, envs_yaml)

    # Main path fields must point at the tree next to the config file,
    # not at anything under foreign_cwd.
    assert cfg.orchestrator.repo_root == repo_dir.resolve()
    assert cfg.orchestrator.artifacts_dir == (cfg_dir / "artifacts").resolve()
    assert cfg.orchestrator.state_db == (cfg_dir / "artifacts" / "state.sqlite3").resolve()

    # Adapter argv script paths must be rebased to cfg_dir/scripts/... —
    # otherwise `subprocess` would look in foreign_cwd and fail.
    for argv in (
        cfg.orchestrator.adapters.codex_plan,
        cfg.orchestrator.adapters.codex_review,
        cfg.orchestrator.adapters.claude_worker,
    ):
        script = next(tok for tok in argv if tok.endswith(".py"))
        script_path = Path(script)
        assert script_path.is_absolute(), f"adapter script path must be absolute, got {script}"
        assert script_path.exists(), f"rebased adapter script must exist on disk: {script}"
        assert str(script_path).startswith(str(cfg_dir.resolve()))


def test_load_config_leaves_absolute_paths_untouched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    repo_dir = tmp_path / "abs_repo"
    repo_dir.mkdir()

    _write_yaml(
        cfg_dir / "app.yaml",
        f"""
repo_root: "{repo_dir}"
max_iterations: 1
require_clean_repo: false
""".lstrip(),
    )
    _write_yaml(cfg_dir / "checks.yaml", "checks: []\n")
    _write_yaml(
        cfg_dir / "environments.yaml",
        """
environments:
  - name: staging
    kind: staging
    ssh_user: deploy
    ssh_host: staging.local
""".lstrip(),
    )

    monkeypatch.chdir(tmp_path)
    cfg = load_config(cfg_dir / "app.yaml", cfg_dir / "checks.yaml", cfg_dir / "environments.yaml")
    assert cfg.orchestrator.repo_root == repo_dir.resolve()
