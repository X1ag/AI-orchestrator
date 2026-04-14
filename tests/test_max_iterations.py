"""max_iterations is honored and yields a MAX_ITERATIONS status with report.json."""

from __future__ import annotations

import json
from pathlib import Path

from app.models import Owner, RunStatus
from app.pipeline import PipelineInputs

from .harness import build_pipeline, ensure_repo, needs, simple_plan


def test_max_iterations_exhausted(tmp_path: Path) -> None:
    repo = ensure_repo(tmp_path)

    def edit_fe(root: Path) -> None:
        (root / "frontend" / "index.tsx").write_text("// fe touched\n", encoding="utf-8")

    def edit_be(root: Path) -> None:
        (root / "backend" / "main.go").write_text("// be touched\n", encoding="utf-8")

    reviews = [
        needs([Owner.FRONTEND, Owner.BACKEND], id_prefix="R1-"),
        needs([Owner.FRONTEND, Owner.BACKEND], id_prefix="R2-"),
        needs([Owner.FRONTEND, Owner.BACKEND], id_prefix="R3-"),
    ]
    pipeline, state, reviewer, _ = build_pipeline(
        repo=repo,
        artifacts_root=tmp_path / "art",
        plan=simple_plan(),
        reviews=reviews,
        worker_effects={Owner.FRONTEND: edit_fe, Owner.BACKEND: edit_be},
        max_iterations=3,
    )

    report = pipeline.run(PipelineInputs(task_text="do the thing"))
    state.close()

    assert report.status == RunStatus.MAX_ITERATIONS
    assert report.iterations == 3
    assert len(reviewer.calls) == 3

    report_path = Path(report.artifact_dir) / "report.json"
    assert report_path.exists()
    data = json.loads(report_path.read_text(encoding="utf-8"))
    assert data["status"] == "max_iterations"
