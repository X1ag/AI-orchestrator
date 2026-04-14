"""Planner JSON extraction and schema validation."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.services.artifact_service import RunArtifacts
from app.services.planner import PlanParseError, PlannerService
from app.utils.shell import ShellResult


def _artifacts(tmp_path: Path) -> RunArtifacts:
    return RunArtifacts(root=tmp_path / "run")


def _ok(stdout: str) -> ShellResult:
    return ShellResult(argv=["stub"], returncode=0, stdout=stdout, stderr="", cwd=None)


def test_plan_parses_pure_json(tmp_path: Path) -> None:
    codex = MagicMock()
    codex.plan.return_value = _ok(
        '{"task_id":"t1","summary":"s","frontend_needed":true,'
        '"frontend_prompt":"go","backend_needed":false,'
        '"acceptance_criteria":["ac"],"checks":["c"]}'
    )
    service = PlannerService(codex=codex, artifacts=_artifacts(tmp_path))
    plan = service.plan("t1", "task", {})
    assert plan.task_id == "t1"
    assert plan.frontend_needed is True
    assert plan.frontend_prompt == "go"


def test_plan_parses_fenced_json(tmp_path: Path) -> None:
    raw = "chatter\n```json\n{\"task_id\":\"t1\",\"summary\":\"s\"}\n```\n"
    codex = MagicMock()
    codex.plan.return_value = _ok(raw)
    service = PlannerService(codex=codex, artifacts=_artifacts(tmp_path))
    plan = service.plan("t1", "task", {})
    assert plan.summary == "s"


def test_plan_parses_with_surrounding_noise(tmp_path: Path) -> None:
    raw = "log line\n{\"task_id\":\"t1\",\"summary\":\"ok\"}\ntrailing\n"
    codex = MagicMock()
    codex.plan.return_value = _ok(raw)
    service = PlannerService(codex=codex, artifacts=_artifacts(tmp_path))
    plan = service.plan("t1", "task", {})
    assert plan.summary == "ok"


def test_plan_raises_on_non_zero_exit(tmp_path: Path) -> None:
    codex = MagicMock()
    codex.plan.return_value = ShellResult(
        argv=["stub"], returncode=1, stdout="", stderr="boom", cwd=None
    )
    service = PlannerService(codex=codex, artifacts=_artifacts(tmp_path))
    with pytest.raises(PlanParseError):
        service.plan("t1", "task", {})


def test_plan_raises_on_schema_violation(tmp_path: Path) -> None:
    codex = MagicMock()
    codex.plan.return_value = _ok('{"summary":123}')  # wrong type + missing keys
    service = PlannerService(codex=codex, artifacts=_artifacts(tmp_path))
    with pytest.raises(PlanParseError):
        service.plan("t1", "task", {})
