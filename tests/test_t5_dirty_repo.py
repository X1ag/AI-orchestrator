"""T5: pre-existing dirty repo is rejected upfront and never blamed on workers."""

from __future__ import annotations

from pathlib import Path

from app.models import RunStatus
from app.pipeline import PipelineInputs

from .harness import approved, build_pipeline, ensure_repo, simple_plan


def test_dirty_repo_is_rejected_at_preflight(tmp_path: Path) -> None:
    repo = ensure_repo(tmp_path)
    # Create pre-existing dirt (an unrelated untracked file) before the pipeline runs.
    (repo / "leftover.txt").write_text("stale dirt\n", encoding="utf-8")

    pipeline, state, reviewer, _ = build_pipeline(
        repo=repo,
        artifacts_root=tmp_path / "art",
        plan=simple_plan(),
        reviews=[approved()],
        require_clean_repo=True,
    )

    report = pipeline.run(PipelineInputs(task_text="t"))
    state.close()

    assert report.status == RunStatus.FAILED
    assert "uncommitted" in (report.message or "").lower() or "preflight" in (report.message or "").lower()
    # Reviewer must not have been called.
    assert reviewer.calls == []

    failure_files = list((Path(report.artifact_dir) / "failures").glob("preflight*.txt"))
    assert failure_files


def test_dirty_repo_guard_can_be_disabled(tmp_path: Path) -> None:
    """When the guard is off, pre-existing dirt exists at snapshot time and
    is therefore already baked into the *initial* snapshot, so it is NOT
    attributed to any worker."""
    repo = ensure_repo(tmp_path)
    (repo / "leftover.txt").write_text("stale dirt\n", encoding="utf-8")

    from app.models import Owner

    def edit_fe(root: Path) -> None:
        (root / "frontend" / "index.tsx").write_text("// fe v2\n", encoding="utf-8")

    pipeline, state, _, _ = build_pipeline(
        repo=repo,
        artifacts_root=tmp_path / "art",
        plan=simple_plan(),
        reviews=[approved()],
        worker_effects={Owner.FRONTEND: edit_fe},
        require_clean_repo=False,
    )

    pipeline.run(PipelineInputs(task_text="t"))

    import json as _json
    rows = list(
        state._conn.execute(  # type: ignore[attr-defined]
            "SELECT owner, changed_files_json FROM worker_executions ORDER BY id;"
        ).fetchall()
    )
    state.close()
    by_owner = {r["owner"]: _json.loads(r["changed_files_json"]) for r in rows}
    # leftover.txt must NOT appear in any worker's changed_files.
    for owner, files in by_owner.items():
        assert "leftover.txt" not in files, (
            f"owner {owner} was wrongly attributed pre-existing dirt: {files}"
        )
