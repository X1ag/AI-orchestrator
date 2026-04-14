"""T4: newly created (untracked) files appear in the reviewer's diff."""

from __future__ import annotations

from pathlib import Path

from app.models import Owner
from app.pipeline import PipelineInputs

from .harness import approved, build_pipeline, ensure_repo, simple_plan


def test_untracked_new_file_in_reviewer_diff(tmp_path: Path) -> None:
    repo = ensure_repo(tmp_path)

    magic = "THIS_IS_BRAND_NEW_CONTENT_XYZ"

    def edit_fe(root: Path) -> None:
        (root / "frontend" / "new_component.tsx").write_text(
            f"export const X = 1; // {magic}\n", encoding="utf-8"
        )

    def edit_be(root: Path) -> None:
        (root / "backend" / "main.go").write_text("// be v2\n", encoding="utf-8")

    pipeline, state, reviewer, _ = build_pipeline(
        repo=repo,
        artifacts_root=tmp_path / "art",
        plan=simple_plan(),
        reviews=[approved()],
        worker_effects={Owner.FRONTEND: edit_fe, Owner.BACKEND: edit_be},
    )

    pipeline.run(PipelineInputs(task_text="t"))
    state.close()

    assert reviewer.calls, "reviewer should have been called"
    diff_sent = reviewer.calls[0]["diff"]
    changed = reviewer.calls[0]["changed_files"]

    assert "frontend/new_component.tsx" in changed
    # The synthesized new-file diff must carry the actual content.
    assert magic in diff_sent
    assert "new file mode 100644" in diff_sent
    assert "--- /dev/null" in diff_sent
