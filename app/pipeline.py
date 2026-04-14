"""Main pipeline: plan → work → check → review → (fix-loop | deploy).

Error-handling contract (B4): every phase call is wrapped in a ``try`` that
catches ``ShellError`` and any other ``Exception``, persists a failure
artifact under ``<run>/failures/``, and funnels the run through
:meth:`Pipeline._fail` so the SQLite row and ``report.json`` are always
written consistently.

Change-attribution contract (B1/B3): the pipeline refuses to start on a
dirty repo and snapshots content hashes between workers so each worker's
delta is exactly its own edits. The aggregate run delta is
``delta(initial_snapshot, final_snapshot)``.

Integration-only reviews (B2): if a review comes back ``needs_changes`` but
has no actionable frontend/backend issues, the pipeline fails fast with a
clear message rather than spinning iterations.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .adapters.checks_adapter import ChecksAdapter
from .adapters.claude_adapter import ClaudeAdapter
from .adapters.codex_adapter import CodexAdapter
from .adapters.git_adapter import GitAdapter, StateSnapshot
from .adapters.ssh_adapter import ProductionDeployForbidden, SshAdapter
from .config import AppConfig
from .models import (
    BlockingIssue,
    ChecksReport,
    Owner,
    Plan,
    Review,
    RunReport,
    RunStatus,
)
from .services.artifact_service import RunArtifacts
from .services.planner import PlannerService, PlanParseError
from .services.reviewer import ReviewerService, ReviewParseError
from .services.worker_runner import ScopeViolation, WorkerRunner
from .state_store import StateStore
from .utils.json_utils import dump_pretty
from .utils.logging_utils import attach_run_file_handler, detach_handler, get_logger
from .utils.shell import ShellError


log = get_logger(__name__)


class UnroutableReviewError(RuntimeError):
    """Review returned ``needs_changes`` with no actionable frontend/backend issues."""


class DirtyRepoError(RuntimeError):
    """Pipeline refuses to start because the target repo has uncommitted changes."""


class WorkerExecutionFailed(RuntimeError):
    """A worker process exited non-zero (or otherwise signalled ``ok=False``).

    Raised by :meth:`Pipeline._run_workers` so that a failed worker can never
    be silently fed into the reviewer as if it had succeeded. Funnelled
    through ``_fail_phase`` to produce a persisted FAILED run.
    """

    def __init__(self, owner: Owner, returncode: int, raw_output_path: str):
        self.owner = owner
        self.returncode = returncode
        self.raw_output_path = raw_output_path
        super().__init__(
            f"worker {owner.value!r} exited non-zero (rc={returncode}); "
            f"see {raw_output_path}"
        )


@dataclass
class PipelineInputs:
    task_text: str
    deploy_env: Optional[str] = None


class Pipeline:
    """One-shot pipeline for a single task. Not reusable — construct per run."""

    def __init__(self, config: AppConfig, state: StateStore) -> None:
        self.config = config
        self.state = state
        self.run_id = f"run-{uuid.uuid4().hex[:12]}"
        self.task_id = f"task-{uuid.uuid4().hex[:12]}"

        self.artifacts = RunArtifacts(
            root=(config.orchestrator.artifacts_dir / self.run_id).resolve()
        )

        self.git = GitAdapter(repo_root=config.orchestrator.repo_root)
        self.codex = CodexAdapter(
            plan_argv=config.orchestrator.adapters.codex_plan,
            review_argv=config.orchestrator.adapters.codex_review,
            cwd=config.orchestrator.repo_root,
        )
        self.claude = ClaudeAdapter(
            worker_argv=config.orchestrator.adapters.claude_worker,
        )
        self.checks = ChecksAdapter(repo_root=config.orchestrator.repo_root)
        self.planner = PlannerService(codex=self.codex, artifacts=self.artifacts)
        self.reviewer = ReviewerService(codex=self.codex, artifacts=self.artifacts)
        self.worker_runner = WorkerRunner(
            claude=self.claude,
            git=self.git,
            artifacts=self.artifacts,
            scopes={
                Owner.FRONTEND: config.orchestrator.scopes.frontend,
                Owner.BACKEND: config.orchestrator.scopes.backend,
            },
        )

        self._initial_snapshot: Optional[StateSnapshot] = None
        self._current_snapshot: Optional[StateSnapshot] = None
        self._log_handler = None

    # ------------------------------------------------------------------
    # Public entrypoint
    # ------------------------------------------------------------------

    def run(self, inputs: PipelineInputs) -> RunReport:
        self._log_handler = attach_run_file_handler(log, self.artifacts.run_log)
        try:
            return self._run_inner(inputs)
        finally:
            detach_handler(self._log_handler)

    # ------------------------------------------------------------------
    # Inner loop
    # ------------------------------------------------------------------

    def _run_inner(self, inputs: PipelineInputs) -> RunReport:
        log.info("task accepted: run_id=%s task_id=%s", self.run_id, self.task_id)
        self.state.create_task(self.task_id, inputs.task_text)
        self.state.create_run(self.run_id, self.task_id, self.artifacts.root)
        self.state.record_artifact(self.run_id, "run_log", self.artifacts.run_log)

        # ---- Preflight: git baseline + dirty-repo guard -----------------
        try:
            baseline_sha = self.git.head_sha()
            if self.config.orchestrator.require_clean_repo and self.git.is_dirty():
                dirty = self.git.dirty_files()
                raise DirtyRepoError(
                    "repository has uncommitted changes; commit or stash before running "
                    f"(examples: {dirty[:5]})"
                )
            self._initial_snapshot = self.git.snapshot_state()
            self._current_snapshot = dict(self._initial_snapshot)
        except (ShellError, DirtyRepoError, Exception) as exc:
            return self._fail_phase("preflight", f"failed preflight: {exc}")

        # ---- Plan --------------------------------------------------------
        self.state.update_run(self.run_id, status=RunStatus.PLANNING.value)
        try:
            plan = self.planner.plan(
                task_id=self.task_id,
                task_text=inputs.task_text,
                repo_context={
                    "repo_root": str(self.config.orchestrator.repo_root),
                    "default_branch": self.config.orchestrator.default_branch,
                    "baseline_sha": baseline_sha,
                    "frontend_scope": self.config.orchestrator.scopes.frontend,
                    "backend_scope": self.config.orchestrator.scopes.backend,
                },
                retries=self.config.orchestrator.planner_retries,
            )
        except PlanParseError as exc:
            return self._fail_phase("plan", f"planner failed: {exc}")
        except Exception as exc:  # noqa: BLE001
            return self._fail_phase("plan", f"planner crashed: {exc}")

        self.state.record_artifact(self.run_id, "plan", self.artifacts.plan_dir / "plan.json")
        log.info(
            "plan created: frontend=%s backend=%s checks=%d",
            plan.frontend_needed, plan.backend_needed, len(plan.checks),
        )

        # ---- Iterative work/review loop ---------------------------------
        review: Optional[Review] = None
        iteration = 0
        max_it = self.config.orchestrator.max_iterations
        last_checks: Optional[ChecksReport] = None

        for iteration in range(1, max_it + 1):
            self.state.record_iteration(self.run_id, iteration, "working")
            self.state.update_run(self.run_id, status=RunStatus.WORKING.value, iterations=iteration)

            # --- Workers
            try:
                changed_by_owner = self._run_workers(plan, review, iteration)
            except ScopeViolation as exc:
                return self._fail_phase("workers", f"scope violation: {exc}")
            except WorkerExecutionFailed as exc:
                return self._fail_phase(
                    "workers", f"worker execution failed: {exc}"
                )
            except UnroutableReviewError as exc:
                # Raised from _assign_prompts when review needs_changes but nothing is routable.
                return self._fail_phase("workers", f"unroutable review: {exc}")
            except Exception as exc:  # noqa: BLE001
                return self._fail_phase("workers", f"worker phase crashed: {exc}")

            active_scopes = {owner.value for owner in changed_by_owner}

            # --- Checks (B4: launch failure → failed CheckResult, not raise)
            self.state.record_iteration(self.run_id, iteration, "checking")
            self.state.update_run(self.run_id, status=RunStatus.CHECKING.value)
            try:
                last_checks = self.checks.run_checks(
                    self.config.checks.checks,
                    active_scopes=active_scopes,
                    logs_dir=self.artifacts.checks_dir(iteration),
                )
            except Exception as exc:  # noqa: BLE001
                return self._fail_phase(f"checks/iter-{iteration:02d}", f"checks crashed: {exc}")
            log.info("checks: all_ok=%s\n%s", last_checks.all_ok, last_checks.summary())

            # --- Diff + changed files (run-aggregate, excluding initial dirt)
            try:
                run_changed = GitAdapter.delta(
                    self._initial_snapshot or {}, self._current_snapshot or {}
                )
                # N1: pass the list verbatim. If the run touched nothing,
                # ``run_changed`` is [] and GitAdapter.diff returns "".
                # Do NOT collapse [] to None — that would ask for the full
                # repo diff and leak pre-existing dirt back to the reviewer.
                diff_text = self.git.diff(
                    since_ref=baseline_sha,
                    include_untracked=True,
                    limit_to=run_changed,
                )
            except Exception as exc:  # noqa: BLE001
                return self._fail_phase(f"diff/iter-{iteration:02d}", f"diff failed: {exc}")
            diff_path = self.artifacts.iteration_dir(iteration) / "diff.patch"
            diff_path.write_text(diff_text, encoding="utf-8")
            self.state.record_artifact(self.run_id, "diff", diff_path)

            # --- Review
            self.state.record_iteration(self.run_id, iteration, "reviewing")
            self.state.update_run(self.run_id, status=RunStatus.REVIEWING.value)
            try:
                review = self.reviewer.review(
                    iteration=iteration,
                    task_text=inputs.task_text,
                    acceptance_criteria=plan.acceptance_criteria,
                    changed_files=run_changed,
                    diff=diff_text,
                    checks_report=last_checks,
                    retries=self.config.orchestrator.reviewer_retries,
                )
            except ReviewParseError as exc:
                return self._fail_phase(f"review/iter-{iteration:02d}", f"reviewer failed: {exc}")
            except Exception as exc:  # noqa: BLE001
                return self._fail_phase(f"review/iter-{iteration:02d}", f"reviewer crashed: {exc}")

            self.state.record_review(
                self.run_id, iteration, review.status, review.model_dump()
            )
            self.state.record_artifact(
                self.run_id,
                "review",
                self.artifacts.review_dir(iteration) / "review.json",
            )

            if review.approved:
                log.info("review approved on iteration %d", iteration)
                break

            # Fix-loop: validate that we have something routable. If only
            # integration issues, bail out with a specific error (B2).
            if not _has_routable_issues(review):
                return self._fail_phase(
                    "workers",
                    "review requested changes but all blocking issues are non-routable "
                    "(owner=integration or empty). Human intervention required.",
                )

            log.info(
                "review requested %d blocking issue(s); entering fix-loop",
                len(review.blocking_issues),
            )
        else:
            # Loop completed without break → max iterations exhausted.
            return self._finalise(
                status=RunStatus.MAX_ITERATIONS,
                review=review,
                iteration=iteration,
                message=f"max_iterations={max_it} reached without approval",
            )

        # ---- Optional staging deploy ------------------------------------
        if inputs.deploy_env:
            try:
                self._deploy_staging(inputs.deploy_env)
            except ProductionDeployForbidden as exc:
                return self._fail_phase("deploy", f"deploy refused: {exc}")
            except Exception as exc:  # noqa: BLE001
                return self._fail_phase("deploy", f"staging deploy failed: {exc}")

        status = RunStatus.DEPLOYED if inputs.deploy_env else RunStatus.APPROVED
        return self._finalise(status=status, review=review, iteration=iteration)

    # ------------------------------------------------------------------
    # Phase helpers
    # ------------------------------------------------------------------

    def _run_workers(
        self,
        plan: Plan,
        previous_review: Optional[Review],
        iteration: int,
    ) -> dict[Owner, list[str]]:
        """Run frontend/backend workers for this iteration.

        Each worker is snapshotted independently (B1): we take a ``pre``
        snapshot right before it runs and let the runner compute the ``post``.
        Worker N's delta = delta(pre, post), never polluted by worker N-1's
        edits or by pre-existing dirt (because initial_snapshot already held
        that dirt at run start).
        """
        assignments = self._assign_prompts(plan, previous_review, iteration)
        changed_by_owner: dict[Owner, list[str]] = {}

        working_dir = self.config.orchestrator.repo_root  # MVP: in-place mode.

        for owner, prompt in assignments.items():
            pre = self._current_snapshot or self.git.snapshot_state()
            execution, post = self.worker_runner.run(
                iteration=iteration,
                owner=owner,
                prompt=prompt,
                pre_snapshot=pre,
                working_dir=working_dir,
            )
            self._current_snapshot = post
            self.state.record_worker(
                self.run_id,
                iteration,
                owner.value,
                execution.returncode,
                execution.ok,
                execution.changed_files,
                execution.out_of_scope_files,
                execution.raw_output_path,
            )
            self.state.record_artifact(
                self.run_id,
                "worker_raw",
                Path(execution.raw_output_path),
            )
            # B1: a non-zero worker exit must not be review-invisible. Scope
            # violations already raise inside WorkerRunner; here we cover the
            # "worker crashed / exited != 0" case and fail the iteration.
            if not execution.ok and not execution.out_of_scope_files:
                raise WorkerExecutionFailed(
                    owner=owner,
                    returncode=execution.returncode,
                    raw_output_path=execution.raw_output_path,
                )
            if execution.changed_files:
                changed_by_owner[owner] = execution.changed_files

        return changed_by_owner

    def _assign_prompts(
        self,
        plan: Plan,
        previous_review: Optional[Review],
        iteration: int,
    ) -> dict[Owner, str]:
        """Decide which workers to run and with what prompt.

        On a fix-loop, refuses to produce an empty assignment when the review
        only contains non-routable (integration / unknown) issues (B2).
        """
        if previous_review is None or previous_review.approved:
            assignments: dict[Owner, str] = {}
            if plan.frontend_needed and plan.frontend_prompt:
                assignments[Owner.FRONTEND] = plan.frontend_prompt
            if plan.backend_needed and plan.backend_prompt:
                assignments[Owner.BACKEND] = plan.backend_prompt
            return assignments

        grouped = ReviewerService.issues_by_owner(previous_review)
        assignments = {}
        for owner in (Owner.FRONTEND, Owner.BACKEND):
            issues = grouped.get(owner, [])
            if issues:
                assignments[owner] = _compose_fix_prompt(owner, issues, iteration)

        if not assignments:
            raise UnroutableReviewError(
                "review needs_changes but no blocking issue is owned by frontend or backend; "
                f"owners present: {[i.owner.value for i in previous_review.blocking_issues]}"
            )
        return assignments

    def _deploy_staging(self, env_name: str) -> None:
        env = self.config.environments.get(env_name)
        if env.kind != "staging":
            raise ProductionDeployForbidden(
                f"refusing to deploy to non-staging environment {env_name!r} (kind={env.kind})"
            )
        ssh = SshAdapter(env=env)
        self.state.update_run(self.run_id, status=RunStatus.DEPLOYING.value)
        log.info("staging deploy starting: env=%s", env_name)
        for cmd in env.allowlist:
            result, log_path = ssh.execute(cmd, logs_dir=self.artifacts.ssh_dir)
            self.state.record_artifact(self.run_id, "ssh_log", log_path)
            if not result.ok:
                raise RuntimeError(f"staging command failed (rc={result.returncode}): {cmd}")
        log.info("staging deploy finished: env=%s", env_name)

    # ------------------------------------------------------------------
    # Finalisation
    # ------------------------------------------------------------------

    def _fail_phase(self, phase: str, message: str) -> RunReport:
        """Persist a phase-failure artifact and funnel through _fail."""
        try:
            failure_file = self.artifacts.failures_dir / f"{_safe_filename(phase)}.txt"
            failure_file.write_text(
                f"# phase: {phase}\n# message:\n{message}\n",
                encoding="utf-8",
            )
            self.state.record_artifact(self.run_id, f"failure:{phase}", failure_file)
        except Exception:  # noqa: BLE001 — never let artifact writing mask the original failure.
            log.exception("failed to persist failure artifact for phase %s", phase)
        return self._fail(message)

    def _fail(self, message: str) -> RunReport:
        log.error("pipeline failed: %s", message)
        self.state.update_run(self.run_id, status=RunStatus.FAILED.value, message=message)
        row = self.state.get_run(self.run_id)
        iterations = (row["iterations"] if row else 0) or 0
        report = RunReport(
            run_id=self.run_id,
            task_id=self.task_id,
            status=RunStatus.FAILED,
            iterations=iterations,
            artifact_dir=str(self.artifacts.root),
            message=message,
        )
        self.artifacts.report_path.write_text(dump_pretty(report.model_dump()), encoding="utf-8")
        self.state.record_artifact(self.run_id, "report", self.artifacts.report_path)
        return report

    def _finalise(
        self,
        *,
        status: RunStatus,
        review: Optional[Review],
        iteration: int,
        message: Optional[str] = None,
    ) -> RunReport:
        self.state.update_run(self.run_id, status=status.value, iterations=iteration, message=message)
        report = RunReport(
            run_id=self.run_id,
            task_id=self.task_id,
            status=status,
            iterations=iteration,
            artifact_dir=str(self.artifacts.root),
            final_review=review,
            message=message,
        )
        self.artifacts.report_path.write_text(dump_pretty(report.model_dump()), encoding="utf-8")
        self.state.record_artifact(self.run_id, "report", self.artifacts.report_path)
        log.info("run finished: status=%s iterations=%d", status.value, iteration)
        return report


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _compose_fix_prompt(owner: Owner, issues: list[BlockingIssue], iteration: int) -> str:
    lines = [
        f"# Fix-loop iteration {iteration} — {owner.value}",
        "",
        "You are a coding worker. Apply **only** the fixes below.",
        "Stay within your scope. Do not modify unrelated files.",
        "",
    ]
    for issue in issues:
        lines.append(f"## Issue {issue.id}: {issue.summary}")
        lines.append("")
        lines.append(issue.fix_prompt.strip())
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _has_routable_issues(review: Review) -> bool:
    return any(i.owner in (Owner.FRONTEND, Owner.BACKEND) for i in review.blocking_issues)


def _safe_filename(name: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in name).strip("_")
    return cleaned[:120] or "phase"
