"""WorkerRunner scope enforcement + per-worker snapshot isolation."""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.adapters.git_adapter import GitAdapter
from app.models import Owner
from app.services.artifact_service import RunArtifacts
from app.services.worker_runner import ScopeViolation, WorkerRunner
from app.utils.shell import ShellResult

from .conftest import init_repo


def _sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def _runner(tmp_path: Path, repo: Path) -> WorkerRunner:
    claude = MagicMock()
    claude.run_worker.return_value = ShellResult(
        argv=["claude"], returncode=0, stdout="ok", stderr="", cwd=str(repo)
    )
    return WorkerRunner(
        claude=claude,
        git=GitAdapter(repo_root=repo),
        artifacts=RunArtifacts(root=tmp_path / "run"),
        scopes={
            Owner.FRONTEND: ["frontend/**"],
            Owner.BACKEND: ["backend/**"],
        },
    )


def test_in_scope_changes_are_accepted(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    runner = _runner(tmp_path, repo)
    pre = runner.git.snapshot_state()

    # Frontend worker modifies frontend/ file.
    (repo / "frontend" / "index.tsx").write_text("// fe v2\n", encoding="utf-8")

    execution, post = runner.run(
        iteration=1,
        owner=Owner.FRONTEND,
        prompt="fe",
        pre_snapshot=pre,
        working_dir=repo,
    )
    assert execution.ok is True
    assert execution.changed_files == ["frontend/index.tsx"]
    assert execution.out_of_scope_files == []
    # Post snapshot reflects the edit.
    assert post["frontend/index.tsx"] != pre["frontend/index.tsx"]


def test_out_of_scope_changes_raise(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    runner = _runner(tmp_path, repo)
    pre = runner.git.snapshot_state()

    # Frontend worker "misbehaves" and edits backend/main.go.
    (repo / "backend" / "main.go").write_text("// be v2\n", encoding="utf-8")

    with pytest.raises(ScopeViolation) as exc_info:
        runner.run(
            iteration=1,
            owner=Owner.FRONTEND,
            prompt="fe",
            pre_snapshot=pre,
            working_dir=repo,
        )
    assert exc_info.value.out_of_scope == ["backend/main.go"]


def test_integration_owner_bypasses_scope(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    runner = _runner(tmp_path, repo)
    pre = runner.git.snapshot_state()

    (repo / "frontend" / "index.tsx").write_text("// fe\n// v2\n", encoding="utf-8")
    (repo / "backend" / "main.go").write_text("// be\n// v2\n", encoding="utf-8")

    execution, _ = runner.run(
        iteration=1,
        owner=Owner.INTEGRATION,
        prompt="ig",
        pre_snapshot=pre,
        working_dir=repo,
    )
    assert execution.out_of_scope_files == []
    assert set(execution.changed_files) == {"frontend/index.tsx", "backend/main.go"}
