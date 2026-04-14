#!/usr/bin/env python3
"""Stub Codex replacement for local dev / demos.

Reads a JSON payload on stdin and writes a plausibly-shaped JSON response
to stdout. NOT a real planner/reviewer — only here so the pipeline can be
exercised end-to-end without real API calls.
"""

from __future__ import annotations

import json
import sys


def _plan(payload: dict) -> dict:
    task_id = payload.get("task_id", "task-unknown")
    task_text = payload.get("task_text", "")
    return {
        "task_id": task_id,
        "summary": f"stub plan for: {task_text[:80]}",
        "frontend_needed": True,
        "backend_needed": True,
        "frontend_prompt": "Stub frontend prompt. Touch only files under frontend/.",
        "backend_prompt": "Stub backend prompt. Touch only files under backend/.",
        "acceptance_criteria": [
            "frontend build passes",
            "backend tests pass",
        ],
        "checks": ["frontend-build", "backend-test"],
    }


def _review(_payload: dict) -> dict:
    # Stub review always approves so the demo finishes without a fix-loop.
    return {
        "status": "approved",
        "blocking_issues": [],
        "notes": ["stub reviewer: auto-approved"],
    }


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: stub_codex.py {plan|review}", file=sys.stderr)
        return 2
    mode = sys.argv[1]
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        print(f"invalid JSON on stdin: {exc}", file=sys.stderr)
        return 2

    if mode == "plan":
        out = _plan(payload)
    elif mode == "review":
        out = _review(payload)
    else:
        print(f"unknown mode: {mode}", file=sys.stderr)
        return 2

    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
