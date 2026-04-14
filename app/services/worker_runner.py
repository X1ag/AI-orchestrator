"""Run a Claude worker for a specific owner and validate scope.

Per-worker change attribution is driven by the **pipeline**: the pipeline
takes a ``pre`` state snapshot before calling :meth:`WorkerRunner.run` and
then lets the runner compute its own ``post`` snapshot. The delta between
the two snapshots is *this worker's* changed-files set — not any previous
worker's, not any pre-existing dirtiness (B1, B3).
"""

from __future__ import annotations

import fnmatch
import json
from dataclasses import dataclass
from pathlib import Path

from ..adapters.claude_adapter import ClaudeAdapter
from ..adapters.git_adapter import GitAdapter, StateSnapshot
from ..models import Owner, WorkerExecution
from ..services.artifact_service import RunArtifacts
from ..utils.logging_utils import get_logger


log = get_logger(__name__)


class ScopeViolation(RuntimeError):
    def __init__(self, owner: Owner, out_of_scope: list[str]):
        self.owner = owner
        self.out_of_scope = out_of_scope
        super().__init__(
            f"worker {owner.value!r} modified files outside its scope: {out_of_scope!r}"
        )


@dataclass
class WorkerRunner:
    claude: ClaudeAdapter
    git: GitAdapter
    artifacts: RunArtifacts
    scopes: dict[Owner, list[str]]

    def run(
        self,
        *,
        iteration: int,
        owner: Owner,
        prompt: str,
        pre_snapshot: StateSnapshot,
        working_dir: Path,
    ) -> tuple[WorkerExecution, StateSnapshot]:
        """Run the worker, compute its own delta, enforce scope.

        Returns a pair ``(execution, post_snapshot)``. The pipeline uses
        ``post_snapshot`` as ``pre_snapshot`` for the next worker in the
        same iteration.
        """
        worker_dir = self.artifacts.worker_dir(iteration, owner)
        prompt_file = worker_dir / "prompt.md"
        prompt_file.write_text(prompt, encoding="utf-8")

        log.info(
            "worker-run: owner=%s iteration=%d cwd=%s prompt_bytes=%d",
            owner.value, iteration, working_dir, len(prompt),
        )

        result = self.claude.run_worker(prompt_file=prompt_file, working_dir=working_dir)
        raw_path = worker_dir / "raw.txt"
        raw_path.write_text(
            f"# returncode: {result.returncode}\n# --- stdout ---\n"
            + (result.stdout or "")
            + "\n# --- stderr ---\n"
            + (result.stderr or ""),
            encoding="utf-8",
        )

        post_snapshot = self.git.snapshot_state()
        changed = GitAdapter.delta(pre_snapshot, post_snapshot)
        out_of_scope = self._find_out_of_scope(owner, changed)

        (worker_dir / "changed_files.json").write_text(
            json.dumps({"changed": changed, "out_of_scope": out_of_scope}, indent=2),
            encoding="utf-8",
        )

        exec_record = WorkerExecution(
            owner=owner,
            prompt=prompt,
            working_dir=str(working_dir),
            raw_output_path=str(raw_path),
            changed_files=changed,
            out_of_scope_files=out_of_scope,
            returncode=result.returncode,
            ok=result.ok and not out_of_scope,
        )

        if out_of_scope:
            log.error("scope violation by %s: %s", owner.value, out_of_scope)
            raise ScopeViolation(owner, out_of_scope)

        return exec_record, post_snapshot

    def _find_out_of_scope(self, owner: Owner, changed_files: list[str]) -> list[str]:
        if owner == Owner.INTEGRATION:
            return []
        patterns = self.scopes.get(owner, [])
        if not patterns:
            return list(changed_files)
        return [path for path in changed_files if not _matches_any(path, patterns)]


def _matches_any(path: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if pattern.endswith("/**"):
            prefix = pattern[:-3]
            if path == prefix[:-1] or path.startswith(prefix):
                return True
        simple = pattern.replace("**", "*")
        if fnmatch.fnmatch(path, simple):
            return True
    return False
