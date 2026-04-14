"""Adapter for the Claude CLI used as a worker.

Same launch-failure handling as the Codex adapter: a missing binary is
returned as a failed :class:`ShellResult` rather than propagating a
:class:`ShellError` into the pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..utils.logging_utils import get_logger
from ..utils.shell import ShellError, ShellResult, run


log = get_logger(__name__)


class ClaudeError(RuntimeError):
    pass


@dataclass
class ClaudeAdapter:
    worker_argv: list[str]
    timeout_sec: int = 1800

    def run_worker(self, prompt_file: Path, working_dir: Path) -> ShellResult:
        argv = list(self.worker_argv)
        log.info("claude-worker: argv=%s cwd=%s prompt=%s", argv, working_dir, prompt_file)
        prompt_text = prompt_file.read_text(encoding="utf-8")
        try:
            return run(
                argv,
                cwd=working_dir,
                input_text=prompt_text,
                timeout=self.timeout_sec,
            )
        except ShellError as exc:
            log.error("claude-worker: launch failed (%s)", exc)
            return exc.result
