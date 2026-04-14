"""Shared pytest helpers."""

from __future__ import annotations

import subprocess
from pathlib import Path


def git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True)


def init_repo(path: Path) -> None:
    """Initialise a tiny git repo under ``path`` with frontend+backend scaffolding."""
    path.mkdir(parents=True, exist_ok=True)
    git("init", "-q", "-b", "main", cwd=path)
    git("config", "user.email", "t@example.com", cwd=path)
    git("config", "user.name", "Test", cwd=path)

    (path / "frontend").mkdir()
    (path / "backend").mkdir()
    (path / "frontend" / "index.tsx").write_text("// fe\n", encoding="utf-8")
    (path / "backend" / "main.go").write_text("// be\n", encoding="utf-8")
    (path / "README.md").write_text("# test\n", encoding="utf-8")

    git("add", "-A", cwd=path)
    git("commit", "-q", "-m", "initial", cwd=path)
