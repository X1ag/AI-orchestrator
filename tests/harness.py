"""Test harness: build a Pipeline with a real git repo and pluggable fakes.

Each phase is backed by a callable we control from the test, so we can
simulate approved reviews, needs_changes, integration-only reviews, launch
failures, and worker edits — without touching the network or real CLIs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from app.adapters.git_adapter import GitAdapter
from app.config import (
    AdapterCliConfig,
    AppConfig,
    ChecksConfig,
    CheckSpec,
    EnvironmentsConfig,
    OrchestratorConfig,
    ScopeConfig,
)
from app.models import (
    BlockingIssue,
    ChecksReport,
    Owner,
    Plan,
    Review,
    WorkerExecution,
)
from app.pipeline import Pipeline
from app.services.artifact_service import RunArtifacts
from app.state_store import StateStore

from .conftest import init_repo


def make_config(
    *,
    repo: Path,
    artifacts_root: Path,
    max_iterations: int = 3,
    require_clean_repo: bool = True,
) -> AppConfig:
    return AppConfig(
        orchestrator=OrchestratorConfig(
            repo_root=repo,
            artifacts_dir=artifacts_root / "artifacts",
            state_db=artifacts_root / "state.sqlite3",
            max_iterations=max_iterations,
            default_branch="main",
            scopes=ScopeConfig(frontend=["frontend/**"], backend=["backend/**"]),
            adapters=AdapterCliConfig(),
            require_clean_repo=require_clean_repo,
        ),
        checks=ChecksConfig(
            checks=[
                CheckSpec(name="noop", cwd=".", argv=["true"], scope="always", timeout_sec=5),
            ],
        ),
        environments=EnvironmentsConfig(environments=[]),
    )


@dataclass
class FakePlanner:
    plan_obj: Plan

    def plan(self, *, task_id: str, task_text: str, repo_context: dict, retries: int = 1) -> Plan:  # noqa: ARG002
        return self.plan_obj


@dataclass
class FakeReviewer:
    reviews: list[Review]
    _idx: int = 0
    calls: list[dict[str, Any]] = field(default_factory=list)

    def review(self, **payload: Any) -> Review:
        self.calls.append(payload)
        if self._idx >= len(self.reviews):
            return self.reviews[-1]
        r = self.reviews[self._idx]
        self._idx += 1
        return r

    @staticmethod
    def issues_by_owner(review: Review) -> dict[Owner, list[BlockingIssue]]:
        grouped = {Owner.FRONTEND: [], Owner.BACKEND: [], Owner.INTEGRATION: []}
        for i in review.blocking_issues:
            grouped[i.owner].append(i)
        return grouped


class FakeChecks:
    def run_checks(self, *_args, **_kwargs) -> ChecksReport:
        return ChecksReport(results=[])


@dataclass
class FakeWorkerRunner:
    """Worker runner that calls a user-supplied effect to mutate the repo.

    The effect is invoked between taking ``pre_snapshot`` and the real git
    snapshot that produces ``post``, so the runner's own delta logic still
    exercises the real code paths on the real repo.
    """

    git: GitAdapter
    artifacts: RunArtifacts
    scopes: dict[Owner, list[str]]
    effects: dict[Owner, Callable[[Path], None]] = field(default_factory=dict)
    # B1: lets a test simulate a worker exiting non-zero.
    returncodes: dict[Owner, int] = field(default_factory=dict)

    def run(
        self,
        *,
        iteration: int,
        owner: Owner,
        prompt: str,
        pre_snapshot: dict[str, str],
        working_dir: Path,
    ) -> tuple[WorkerExecution, dict[str, str]]:
        # Write worker artifacts for realism.
        wdir = self.artifacts.worker_dir(iteration, owner)
        (wdir / "prompt.md").write_text(prompt, encoding="utf-8")
        raw = wdir / "raw.txt"
        raw.write_text("fake-worker-run", encoding="utf-8")

        effect = self.effects.get(owner)
        if effect:
            effect(working_dir)

        post = self.git.snapshot_state()
        changed = GitAdapter.delta(pre_snapshot, post)
        out_of_scope = self._out_of_scope(owner, changed)

        rc = self.returncodes.get(owner, 0)
        execution = WorkerExecution(
            owner=owner,
            prompt=prompt,
            working_dir=str(working_dir),
            raw_output_path=str(raw),
            changed_files=changed,
            out_of_scope_files=out_of_scope,
            returncode=rc,
            ok=(rc == 0) and not out_of_scope,
        )
        if out_of_scope:
            from app.services.worker_runner import ScopeViolation
            raise ScopeViolation(owner, out_of_scope)
        return execution, post

    def _out_of_scope(self, owner: Owner, changed: list[str]) -> list[str]:
        if owner == Owner.INTEGRATION:
            return []
        patterns = self.scopes.get(owner, [])
        import fnmatch
        def _matches(path: str) -> bool:
            for pattern in patterns:
                simple = pattern.replace("**", "*")
                if fnmatch.fnmatch(path, simple):
                    return True
                if pattern.endswith("/**") and path.startswith(pattern[:-3]):
                    return True
            return False
        return [p for p in changed if not _matches(p)]


def build_pipeline(
    *,
    repo: Path,
    artifacts_root: Path,
    plan: Plan,
    reviews: list[Review],
    worker_effects: Optional[dict[Owner, Callable[[Path], None]]] = None,
    worker_returncodes: Optional[dict[Owner, int]] = None,
    max_iterations: int = 3,
    require_clean_repo: bool = True,
) -> tuple[Pipeline, StateStore, FakeReviewer, FakeWorkerRunner]:
    config = make_config(
        repo=repo,
        artifacts_root=artifacts_root,
        max_iterations=max_iterations,
        require_clean_repo=require_clean_repo,
    )
    state = StateStore(db_path=config.orchestrator.state_db)
    pipeline = Pipeline(config=config, state=state)

    pipeline.planner = FakePlanner(plan_obj=plan)
    reviewer = FakeReviewer(reviews=reviews)
    pipeline.reviewer = reviewer
    pipeline.checks = FakeChecks()

    worker_runner = FakeWorkerRunner(
        git=pipeline.git,
        artifacts=pipeline.artifacts,
        scopes={
            Owner.FRONTEND: ["frontend/**"],
            Owner.BACKEND: ["backend/**"],
        },
        effects=worker_effects or {},
        returncodes=worker_returncodes or {},
    )
    pipeline.worker_runner = worker_runner
    return pipeline, state, reviewer, worker_runner


def simple_plan() -> Plan:
    return Plan(
        task_id="t1",
        summary="s",
        frontend_needed=True,
        backend_needed=True,
        frontend_prompt="fe",
        backend_prompt="be",
        acceptance_criteria=["x"],
        checks=["noop"],
    )


def approved() -> Review:
    return Review(status="approved", blocking_issues=[], notes=[])


def needs(owners: list[Owner], *, id_prefix: str = "I") -> Review:
    issues = [
        BlockingIssue(
            id=f"{id_prefix}{idx}",
            owner=owner,
            summary="fix",
            fix_prompt="do it",
        )
        for idx, owner in enumerate(owners, start=1)
    ]
    return Review(status="needs_changes", blocking_issues=issues, notes=[])


def ensure_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    init_repo(repo)
    return repo
