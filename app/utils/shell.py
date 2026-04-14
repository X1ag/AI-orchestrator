"""Thin, opinionated subprocess wrapper (no shell=True)."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional, Sequence

from .logging_utils import get_logger


log = get_logger(__name__)


@dataclass
class ShellResult:
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str
    cwd: Optional[str]

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def combined(self) -> str:
        parts = []
        if self.stdout:
            parts.append(self.stdout)
        if self.stderr:
            parts.append("STDERR:\n" + self.stderr)
        return "\n".join(parts)


class ShellError(RuntimeError):
    """Raised for launch failures (missing binary) or when check=True and non-zero."""

    def __init__(self, result: ShellResult):
        self.result = result
        super().__init__(
            f"command {result.argv!r} failed with code {result.returncode}: "
            f"{result.stderr.strip()[:500]}"
        )


def run(
    argv: Sequence[str],
    *,
    cwd: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    timeout: Optional[float] = None,
    input_text: Optional[str] = None,
    check: bool = False,
) -> ShellResult:
    """Run ``argv`` and return a :class:`ShellResult`.

    Launch failures (missing binary, permission denied) always raise
    :class:`ShellError` because the caller cannot differentiate them from a
    real exit code. Callers that want to tolerate a missing binary should
    catch :class:`ShellError` explicitly.
    """
    argv_list = list(argv)
    cwd_str = str(cwd) if cwd else None
    log.debug("shell: %s (cwd=%s)", argv_list, cwd_str)

    try:
        completed = subprocess.run(
            argv_list,
            cwd=cwd_str,
            env=dict(env) if env else None,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ShellError(
            ShellResult(argv=argv_list, returncode=127, stdout="", stderr=str(exc), cwd=cwd_str)
        ) from exc
    except PermissionError as exc:
        raise ShellError(
            ShellResult(argv=argv_list, returncode=126, stdout="", stderr=str(exc), cwd=cwd_str)
        ) from exc
    except subprocess.TimeoutExpired as exc:
        stderr = (exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")) + \
            f"\n[orchestrator] timeout after {timeout}s"
        result = ShellResult(
            argv=argv_list,
            returncode=124,
            stdout=(exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")),
            stderr=stderr,
            cwd=cwd_str,
        )
        if check:
            raise ShellError(result) from exc
        return result

    result = ShellResult(
        argv=argv_list,
        returncode=completed.returncode,
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
        cwd=cwd_str,
    )
    if check and not result.ok:
        raise ShellError(result)
    return result
