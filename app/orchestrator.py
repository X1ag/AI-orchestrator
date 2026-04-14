"""Programmatic entrypoints (used by the CLI and by tests)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .config import AppConfig, load_config
from .models import RunReport
from .pipeline import Pipeline, PipelineInputs
from .state_store import StateStore


def build_config(
    *,
    app_yaml: Path,
    checks_yaml: Path,
    environments_yaml: Path,
) -> AppConfig:
    return load_config(app_yaml, checks_yaml, environments_yaml)


def run_task(
    config: AppConfig,
    *,
    task_text: str,
    deploy_env: Optional[str] = None,
) -> RunReport:
    """Run a single task end-to-end and return the final :class:`RunReport`.

    The SQLite state store is opened and closed around the run so callers do
    not need to manage it.
    """
    with StateStore(db_path=config.orchestrator.state_db) as state:
        pipeline = Pipeline(config=config, state=state)
        return pipeline.run(PipelineInputs(task_text=task_text, deploy_env=deploy_env))


def list_runs(config: AppConfig, *, limit: int = 50) -> list[dict]:
    with StateStore(db_path=config.orchestrator.state_db) as state:
        return [dict(row) for row in state.list_runs(limit=limit)]


def get_run(config: AppConfig, run_id: str) -> Optional[dict]:
    with StateStore(db_path=config.orchestrator.state_db) as state:
        row = state.get_run(run_id)
        return dict(row) if row else None
