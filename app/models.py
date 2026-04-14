"""Pydantic schemas and enums."""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Owner(str, Enum):
    FRONTEND = "frontend"
    BACKEND = "backend"
    INTEGRATION = "integration"


ReviewStatus = Literal["approved", "needs_changes"]


class RunStatus(str, Enum):
    PENDING = "pending"
    PLANNING = "planning"
    WORKING = "working"
    CHECKING = "checking"
    REVIEWING = "reviewing"
    APPROVED = "approved"
    DEPLOYING = "deploying"
    DEPLOYED = "deployed"
    FAILED = "failed"
    MAX_ITERATIONS = "max_iterations"


class Plan(BaseModel):
    model_config = ConfigDict(extra="ignore")

    task_id: str
    summary: str
    frontend_needed: bool = False
    backend_needed: bool = False
    frontend_prompt: Optional[str] = None
    backend_prompt: Optional[str] = None
    acceptance_criteria: list[str] = Field(default_factory=list)
    checks: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _needed_implies_prompt(self) -> "Plan":
        """B3: a worker marked as ``*_needed`` must ship a prompt.

        Without this, a malformed planner response (``frontend_needed=True``,
        ``frontend_prompt=None``) silently skips that worker, producing a
        no-op iteration that can end in a false approval or a misleading
        ``max_iterations`` failure.
        """
        if self.frontend_needed and not (self.frontend_prompt and self.frontend_prompt.strip()):
            raise ValueError(
                "plan is inconsistent: frontend_needed=True but frontend_prompt is empty"
            )
        if self.backend_needed and not (self.backend_prompt and self.backend_prompt.strip()):
            raise ValueError(
                "plan is inconsistent: backend_needed=True but backend_prompt is empty"
            )
        return self


class WorkerExecution(BaseModel):
    owner: Owner
    prompt: str
    working_dir: str
    raw_output_path: str
    changed_files: list[str] = Field(default_factory=list)
    out_of_scope_files: list[str] = Field(default_factory=list)
    returncode: int
    ok: bool


class CheckResult(BaseModel):
    name: str
    command: str
    returncode: int
    ok: bool
    log_path: str
    # True only when the binary could not even be launched (127/126). Useful
    # for the reviewer/UI to distinguish "tests failed" from "tool missing".
    launch_failed: bool = False


class ChecksReport(BaseModel):
    results: list[CheckResult]

    @property
    def all_ok(self) -> bool:
        return all(r.ok for r in self.results)

    @property
    def any_launch_failed(self) -> bool:
        return any(r.launch_failed for r in self.results)

    def summary(self) -> str:
        return "\n".join(
            f"- {r.name}: {'PASS' if r.ok else 'FAIL'} ({r.command})"
            for r in self.results
        )


class BlockingIssue(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    owner: Owner
    summary: str
    fix_prompt: str


class Review(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: ReviewStatus
    blocking_issues: list[BlockingIssue] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    @property
    def approved(self) -> bool:
        return self.status == "approved"

    @model_validator(mode="after")
    def _approved_implies_no_blockers(self) -> "Review":
        """B4: ``approved`` cannot coexist with blocking issues.

        Without this, an inconsistent LLM response (``status="approved"`` but
        ``blocking_issues=[...]``) would terminate the fix loop and mark the
        run approved/deployed despite explicit blockers being present.
        """
        if self.status == "approved" and self.blocking_issues:
            raise ValueError(
                "review is inconsistent: status='approved' but blocking_issues is non-empty"
            )
        return self


class RunReport(BaseModel):
    run_id: str
    task_id: str
    status: RunStatus
    iterations: int
    artifact_dir: str
    final_review: Optional[Review] = None
    message: Optional[str] = None
