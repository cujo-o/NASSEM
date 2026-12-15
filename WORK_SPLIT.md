# NASSEM — Two-Developer Work Split Guide

To share development evenly and avoid merge conflicts, the codebase is split along clean **MW / Dispatch / Grid Physics (Track A)** vs. **Data / Naira / Platform (Track B)** boundaries. Both tracks communicate strictly through the shared schemas in `src/nassem/models/`.

## Ownership Map

| Area | Owner | Folders & Files |
| :--- | :--- | :--- |
| **Shared Contracts** | Both (agree via PR) | `src/nassem/models/`, `src/nassem/engine.py`, `pyproject.toml`, `data/sample/` |
| **Track A: Market Mechanics & Grid** *(pairs naturally with ML4PS Grid Engine owner)* | Developer A | `src/nassem/clearing/`, `src/nassem/agents/`, `src/nassem/grid_bridge/`, `tests/test_clearing.py` |
| **Track B: Data, Naira Settlement & API** | Developer B | `src/nassem/ingestion/`, `src/nassem/settlement/`, `src/nassem/storage/`, `src/nassem/api/`, `tests/test_settlement.py` |

## Phase-by-Phase Parallel Roadmap

### Phase 1 — Core MVP (Standalone Offline Run)
- **Developer A (`clearing`)**:
  - Implement a coupled multi-period HiGHS LP clearing engine (`clearing/highs_clearing.py`) by overriding `MarketClearingEngine.clear_horizon()`.
  - Enforce statutory priority: (1) Firm bilateral PPAs & priority exports -> (2) NBET vesting -> (3) Spot pool.
  - Add thermal min-stable generation, ramp limits, BESS (`StorageUnit`) state-of-charge coupling, and zonal/LMP pricing options.
- **Developer B (`ingestion`, `storage`)**:
  - Build native NISO DisCo NHR Excel/CSV parser (`ingestion/niso_nhr.py`) and GenCo/fuel/MYTO tariff loaders (populating `DisCo.bus_load_shares` and `cost_reflective_tariff_ngn_per_mwh`).
  - Implement DuckDB/Parquet exporter in `storage/store.py` so multi-week runs save cleanly offline.
  - Assemble a clean multi-day validation dataset in `data/`.

### Phase 2 — Naira Liquidity & Hydro/Thermal Depth
- **Developer A (`clearing`, `agents`)**:
  - Add wet/dry season hydro water-value & reservoir constraints and ancillary reserve procurement.
  - Build core participant agents (`agents/`) bidding over residual uncontracted capacity: adaptive markup GenCo, revenue-maximizing DisCo feeder allocator, BESS arbitrage agent.
- **Developer B (`settlement`)**:
  - Expand `settlement/waterfall.py` with full MYTO/SERC PCAF subsidy ledgers, custom waterfall rule comparisons, and DisCo/GenCo monthly P&L reports.
  - Implement the multi-period **gas-liquidity feedback loop** (derating thermal GenCo availability when realized Naira cash drops below GSA take-or-pay floor).

### Phase 3 — ML4PS Grid Platform Integration
- **Developer A (`grid_bridge`, `clearing`)**:
  - Implement `ML4PSGridClient` in `grid_bridge/bridge.py` calling ML4PS FastAPI AC power-flow, N-1 contingency, and Grid Code compliance endpoints using per-unit `unit_injections_mw` + `unit_bus_map` and multi-bus `disco_loads_mw`.
  - Add congestion redispatch step when ML4PS reports voltage/thermal violations.
- **Developer B (`api`, `storage`)**:
  - Implement FastAPI endpoints in `api/app.py` (`/simulations/run`, `/scenarios`, `/settlement/{run_id}`) for the ML4PS React portal.
  - Add Supabase persistence adapter alongside DuckDB offline mode.

### Phase 4 — Research Sandbox & Decision Tools
- **Developer A (`agents`)**:
  - Expose a Gymnasium-compatible RL environment and AAR consumer defection agent.
- **Developer B (`settlement`, `api`)**:
  - Build DisCo PPA/feeder trade-off analyzer and GenCo counterparty credit / curtailment reports.

## Git Workflow (Keep Conflicts Near Zero)

1. Work on feature branches off `main`:
   - Developer A: `feat/clearing-highs`, `feat/agents-bess`, `feat/ml4ps-bridge`
   - Developer B: `feat/ingestion-nhr`, `feat/settlement-waterfall`, `feat/storage-duckdb`
2. If you need a new field in `src/nassem/models/`, open a small, quick PR for the schema change first so the other person pulls it before using it.
3. Run `pytest` and `ruff check .` before opening any PR.
