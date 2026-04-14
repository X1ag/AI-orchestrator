"""Run configured check commands and collect results.

Launch failures (missing binary) are recorded as failed :class:`CheckResult`
entries with ``launch_failed=True`` rather than being raised; that way a
single missing tool does not abort the whole pipeline and the reviewer can
still see the rest of the report (B4).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from ..config import CheckSpec
from ..models import CheckResult, ChecksReport
from ..utils.logging_utils import get_logger
from ..utils.shell import ShellError, run


log = get_logger(__name__)


@dataclass
class ChecksAdapter:
    repo_root: Path

    def run_checks(
        self,
        specs: Iterable[CheckSpec],
        *,
        active_scopes: set[str],
        logs_dir: Path,
    ) -> ChecksReport:
        logs_dir.mkdir(parents=True, exist_ok=True)
        results: list[CheckResult] = []

        for spec in specs:
            if spec.scope != "always" and spec.scope not in active_scopes:
                log.info(
                    "skip check %s (scope=%s, active=%s)",
                    spec.name, spec.scope, active_scopes,
                )
                continue
            cwd = (self.repo_root / spec.cwd).resolve()
            log.info("run check %s: %s (cwd=%s)", spec.name, spec.argv, cwd)

            launch_failed = False
            try:
                result = run(spec.argv, cwd=cwd, timeout=spec.timeout_sec)
                rc, out, err = result.returncode, result.stdout, result.stderr
                ok = result.ok
            except ShellError as exc:
                launch_failed = True
                rc, out, err = exc.result.returncode, exc.result.stdout, exc.result.stderr
                ok = False
                log.error("check %s: launch failed: %s", spec.name, exc)

            log_path = logs_dir / f"{_safe_filename(spec.name)}.log"
            log_path.write_text(
                _format_check_log(spec, rc, out, err, launch_failed=launch_failed),
                encoding="utf-8",
            )
            results.append(
                CheckResult(
                    name=spec.name,
                    command=" ".join(spec.argv),
                    returncode=rc,
                    ok=ok,
                    log_path=str(log_path),
                    launch_failed=launch_failed,
                )
            )

        return ChecksReport(results=results)


def _safe_filename(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in name).strip("_") or "check"


def _format_check_log(spec: CheckSpec, rc: int, out: str, err: str, *, launch_failed: bool) -> str:
    header = (
        f"# check: {spec.name}\n"
        f"# cwd: {spec.cwd}\n"
        f"# argv: {spec.argv}\n"
        f"# returncode: {rc}\n"
        f"# launch_failed: {launch_failed}\n"
        "# --- stdout ---\n"
    )
    return header + (out or "") + "\n# --- stderr ---\n" + (err or "")
