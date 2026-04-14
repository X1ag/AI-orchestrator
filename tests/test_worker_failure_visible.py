"""B1: a worker exiting non-zero must fail the iteration, not reach the reviewer."""

from __future__ import annotations

import json
from pathlib import Path

from app.models import Owner, RunStatus
from app.pipeline import PipelineInputs

from .harness import approved, build_pipeline, ensure_repo, simple_plan


def test_non_zero_worker_fails_iteration_before_review(tmp_path: Path) -> None:
    repo = ensure_repo(tmp_path)

    def edit_fe(root: Path) -> None:
        # Worker produces in-scope edits, but its process still exits rc=1.
        (root / "frontend" / "index.tsx").write_text("// fe v2\n", encoding="utf-8")

    def edit_be(root: Path) -> None:
        (root / "backend" / "main.go").write_text("// be v2\n", encoding="utf-8")

    pipeline, state, reviewer, _ = build_pipeline(
        repo=repo,
        artifacts_root=tmp_path / "art",
        plan=simple_plan(),
        reviews=[approved()],
        worker_effects={Owner.FRONTEND: edit_fe, Owner.BACKEND: edit_be},
        worker_returncodes={Owner.FRONTEND: 1},
    )

    report = pipeline.run(PipelineInputs(task_text="t"))
    state.close()

    assert report.status == RunStatus.FAILED
    # Reviewer must not have been called; the failure must short-circuit the iteration.
    assert reviewer.calls == []
    assert "worker" in (report.message or "").lower()

    # Failure artifact persisted.
    failures = list((Path(report.artifact_dir) / "failures").glob("workers*.txt"))
    assert failures, "expected failures/workers.txt"
    # report.json exists and reflects failure.
    report_json = json.loads((Path(report.artifact_dir) / "report.json").read_text(encoding="utf-8"))
    assert report_json["status"] == "failed"
