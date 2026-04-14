"""B2: a mode-only change (chmod +x) on a tracked file is part of the worker delta."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

from app.adapters.git_adapter import GitAdapter

from .conftest import init_repo


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX exec-bit semantics only")
def test_chmod_plus_x_is_detected_in_delta(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    git = GitAdapter(repo_root=repo)

    target = repo / "backend" / "main.go"
    assert target.exists()

    pre = git.snapshot_state()

    # Pure mode change: add execute bit, keep contents identical.
    current = target.stat().st_mode
    os.chmod(target, current | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    post = git.snapshot_state()
    delta = GitAdapter.delta(pre, post)
    assert "backend/main.go" in delta, (
        "snapshot_state must reflect executable-bit changes so scope "
        "enforcement cannot be bypassed with a chmod-only edit"
    )

    # And the delta value reflects the git-canonical mode string.
    assert "mode=100755" in post["backend/main.go"]
    assert "mode=100644" in pre["backend/main.go"]
