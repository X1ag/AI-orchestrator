"""Production deploy is refused at adapter construction; staging allowlist is strict."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.adapters.ssh_adapter import (
    CommandNotAllowed,
    ProductionDeployForbidden,
    SshAdapter,
)
from app.config import EnvironmentConfig


def _staging() -> EnvironmentConfig:
    return EnvironmentConfig(
        name="staging",
        kind="staging",
        ssh_user="deploy",
        ssh_host="staging.example.com",
        ssh_port=22,
        allowlist=[["echo", "hello"]],
    )


def _production() -> EnvironmentConfig:
    return EnvironmentConfig(
        name="prod",
        kind="production",
        ssh_user="deploy",
        ssh_host="prod.example.com",
        ssh_port=22,
        allowlist=[],
    )


def test_production_adapter_construction_refused() -> None:
    with pytest.raises(ProductionDeployForbidden):
        SshAdapter(env=_production())


def test_staging_rejects_non_allowlisted_commands(tmp_path: Path) -> None:
    adapter = SshAdapter(env=_staging())
    with pytest.raises(CommandNotAllowed):
        adapter.execute(["rm", "-rf", "/"], logs_dir=tmp_path)


def test_allowlist_is_exact_match(tmp_path: Path) -> None:
    adapter = SshAdapter(env=_staging())
    # Same prefix, extra arg — must not match.
    with pytest.raises(CommandNotAllowed):
        adapter.execute(["echo", "hello", "world"], logs_dir=tmp_path)
