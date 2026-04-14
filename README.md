# AI Coding Pipeline Orchestrator (MVP)

CLI-first orchestrator that coordinates a planner (Codex), two coding workers
(Claude, frontend + backend), local checks, and a reviewer (Codex) with a
bounded fix-loop. Optional staging deploy via SSH with a strict allowlist.
Production deploy is refused by construction.

## Layout

```
app/            # pipeline, adapters, services, models, state store
config/         # app.yaml, checks.yaml, environments.yaml
scripts/        # stub codex / stub claude for local demos
tests/          # pytest suite
artifacts/      # per-run outputs (plan, diffs, reviews, logs, report.json)
```

## Quick start

```bash
pip install -e .[dev]
python -m app.main run "add a button to the header"
python -m app.main list
python -m app.main show <run_id>
```

Point `config/app.yaml` at your repo and adapter CLIs. The defaults use the
local stub scripts so you can exercise the pipeline without real API access.

## Guarantees

- Per-worker change attribution is computed from content-hash snapshots
  taken around each worker run, so the frontend worker cannot be blamed for
  backend edits and vice versa.
- The pipeline refuses to start on a dirty repo (configurable).
- Reviews that only contain `integration`-owned blocking issues fail the run
  fast instead of spinning the fix-loop until `max_iterations`.
- Missing external binaries surface as a `FAILED` run with a persisted
  per-phase failure artifact and a `report.json`.
- Newly created files are included in the diff sent to the reviewer.
- Production deploys are refused at adapter construction time.

## Testing

```bash
pytest -q
```
