"""Reviewer JSON extraction and owner routing."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.models import ChecksReport, Owner
from app.services.artifact_service import RunArtifacts
from app.services.reviewer import ReviewParseError, ReviewerService
from app.utils.shell import ShellResult


def _artifacts(tmp_path: Path) -> RunArtifacts:
    return RunArtifacts(root=tmp_path / "run")


def _ok(stdout: str) -> ShellResult:
    return ShellResult(argv=["stub"], returncode=0, stdout=stdout, stderr="", cwd=None)


def _call(service: ReviewerService):
    return service.review(
        iteration=1,
        task_text="t",
        acceptance_criteria=[],
        changed_files=[],
        diff="",
        checks_report=ChecksReport(results=[]),
    )


def test_review_approved(tmp_path: Path) -> None:
    codex = MagicMock()
    codex.review.return_value = _ok('{"status":"approved","blocking_issues":[]}')
    service = ReviewerService(codex=codex, artifacts=_artifacts(tmp_path))
    review = _call(service)
    assert review.approved is True


def test_review_needs_changes_with_routing(tmp_path: Path) -> None:
    raw = (
        '{"status":"needs_changes","blocking_issues":['
        '{"id":"B1","owner":"frontend","summary":"x","fix_prompt":"f"},'
        '{"id":"B2","owner":"backend","summary":"y","fix_prompt":"g"},'
        '{"id":"B3","owner":"integration","summary":"z","fix_prompt":"h"}'
        "]}"
    )
    codex = MagicMock()
    codex.review.return_value = _ok(raw)
    service = ReviewerService(codex=codex, artifacts=_artifacts(tmp_path))
    review = _call(service)
    assert review.approved is False
    grouped = ReviewerService.issues_by_owner(review)
    assert [i.id for i in grouped[Owner.FRONTEND]] == ["B1"]
    assert [i.id for i in grouped[Owner.BACKEND]] == ["B2"]
    assert [i.id for i in grouped[Owner.INTEGRATION]] == ["B3"]


def test_review_raises_on_bad_payload(tmp_path: Path) -> None:
    codex = MagicMock()
    codex.review.return_value = _ok('{"status":"maybe"}')
    service = ReviewerService(codex=codex, artifacts=_artifacts(tmp_path))
    with pytest.raises(ReviewParseError):
        _call(service)


def test_review_raises_on_launch_failure(tmp_path: Path) -> None:
    codex = MagicMock()
    codex.review.return_value = ShellResult(
        argv=["stub"], returncode=127, stdout="", stderr="not found", cwd=None
    )
    service = ReviewerService(codex=codex, artifacts=_artifacts(tmp_path))
    with pytest.raises(ReviewParseError):
        _call(service)
