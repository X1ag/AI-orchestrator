"""B3/B4: Plan and Review cross-field invariants.

- A plan with ``frontend_needed=True`` must ship ``frontend_prompt`` (and
  same for backend).
- A review with ``status="approved"`` must not carry blocking issues.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.models import BlockingIssue, Plan, Review
from app.services.artifact_service import RunArtifacts
from app.services.planner import PlanParseError, PlannerService
from app.services.reviewer import ReviewParseError, ReviewerService
from app.models import ChecksReport
from app.utils.shell import ShellResult


# ---- Plan invariant (B3) ----------------------------------------------------


def test_plan_direct_validation_rejects_needed_without_prompt() -> None:
    with pytest.raises(ValueError):
        Plan(
            task_id="t",
            summary="s",
            frontend_needed=True,
            frontend_prompt=None,
        )


def test_plan_direct_validation_rejects_empty_prompt() -> None:
    with pytest.raises(ValueError):
        Plan(
            task_id="t",
            summary="s",
            backend_needed=True,
            backend_prompt="   ",
        )


def test_plan_service_rejects_inconsistent_planner_output(tmp_path: Path) -> None:
    codex = MagicMock()
    codex.plan.return_value = ShellResult(
        argv=["stub"],
        returncode=0,
        stdout='{"task_id":"t1","summary":"s","frontend_needed":true,"frontend_prompt":null}',
        stderr="",
        cwd=None,
    )
    service = PlannerService(codex=codex, artifacts=RunArtifacts(root=tmp_path / "run"))
    with pytest.raises(PlanParseError):
        service.plan("t1", "task", {})


# ---- Review invariant (B4) --------------------------------------------------


def test_review_direct_validation_rejects_approved_with_blockers() -> None:
    issue = BlockingIssue(id="X", owner="frontend", summary="s", fix_prompt="f")
    with pytest.raises(ValueError):
        Review(status="approved", blocking_issues=[issue])


def test_review_service_rejects_inconsistent_reviewer_output(tmp_path: Path) -> None:
    raw = (
        '{"status":"approved","blocking_issues":['
        '{"id":"X","owner":"frontend","summary":"s","fix_prompt":"f"}'
        "]}"
    )
    codex = MagicMock()
    codex.review.return_value = ShellResult(
        argv=["stub"], returncode=0, stdout=raw, stderr="", cwd=None
    )
    service = ReviewerService(codex=codex, artifacts=RunArtifacts(root=tmp_path / "run"))
    with pytest.raises(ReviewParseError):
        service.review(
            iteration=1,
            task_text="t",
            acceptance_criteria=[],
            changed_files=[],
            diff="",
            checks_report=ChecksReport(results=[]),
        )
