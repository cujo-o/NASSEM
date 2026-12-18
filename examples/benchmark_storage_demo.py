"""Run the 48-hour NESI benchmark and persist to DuckDB/Parquet (+ Supabase if configured)."""

import os
from pathlib import Path

from nassem import NassemEngine
from nassem.ingestion import JsonSnapshotLoader
from nassem.storage import DuckDBResultStore, SupabaseResultStore

BENCHMARK = Path(__file__).resolve().parents[1] / "data" / "sample" / "nesi_48h_benchmark.json"
OUT_DIR = Path(__file__).resolve().parents[1] / "outputs"


def main() -> None:
    snapshots = JsonSnapshotLoader(BENCHMARK).load()
    steps = NassemEngine().run(snapshots)

    run_id = "nesi_48h_june_2026"
    duck_store = DuckDBResultStore(OUT_DIR / "nassem.duckdb")
    db_path = duck_store.save_steps(
        run_id,
        steps,
        workspace_id="ml4ps_demo",
        scenario_name="June 2026 48-Hour NESI Benchmark",
    )
    parquet_files = duck_store.export_parquet(run_id, OUT_DIR / "parquet")
    summary = duck_store.get_run_summary(run_id) or {}

    print(f"=== Saved {run_id} to DuckDB ({db_path}) ===")
    print(
        f"Intervals: {summary.get('intervals_count')} hrs | "
        f"Demand: {summary.get('total_demand_mwh', 0):,.1f} MWh | "
        f"Invoiced: NGN {summary.get('total_invoiced_ngn', 0) / 1e9:.2f}B | "
        f"Remitted: NGN {summary.get('total_remitted_ngn', 0) / 1e9:.2f}B | "
        f"Shortfall: NGN {summary.get('total_shortfall_ngn', 0) / 1e9:.2f}B | "
        f"PCAF Subsidy: NGN {summary.get('total_tariff_subsidy_ngn', 0) / 1e9:.2f}B"
    )
    print(f"Exported {len(parquet_files)} Parquet tables to {OUT_DIR / 'parquet'}")

    if os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_KEY"):
        sb_store = SupabaseResultStore()
        sb_store.save_steps(
            run_id,
            steps,
            workspace_id="ml4ps_demo",
            scenario_name="June 2026 48-Hour NESI Benchmark",
        )
        print("Synced run to Supabase PostgreSQL.")
    else:
        print("Tip: Set SUPABASE_URL and SUPABASE_KEY (see .env.example) to sync to Supabase.")


if __name__ == "__main__":
    main()
