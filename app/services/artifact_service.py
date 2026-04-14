"""Per-run artifact directory management."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..models import Owner


@dataclass
class RunArtifacts:
    root: Path

    def __post_init__(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    @property
    def run_log(self) -> Path:
        return self.root / "run.log"

    @property
    def plan_dir(self) -> Path:
        p = self.root / "plan"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def ssh_dir(self) -> Path:
        p = self.root / "ssh"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def failures_dir(self) -> Path:
        p = self.root / "failures"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def report_path(self) -> Path:
        return self.root / "report.json"

    def iteration_dir(self, iteration: int) -> Path:
        p = self.root / "iterations" / f"{iteration:02d}"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def worker_dir(self, iteration: int, owner: Owner) -> Path:
        p = self.iteration_dir(iteration) / "workers" / owner.value
        p.mkdir(parents=True, exist_ok=True)
        return p

    def checks_dir(self, iteration: int) -> Path:
        p = self.iteration_dir(iteration) / "checks"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def review_dir(self, iteration: int) -> Path:
        p = self.iteration_dir(iteration) / "review"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @staticmethod
    def write_text(path: Path, content: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path
