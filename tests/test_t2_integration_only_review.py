"""T2: review with only integration-owned blocking issues fails fast."""

from __future__ import annotations

from pathlib import Path

from app.models import Owner, RunStatus
from app.pipeline import PipelineInputs

from .harness import build_pipeline, ensure_repo, needs, simple_plan


def test_integration_only_review_fails_fast(tmp_path: Path) -> None:
    repo = ensure_repo(tmp_path)

    def edit_fe(root: Path) -> None:
        (root / "frontend" / "index.tsx").write_text("// fe v2\n", encoding="utf-8")

    def edit_be(root: Path) -> None:
        (root / "backend" / "main.go").write_text("// be v2\n", encoding="utf-8")

    # First review: only integration issues → must not spin to max_iterations.
    reviews = [needs([Owner.INTEGRATION, Owner.INTEGRATION], id_prefix="INT-")]

    pipeline, state, reviewer, _ = build_pipeline(
        repo=repo,
        artifacts_root=tmp_path / "art",
        plan=simple_plan(),
        reviews=reviews,
        worker_effects={Owner.FRONTEND: edit_fe, Owner.BACKEND: edit_be},
        max_iterations=5,
    )

    report = pipeline.run(PipelineInputs(task_text="t"))
    state.close()

    assert report.status == RunStatus.FAILED
    # Only one review call — no loop.
    assert len(reviewer.calls) == 1
    assert "non-routable" in (report.message or "")

    # Failure artifact persisted.
    failure_files = list((Path(report.artifact_dir) / "failures").glob("*.txt"))
    assert failure_files, "expected a persisted failure artifact under failures/"
