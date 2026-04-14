"""Tolerant JSON extraction from LLM-ish CLI output."""

from __future__ import annotations

import json
import re
from typing import Any


class JsonExtractionError(ValueError):
    pass


_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL | re.IGNORECASE)


def extract_json(raw: str) -> Any:
    if raw is None:
        raise JsonExtractionError("raw output is None")
    text = raw.strip()
    if not text:
        raise JsonExtractionError("raw output is empty")

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    match = _FENCE_RE.search(text)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass

    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        while start != -1:
            depth = 0
            for idx in range(start, len(text)):
                ch = text[idx]
                if ch == opener:
                    depth += 1
                elif ch == closer:
                    depth -= 1
                    if depth == 0:
                        candidate = text[start : idx + 1]
                        try:
                            return json.loads(candidate)
                        except json.JSONDecodeError:
                            break
            start = text.find(opener, start + 1)

    raise JsonExtractionError(
        "could not extract JSON from raw output (first 500 chars): " + text[:500]
    )


def dump_pretty(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False)
