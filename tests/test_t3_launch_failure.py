"""T3: missing external binary → FAILED with persisted report + failure artifact."""

from __future__ import annotations

import json
from pathlib import Path

from app.adapters.codex_adapter import CodexAdapter
from app.models import RunStatus
from app.pipeline import PipelineInputs
from app.services.planner import PlannerService

from .harness import build_pipeline, ensure_repo, simple_plan, approved


def test_missing_codex_binary_fails_run(tmp_path: Path) -> None:
    repo = ensure_repo(tmp_path)
    pipeline, state, _, _ = build_pipeline(
        repo=repo,
        artifacts_root=tmp_path / "art",
        plan=simple_plan(),  # unused, we replace planner below
        reviews=[approved()],
    )

    # Replace planner with a real PlannerService pointing at a non-existent CLI.
    bogus_codex = CodexAdapter(
        plan_argv=["this-binary-definitely-does-not-exist-xyz123"],
        review_argv=["this-binary-definitely-does-not-exist-xyz123"],
        cwd=repo,
    )
    pipeline.planner = PlannerService(codex=bogus_codex, artifacts=pipeline.artifacts)

    report = pipeline.run(PipelineInputs(task_text="t"))
    state.close()

    assert report.status == RunStatus.FAILED
    report_path = Path(report.artifact_dir) / "report.json"
    assert report_path.exists()
    data = json.loads(report_path.read_text(encoding="utf-8"))
    assert data["status"] == "failed"

    failure_files = list((Path(report.artifact_dir) / "failures").glob("plan*.txt"))
    assert failure_files, "expected a persisted plan failure artifact"
