"""Typer-based CLI entrypoint."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from .orchestrator import build_config, get_run, list_runs, run_task


app = typer.Typer(help="AI coding pipeline orchestrator (MVP)")


def _default_config_path(name: str) -> Path:
    return Path(__file__).resolve().parent.parent / "config" / name


def _load(app_yaml: Path, checks_yaml: Path, environments_yaml: Path):
    return build_config(
        app_yaml=app_yaml,
        checks_yaml=checks_yaml,
        environments_yaml=environments_yaml,
    )


ConfigOption = typer.Option(
    None,
    "--app-config",
    help="Path to app.yaml (default: ./config/app.yaml)",
)
ChecksOption = typer.Option(
    None,
    "--checks-config",
    help="Path to checks.yaml (default: ./config/checks.yaml)",
)
EnvsOption = typer.Option(
    None,
    "--envs-config",
    help="Path to environments.yaml (default: ./config/environments.yaml)",
)


def _resolve_configs(
    app_cfg: Optional[Path],
    checks_cfg: Optional[Path],
    envs_cfg: Optional[Path],
):
    return _load(
        app_cfg or _default_config_path("app.yaml"),
        checks_cfg or _default_config_path("checks.yaml"),
        envs_cfg or _default_config_path("environments.yaml"),
    )


@app.command("run")
def run_cmd(
    task_text: str = typer.Argument(..., help="Task description for the pipeline"),
    deploy: Optional[str] = typer.Option(
        None, "--deploy", help="Staging environment name to deploy to after approval"
    ),
    app_cfg: Optional[Path] = ConfigOption,
    checks_cfg: Optional[Path] = ChecksOption,
    envs_cfg: Optional[Path] = EnvsOption,
) -> None:
    """Run a single task through the pipeline."""
    config = _resolve_configs(app_cfg, checks_cfg, envs_cfg)
    report = run_task(config, task_text=task_text, deploy_env=deploy)
    typer.echo(json.dumps(report.model_dump(), indent=2, ensure_ascii=False))
    if report.status.value in {"failed", "max_iterations"}:
        raise typer.Exit(code=1)


@app.command("list")
def list_cmd(
    limit: int = typer.Option(50, help="Max runs to show"),
    app_cfg: Optional[Path] = ConfigOption,
    checks_cfg: Optional[Path] = ChecksOption,
    envs_cfg: Optional[Path] = EnvsOption,
) -> None:
    """List recent runs."""
    config = _resolve_configs(app_cfg, checks_cfg, envs_cfg)
    rows = list_runs(config, limit=limit)
    typer.echo(json.dumps(rows, indent=2, ensure_ascii=False, default=str))


@app.command("show")
def show_cmd(
    run_id: str = typer.Argument(..., help="Run id"),
    app_cfg: Optional[Path] = ConfigOption,
    checks_cfg: Optional[Path] = ChecksOption,
    envs_cfg: Optional[Path] = EnvsOption,
) -> None:
    """Show details for a single run."""
    config = _resolve_configs(app_cfg, checks_cfg, envs_cfg)
    row = get_run(config, run_id)
    if row is None:
        typer.echo(f"run {run_id} not found", err=True)
        raise typer.Exit(code=1)
    typer.echo(json.dumps(row, indent=2, ensure_ascii=False, default=str))


def main() -> None:
    app()


if __name__ == "__main__":
    main()
