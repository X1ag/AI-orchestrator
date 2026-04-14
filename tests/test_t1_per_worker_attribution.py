"""T1: per-worker change attribution never cross-contaminates."""

from __future__ import annotations

from pathlib import Path

from app.models import Owner
from app.pipeline import PipelineInputs

from .harness import approved, build_pipeline, ensure_repo, simple_plan


def test_second_worker_delta_excludes_first_worker_edits(tmp_path: Path) -> None:
    repo = ensure_repo(tmp_path)

    def edit_fe(root: Path) -> None:
        (root / "frontend" / "index.tsx").write_text("// fe changed\n", encoding="utf-8")

    def edit_be(root: Path) -> None:
        (root / "backend" / "main.go").write_text("// be changed\n", encoding="utf-8")

    pipeline, state, _, worker_runner = build_pipeline(
        repo=repo,
        artifacts_root=tmp_path / "art",
        plan=simple_plan(),
        reviews=[approved()],
        worker_effects={Owner.FRONTEND: edit_fe, Owner.BACKEND: edit_be},
    )

    pipeline.run(PipelineInputs(task_text="t"))

    import json as _json
    rows = list(
        state._conn.execute(  # type: ignore[attr-defined]
            "SELECT owner, changed_files_json FROM worker_executions ORDER BY id;"
        ).fetchall()
    )
    state.close()
    assert len(rows) == 2
    by_owner = {r["owner"]: _json.loads(r["changed_files_json"]) for r in rows}
    assert by_owner["frontend"] == ["frontend/index.tsx"]
    assert by_owner["backend"] == ["backend/main.go"]
