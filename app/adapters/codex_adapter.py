"""Adapter for the Codex CLI used as planner/reviewer.

Launch failures (``ShellError`` from missing binary / permission denied) are
caught here and converted into a failed :class:`ShellResult` so the caller
can treat "tool not installed" and "tool exited non-zero" uniformly. This
keeps the pipeline's error-handling in one place (B4).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..utils.logging_utils import get_logger
from ..utils.shell import ShellError, ShellResult, run


log = get_logger(__name__)


class CodexError(RuntimeError):
    pass


@dataclass
class CodexAdapter:
    plan_argv: list[str]
    review_argv: list[str]
    cwd: Path
    timeout_sec: int = 600

    def plan(self, payload: dict, *, retries: int = 1) -> ShellResult:
        return self._invoke_with_retries(self.plan_argv, payload, retries=retries, label="codex-plan")

    def review(self, payload: dict, *, retries: int = 1) -> ShellResult:
        return self._invoke_with_retries(self.review_argv, payload, retries=retries, label="codex-review")

    def _invoke_with_retries(
        self,
        argv: list[str],
        payload: dict,
        *,
        retries: int,
        label: str,
    ) -> ShellResult:
        stdin_blob = json.dumps(payload, ensure_ascii=False)
        attempts = max(1, retries + 1)
        last: Optional[ShellResult] = None
        for attempt in range(1, attempts + 1):
            log.info("%s: attempt %d/%d", label, attempt, attempts)
            try:
                result = run(
                    argv,
                    cwd=self.cwd,
                    input_text=stdin_blob,
                    timeout=self.timeout_sec,
                )
            except ShellError as exc:
                log.error("%s: launch failed (%s)", label, exc)
                result = exc.result
            last = result
            if result.ok and result.stdout.strip():
                return result
            log.warning(
                "%s failed (rc=%d, stderr=%s)",
                label,
                result.returncode,
                result.stderr.strip()[:200],
            )
            if attempt < attempts:
                time.sleep(min(5, 1 * attempt))
        assert last is not None
        return last
