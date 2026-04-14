"""Planner service — wraps Codex and produces a typed Plan."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from ..adapters.codex_adapter import CodexAdapter
from ..models import Plan
from ..services.artifact_service import RunArtifacts
from ..utils.json_utils import JsonExtractionError, dump_pretty, extract_json
from ..utils.logging_utils import get_logger


log = get_logger(__name__)


class PlanParseError(RuntimeError):
    pass


@dataclass
class PlannerService:
    codex: CodexAdapter
    artifacts: RunArtifacts

    def plan(self, task_id: str, task_text: str, repo_context: dict, *, retries: int = 1) -> Plan:
        payload = {"task_id": task_id, "task_text": task_text, "repo_context": repo_context}
        log.info("planner: requesting plan for task %s", task_id)
        result = self.codex.plan(payload, retries=retries)

        raw_path: Path = self.artifacts.plan_dir / "raw.txt"
        raw_path.write_text(_format_raw(result.returncode, result.stdout, result.stderr), encoding="utf-8")

        if not result.ok or not result.stdout.strip():
            raise PlanParseError(
                f"codex planner exited with code {result.returncode}. See {raw_path} for details."
            )

        try:
            data = extract_json(result.stdout)
        except JsonExtractionError as exc:
            raise PlanParseError(f"failed to extract JSON from planner output: {exc}") from exc

        try:
            if isinstance(data, dict):
                data.setdefault("task_id", task_id)
            plan = Plan.model_validate(data)
        except ValidationError as exc:
            raise PlanParseError(f"planner JSON failed schema validation: {exc}") from exc

        (self.artifacts.plan_dir / "plan.json").write_text(
            dump_pretty(plan.model_dump()), encoding="utf-8"
        )
        return plan


def _format_raw(rc: int, out: str, err: str) -> str:
    return (
        f"# returncode: {rc}\n# --- stdout ---\n" + (out or "") +
        "\n# --- stderr ---\n" + (err or "")
    )
