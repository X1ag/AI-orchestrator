"""Reviewer service — wraps Codex review and produces a typed Review."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from ..adapters.codex_adapter import CodexAdapter
from ..models import BlockingIssue, ChecksReport, Owner, Review
from ..services.artifact_service import RunArtifacts
from ..utils.json_utils import JsonExtractionError, dump_pretty, extract_json
from ..utils.logging_utils import get_logger


log = get_logger(__name__)


class ReviewParseError(RuntimeError):
    pass


@dataclass
class ReviewerService:
    codex: CodexAdapter
    artifacts: RunArtifacts

    def review(
        self,
        *,
        iteration: int,
        task_text: str,
        acceptance_criteria: list[str],
        changed_files: list[str],
        diff: str,
        checks_report: ChecksReport,
        retries: int = 1,
    ) -> Review:
        payload = {
            "task_text": task_text,
            "acceptance_criteria": acceptance_criteria,
            "changed_files": changed_files,
            "diff": diff,
            "checks": [r.model_dump() for r in checks_report.results],
            "checks_summary": checks_report.summary(),
            "iteration": iteration,
        }
        log.info("reviewer: requesting review (iteration=%d)", iteration)
        result = self.codex.review(payload, retries=retries)

        review_dir = self.artifacts.review_dir(iteration)
        raw_path: Path = review_dir / "raw.txt"
        raw_path.write_text(
            _format_raw(result.returncode, result.stdout, result.stderr),
            encoding="utf-8",
        )

        if not result.ok or not result.stdout.strip():
            raise ReviewParseError(
                f"codex reviewer exited with code {result.returncode}. See {raw_path} for details."
            )

        try:
            data = extract_json(result.stdout)
        except JsonExtractionError as exc:
            raise ReviewParseError(f"failed to extract review JSON: {exc}") from exc

        try:
            review = Review.model_validate(data)
        except ValidationError as exc:
            raise ReviewParseError(f"review JSON failed schema validation: {exc}") from exc

        (review_dir / "review.json").write_text(
            dump_pretty(review.model_dump()), encoding="utf-8"
        )
        return review

    @staticmethod
    def issues_by_owner(review: Review) -> dict[Owner, list[BlockingIssue]]:
        grouped: dict[Owner, list[BlockingIssue]] = {
            Owner.FRONTEND: [],
            Owner.BACKEND: [],
            Owner.INTEGRATION: [],
        }
        for issue in review.blocking_issues:
            grouped[issue.owner].append(issue)
        return grouped


def _format_raw(rc: int, out: str, err: str) -> str:
    return (
        f"# returncode: {rc}\n# --- stdout ---\n" + (out or "") +
        "\n# --- stderr ---\n" + (err or "")
    )
