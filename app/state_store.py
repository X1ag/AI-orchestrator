"""SQLite-backed state store (raw sqlite3, no ORM)."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional


_SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    status TEXT NOT NULL,
    iterations INTEGER NOT NULL DEFAULT 0,
    artifact_dir TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    message TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS iterations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    iteration INTEGER NOT NULL,
    phase TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS worker_executions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    iteration INTEGER NOT NULL,
    owner TEXT NOT NULL,
    returncode INTEGER NOT NULL,
    ok INTEGER NOT NULL,
    changed_files_json TEXT NOT NULL,
    out_of_scope_json TEXT NOT NULL,
    raw_output_path TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    iteration INTEGER NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""


class StateStore:
    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        self._conn = sqlite3.connect(str(db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self._conn:
            self._conn.executescript(_SCHEMA)
            version = self._conn.execute("PRAGMA user_version;").fetchone()[0]
            if version == 0:
                self._conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION};")

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "StateStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    # Writers
    def create_task(self, task_id: str, text: str) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT OR IGNORE INTO tasks(task_id, text, created_at) VALUES(?,?,?);",
                (task_id, text, time.time()),
            )

    def create_run(self, run_id: str, task_id: str, artifact_dir: Path) -> None:
        now = time.time()
        with self._tx() as c:
            c.execute(
                "INSERT INTO runs(run_id, task_id, status, iterations, artifact_dir,"
                " created_at, updated_at) VALUES(?,?,?,?,?,?,?);",
                (run_id, task_id, "pending", 0, str(artifact_dir), now, now),
            )

    def update_run(
        self,
        run_id: str,
        *,
        status: Optional[str] = None,
        iterations: Optional[int] = None,
        message: Optional[str] = None,
    ) -> None:
        fields: list[str] = []
        values: list[Any] = []
        if status is not None:
            fields.append("status=?")
            values.append(status)
        if iterations is not None:
            fields.append("iterations=?")
            values.append(iterations)
        if message is not None:
            fields.append("message=?")
            values.append(message)
        if not fields:
            return
        fields.append("updated_at=?")
        values.append(time.time())
        values.append(run_id)
        with self._tx() as c:
            c.execute(f"UPDATE runs SET {', '.join(fields)} WHERE run_id=?;", values)

    def record_iteration(self, run_id: str, iteration: int, phase: str) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO iterations(run_id, iteration, phase, created_at) VALUES(?,?,?,?);",
                (run_id, iteration, phase, time.time()),
            )

    def record_worker(
        self,
        run_id: str,
        iteration: int,
        owner: str,
        returncode: int,
        ok: bool,
        changed_files: list[str],
        out_of_scope: list[str],
        raw_output_path: str,
    ) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO worker_executions(run_id, iteration, owner, returncode,"
                " ok, changed_files_json, out_of_scope_json, raw_output_path, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?);",
                (
                    run_id,
                    iteration,
                    owner,
                    returncode,
                    1 if ok else 0,
                    json.dumps(changed_files),
                    json.dumps(out_of_scope),
                    raw_output_path,
                    time.time(),
                ),
            )

    def record_review(self, run_id: str, iteration: int, status: str, payload: dict) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO reviews(run_id, iteration, status, payload_json, created_at)"
                " VALUES(?,?,?,?,?);",
                (run_id, iteration, status, json.dumps(payload), time.time()),
            )

    def record_artifact(self, run_id: str, kind: str, path: Path) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO artifacts(run_id, kind, path, created_at) VALUES(?,?,?,?);",
                (run_id, kind, str(path), time.time()),
            )

    # Readers
    def get_run(self, run_id: str) -> Optional[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM runs WHERE run_id=?;", (run_id,)
        ).fetchone()

    def list_runs(self, limit: int = 50) -> list[sqlite3.Row]:
        return list(
            self._conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?;", (limit,)
            ).fetchall()
        )

    def list_artifacts(self, run_id: str) -> list[sqlite3.Row]:
        return list(
            self._conn.execute(
                "SELECT * FROM artifacts WHERE run_id=? ORDER BY created_at;", (run_id,)
            ).fetchall()
        )
