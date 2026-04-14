"""Structured logging helpers."""

from __future__ import annotations

import logging
import sys
from logging import Logger
from pathlib import Path
from typing import Optional


_BASE_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"


def configure_root_logger(level: str = "INFO") -> None:
    root = logging.getLogger()
    if root.handlers:
        root.setLevel(level.upper())
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter(_BASE_FORMAT))
    root.addHandler(handler)
    root.setLevel(level.upper())


def get_logger(name: str) -> Logger:
    return logging.getLogger(name)


def attach_run_file_handler(logger: Logger, log_path: Path) -> logging.FileHandler:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter(_BASE_FORMAT))
    logging.getLogger().addHandler(handler)
    return handler


def detach_handler(handler: Optional[logging.Handler]) -> None:
    if handler is None:
        return
    logging.getLogger().removeHandler(handler)
    handler.close()
