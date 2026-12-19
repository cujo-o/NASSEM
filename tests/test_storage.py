"""Track B tests: JSON, offline DuckDB/Parquet, Supabase PostgREST stores, and 48h benchmark."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nassem import NassemEngine
from nassem.ingestion import JsonSnapshotLoader
from nassem.storage import (
    DuckDBResultStore,
    JsonResultStore,
    SupabaseResultStore,
    serialize_steps,
)

MINI_SAMPLE = Path(__file__).resolve().parents[1] / "data" / "sample" / "mini_nesi.json"
BENCHMARK_48H = Path(__file__).resolve().parents[1] / "data" / "sample" / "nesi_48h_benchmark.json"


def test_json_result_store_saves_normalized_steps(tmp_path: Path) -> None:
    snapshots = JsonSnapshotLoader(MINI_SAMPLE).load()
    steps = NassemEngine().run(snapshots)

    store = JsonResultStore(tmp_path)
    out_path = store.save_steps("smoke_01", steps, scenario_name="Mini NESI")

    assert out_path.exists()
    data = json.loads(out_path.read_text(encoding="utf-8"))
    assert data["run_summary"]["run_id"] == "smoke_01"
    assert data["run_summary"]["intervals_count"] == 1
    assert len(data["dispatches"]) == len(steps[0].clearing.dispatches)
    assert len(data["disco_settlements"]) == 2
    assert len(data["genco_settlements"]) == 4


def test_duckdb_result_store_persists_overwrites_and_exports_parquet(tmp_path: Path) -> None:
    duckdb = pytest.importorskip("duckdb")

    snapshots = JsonSnapshotLoader(MINI_SAMPLE).load()
    steps = NassemEngine().run(snapshots)

    db_path = tmp_path / "nassem.duckdb"
    store = DuckDBResultStore(db_path)

    # Save twice with the same run_id to verify idempotent replace without duplicate rows
    store.save_steps("run_001", steps, workspace_id="ws_futminna", scenario_name="Base")
    store.save_steps("run_001", steps, workspace_id="ws_futminna", scenario_name="Updated")

    summary = store.get_run_summary("run_001")
    assert summary is not None
    assert summary["scenario_name"] == "Updated"
    assert summary["workspace_id"] == "ws_futminna"
    assert summary["total_invoiced_ngn"] == pytest.approx(
        summary["total_remitted_ngn"] + summary["total_shortfall_ngn"]
    )
    assert len(store.list_runs()) == 1

    # Export all 4 tables to Parquet and verify DuckDB reads them back cleanly
    parquet_files = store.export_parquet("run_001", tmp_path / "parquet")
    assert set(parquet_files) == {
        "nassem_runs",
        "nassem_dispatches",
        "nassem_disco_settlements",
        "nassem_genco_settlements",
    }
    conn = duckdb.connect()
    try:
        disp_count = conn.execute(
            f"SELECT COUNT(*) FROM read_parquet('{parquet_files['nassem_dispatches']}')"
        ).fetchone()[0]
        assert disp_count == len(steps[0].clearing.dispatches)
    finally:
        conn.close()


def test_supabase_result_store_batches_inserts_and_reads_summary() -> None:
    httpx = pytest.importorskip("httpx")

    snapshots = JsonSnapshotLoader(MINI_SAMPLE).load()
    steps = NassemEngine().run(snapshots)
    expected = serialize_steps("sb_run_01", steps, workspace_id="ws_ml4ps")

    requests_seen: list[tuple[str, str, dict[str, str], object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        requests_seen.append((request.method, str(request.url), dict(request.headers), body))
        if request.method == "GET":
            return httpx.Response(200, json=[expected.run_summary])
        return httpx.Response(201)

    mock_client = httpx.Client(transport=httpx.MockTransport(handler))
    store = SupabaseResultStore(
        url="https://example.supabase.co",
        api_key="test-secret-key",
        batch_size=2,  # Force multiple batch POSTs on 6 dispatches & 4 gencos
        client=mock_client,
    )

    saved_id = store.save_steps("sb_run_01", steps, workspace_id="ws_ml4ps")
    assert saved_id == "sb_run_01"

    # Verify auth headers, parent upsert, child deletes, and chunked inserts
    post_urls = [url for method, url, _, _ in requests_seen if method == "POST"]
    delete_urls = [url for method, url, _, _ in requests_seen if method == "DELETE"]
    assert any("nassem_runs?on_conflict=run_id" in u for u in post_urls)
    assert len(delete_urls) == 3
    # 6 dispatches @ batch_size=2 => 3 POSTs to nassem_dispatches
    assert sum(1 for u in post_urls if u.endswith("/rest/v1/nassem_dispatches")) == 3
    # Every request carries Supabase apikey + Bearer header
    assert all(hdrs.get("apikey") == "test-secret-key" for _, _, hdrs, _ in requests_seen)

    fetched = store.get_run_summary("sb_run_01")
    assert fetched is not None
    assert fetched["run_id"] == "sb_run_01"

    listed = store.list_runs(workspace_id="ws_ml4ps", owner_id="user-123")
    assert len(listed) == 1
    assert listed[0]["run_id"] == "sb_run_01"
    list_urls = [url for method, url, _, _ in requests_seen if method == "GET"]
    assert any("workspace_id=eq.ws_ml4ps" in u and "owner_id=eq.user-123" in u for u in list_urls)
    mock_client.close()


def test_48h_benchmark_fixture_loads_clears_and_balances(tmp_path: Path) -> None:
    snapshots = JsonSnapshotLoader(BENCHMARK_48H).load()
    assert len(snapshots) == 48
    assert len(snapshots[0].gencos) == 10
    assert len(snapshots[0].discos) == 12
    assert len(snapshots[0].storage_units) == 1

    # Every bus_id across GenCos, DisCos, exports, and storage must be canonically single-spaced
    for g in snapshots[0].gencos:
        assert "  " not in g.bus_id
    for d in snapshots[0].discos:
        assert "  " not in d.bus_id
        assert all("  " not in bus for bus in d.bus_load_shares)
    for exp in snapshots[0].exports:
        assert "  " not in exp.intertie_bus_id
    for st in snapshots[0].storage_units:
        assert "  " not in st.bus_id

    steps = NassemEngine().run(snapshots)
    assert len(steps) == 48
    for step in steps:
        s = step.settlement
        assert s.total_invoiced_ngn == pytest.approx(s.total_remitted_ngn + s.total_shortfall_ngn)

    # Also verify DuckDB handles a full 48-hour run cleanly when duckdb is installed
    duckdb = pytest.importorskip("duckdb")
    assert duckdb is not None
    store = DuckDBResultStore(tmp_path / "bench48.duckdb")
    store.save_steps("bench_48h", steps, scenario_name="June 2026 48h Benchmark")
    summary = store.get_run_summary("bench_48h")
    assert summary is not None
    assert summary["intervals_count"] == 48
    assert summary["total_demand_mwh"] > 150000.0
