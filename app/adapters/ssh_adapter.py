"""SSH deploy executor with strict allowlisting and production refusal."""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

from ..config import EnvironmentConfig
from ..utils.logging_utils import get_logger
from ..utils.shell import ShellError, ShellResult, run


log = get_logger(__name__)


class ProductionDeployForbidden(RuntimeError):
    pass


class CommandNotAllowed(RuntimeError):
    pass


@dataclass
class SshAdapter:
    env: EnvironmentConfig

    def __post_init__(self) -> None:
        if self.env.kind == "production":
            raise ProductionDeployForbidden(
                f"environment {self.env.name!r} is production; "
                "production deploys must be performed manually"
            )
        if not self.env.ssh_host or not self.env.ssh_user:
            raise ValueError(
                f"environment {self.env.name!r} is missing ssh_user/ssh_host"
            )

    def execute(
        self,
        command: Sequence[str],
        *,
        logs_dir: Path,
        timeout_sec: int = 600,
    ) -> tuple[ShellResult, Path]:
        if self.env.kind != "staging":
            raise ProductionDeployForbidden(
                f"refusing to run on non-staging environment: {self.env.name!r}"
            )

        cmd = list(command)
        if cmd not in self.env.allowlist:
            raise CommandNotAllowed(
                f"command {cmd!r} not in allowlist for environment {self.env.name!r}"
            )

        argv = self._build_ssh_argv(cmd)
        logs_dir.mkdir(parents=True, exist_ok=True)
        log.info("ssh deploy: %s", " ".join(cmd))

        try:
            result = run(argv, timeout=timeout_sec)
        except ShellError as exc:
            result = exc.result
            log.error("ssh launch failed: %s", exc)

        log_path = logs_dir / f"{_safe_filename('_'.join(cmd))}.log"
        log_path.write_text(
            f"# ssh target: {self.env.ssh_user}@{self.env.ssh_host}:{self.env.ssh_port}\n"
            f"# remote_cwd: {self.env.remote_cwd}\n"
            f"# command: {cmd}\n"
            f"# returncode: {result.returncode}\n"
            "# --- stdout ---\n" + (result.stdout or "") +
            "\n# --- stderr ---\n" + (result.stderr or ""),
            encoding="utf-8",
        )
        return result, log_path

    def _build_ssh_argv(self, remote_cmd: list[str]) -> list[str]:
        argv: list[str] = ["ssh"]
        if self.env.ssh_port and self.env.ssh_port != 22:
            argv += ["-p", str(self.env.ssh_port)]
        if self.env.ssh_key:
            argv += ["-i", self.env.ssh_key]
        argv += [
            "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=accept-new",
            f"{self.env.ssh_user}@{self.env.ssh_host}",
        ]
        remote_shell = _format_remote_shell(remote_cmd, self.env.remote_cwd)
        argv += ["bash", "-lc", remote_shell]
        return argv


def _format_remote_shell(cmd: list[str], remote_cwd: Optional[str]) -> str:
    quoted = " ".join(shlex.quote(arg) for arg in cmd)
    if remote_cwd:
        return f"cd {shlex.quote(remote_cwd)} && {quoted}"
    return quoted


def _safe_filename(name: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in name).strip("_")
    return cleaned[:80] or "cmd"
