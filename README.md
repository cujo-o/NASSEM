# NASSEM

**Native Nigerian Electricity Market Simulation Software** — a modular Python simulator for the Nigerian Electricity Supply Industry (NESI), designed to run standalone for commercial/policy studies and integrate natively with the **ML4PS Grid Modelling Platform**.

## Project Layout

```text
src/nassem/
├── models/        # Shared Pydantic data contracts (market, settlement, grid)
├── engine.py      # Lightweight orchestrator wiring all stages together
├── clearing/      # [Track A] Module 2: Hybrid NESI market clearing (bilateral -> vesting -> spot)
├── agents/        # [Track A] Module 4: Participant agents (observe -> bid -> settle) & RL sandbox
├── grid_bridge/   # [Track A] Bridge to ML4PS FastAPI / Pandapower AC, N-1 & RoCoF engine
├── ingestion/     # [Track B] Module 1: Native NISO NHR, GenCo, fuel & tariff loaders
├── settlement/    # [Track B] Module 3: Band A-E revenue, ATC&C losses & NERC escrow waterfall
├── storage/       # [Track B] Offline DuckDB/Parquet export & Supabase sync
└── api/           # [Track B] FastAPI service for the ML4PS portal
```

## Quickstart

Activate the virtual environment and install the package in editable mode with dev tools:

```powershell
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Run the starter test suite:

```powershell
pytest
```

Run the 1-hour toy NESI demo:

```powershell
python examples/quickstart_demo.py
```

## Collaborating (2-Person Split)

See [WORK_SPLIT.md](WORK_SPLIT.md) for the equal division of modules, phase-by-phase milestones, and Git workflow to avoid merge conflicts.
