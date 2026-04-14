"""N1: when the run touched nothing, the reviewer diff must be empty.

A no-op iteration on a (possibly dirty) repo must not leak pre-existing
dirtiness back to the reviewer by falling back to the full ``git diff``.
"""

from __future__ import annotations

from pathlib import Path

from app.adapters.git_adapter import GitAdapter
from app.pipeline import PipelineInputs

from .conftest import init_repo
from .harness import approved, build_pipeline, ensure_repo, simple_plan


def test_empty_limit_to_yields_empty_diff(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    # Add pre-existing dirt that would show up in a full repo diff.
    (repo / "leftover.txt").write_text("stale dirt\n", encoding="utf-8")
    (repo / "frontend" / "index.tsx").write_text("// dirty local change\n", encoding="utf-8")

    git = GitAdapter(repo_root=repo)
    assert git.diff(since_ref=git.head_sha(), include_untracked=True, limit_to=[]) == ""


def test_noop_iteration_does_not_leak_dirt_into_reviewer(tmp_path: Path) -> None:
    repo = ensure_repo(tmp_path)
    # Pre-existing dirt BEFORE the pipeline starts.
    (repo / "leftover.txt").write_text("stale dirt\n", encoding="utf-8")

    # Workers run but don't edit anything → empty run delta.
    pipeline, state, reviewer, _ = build_pipeline(
        repo=repo,
        artifacts_root=tmp_path / "art",
        plan=simple_plan(),
        reviews=[approved()],
        worker_effects={},  # no-op workers
        require_clean_repo=False,
    )

    pipeline.run(PipelineInputs(task_text="t"))
    state.close()

    assert reviewer.calls, "reviewer must have been called on the first iteration"
    call = reviewer.calls[0]
    assert call["changed_files"] == []
    assert call["diff"] == "", (
        "no-op iteration must send an empty diff to the reviewer, not the "
        "full repo diff"
    )
