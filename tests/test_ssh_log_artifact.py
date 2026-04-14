"""T2: the `ssh_log` artifact row must point at the concrete log file.

Previously we recorded the log directory instead of the file, which made it
impossible to open a specific deploy's log straight from the `artifacts`
table.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from app.adapters.ssh_adapter import SshAdapter
from app.config import EnvironmentConfig
from app.utils.shell import ShellResult


def _staging_env() -> EnvironmentConfig:
    return EnvironmentConfig(
        name="staging",
        kind="staging",
        ssh_user="deploy",
        ssh_host="staging.local",
        remote_cwd="/srv/app",
        allowlist=[["bash", "-lc", "echo hi"]],
    )


def test_ssh_execute_returns_concrete_log_path(tmp_path: Path) -> None:
    env = _staging_env()
    ssh = SshAdapter(env=env)

    fake_result = ShellResult(argv=["ssh"], returncode=0, stdout="ok\n", stderr="", cwd=None)
    with patch("app.adapters.ssh_adapter.run", return_value=fake_result):
        result, log_path = ssh.execute(
            ["bash", "-lc", "echo hi"],
            logs_dir=tmp_path / "ssh",
        )

    assert result is fake_result
    assert log_path.is_file(), "execute must write a concrete .log file"
    assert log_path.suffix == ".log"
    assert log_path.parent == (tmp_path / "ssh").resolve() or log_path.parent == tmp_path / "ssh"


def test_ssh_log_artifact_row_points_at_file(tmp_path: Path) -> None:
    """End-to-end check via the real pipeline plumbing.

    We instantiate a pipeline with a staging environment, stub the underlying
    ssh ``run()`` call, invoke ``_deploy_staging`` directly, and inspect the
    sqlite ``artifacts`` table.
    """
    from app.config import AppConfig, EnvironmentsConfig
    from app.pipeline import Pipeline
    from app.state_store import StateStore

    from .harness import ensure_repo, make_config

    repo = ensure_repo(tmp_path)
    base_cfg = make_config(repo=repo, artifacts_root=tmp_path / "art", require_clean_repo=False)
    env = _staging_env()
    cfg = AppConfig(
        orchestrator=base_cfg.orchestrator,
        checks=base_cfg.checks,
        environments=EnvironmentsConfig(environments=[env]),
    )

    state = StateStore(db_path=cfg.orchestrator.state_db)
    pipeline = Pipeline(config=cfg, state=state)

    # Seed a real run row so record_artifact's FK holds.
    state.create_run(pipeline.run_id, pipeline.task_id, pipeline.artifacts.root)

    fake_result = ShellResult(argv=["ssh"], returncode=0, stdout="ok\n", stderr="", cwd=None)
    with patch("app.adapters.ssh_adapter.run", return_value=fake_result):
        pipeline._deploy_staging("staging")

    rows = state.list_artifacts(pipeline.run_id)
    ssh_rows = [r for r in rows if r["kind"] == "ssh_log"]
    assert ssh_rows, "expected at least one ssh_log artifact row"
    for r in ssh_rows:
        recorded = Path(r["path"])
        assert recorded.is_file(), f"ssh_log must point at a file, got: {recorded}"
        assert recorded.suffix == ".log"

    state.close()
