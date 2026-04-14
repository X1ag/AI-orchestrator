#!/usr/bin/env python3
"""Stub Claude worker for local dev / demos.

Reads a prompt on stdin, prints a short message on stdout, and does not
modify any files. Useful for wiring the pipeline end-to-end without real
API calls. Tests do not rely on this stub.
"""

from __future__ import annotations

import sys


def main() -> int:
    prompt = sys.stdin.read()
    sys.stdout.write(
        "stub-claude-worker: received prompt of "
        f"{len(prompt)} bytes; no files modified\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
