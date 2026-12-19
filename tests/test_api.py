"""Track B tests: FastAPI Market & Settlement Studio endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from nassem.api import create_app  # noqa: E402
from nassem.ingestion import JsonSnapshotLoader  # noqa: E402
from nassem.storage import DuckDBResultStore  # noqa: E402

MINI_SAMPLE = Path(__file__).resolve().parents[1] / "data" / "sample" / "mini_nesi.json"


def _make_client(tmp_path: Path) -> TestClient:
    pytest.importorskip("duckdb")
    store = DuckDBResultStore(tmp_path / "api_test.duckdb")
    app = create_app(store=store)
    return TestClient(app)


def test_health_and_benchmarks_endpoints(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["storage_backend"] == "duckdb"

    bm = client.get("/api/v1/benchmarks")
    assert bm.status_code == 200
    assert "mini_nesi" in bm.json()["benchmarks"]
    assert "nesi_48h_benchmark" in bm.json()["benchmarks"]

    snaps = client.get("/api/v1/benchmarks/nesi_48h_benchmark/snapshots?limit=4")
    assert snaps.status_code == 200
    assert len(snaps.json()) == 4


def test_simulation_run_persists_returns_sankey_and_is_queryable(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    snap = JsonSnapshotLoader(MINI_SAMPLE).load()[0].model_dump(mode="json")

    run_resp = client.post(
        "/api/v1/simulations/run",
        json={
            "snapshots": [snap],
            "run_id": "api_smoke_01",
            "workspace_id": "ws_portal_demo",
            "scenario_name": "Portal Smoke",
            "persist": True,
        },
    )
    assert run_resp.status_code == 200
    data = run_resp.json()
    assert data["run_id"] == "api_smoke_01"
    assert data["persisted"] is True
    assert data["steps"] is None
    assert len(data["waterfall_sankey"]) >= 5
    summary = data["summary"]
    assert summary["total_invoiced_ngn"] == pytest.approx(
        summary["total_remitted_ngn"] + summary["total_shortfall_ngn"]
    )

    # Stored run is retrievable via GET /api/v1/runs and GET /api/v1/runs/{run_id}
    runs_list = client.get("/api/v1/runs").json()["runs"]
    assert any(r["run_id"] == "api_smoke_01" for r in runs_list)

    detail = client.get("/api/v1/runs/api_smoke_01")
    assert detail.status_code == 200
    assert detail.json()["workspace_id"] == "ws_portal_demo"

    assert client.get("/api/v1/runs/does_not_exist").status_code == 404


def test_analytics_and_liquidity_endpoints(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    snap = JsonSnapshotLoader(MINI_SAMPLE).load()[0]
    snap_dict = snap.model_dump(mode="json")

    # 1. ATC&C ROI
    roi_resp = client.post(
        "/api/v1/analytics/atcc-roi",
        json={"snapshots": [snap_dict], "reduction_pp": 0.15, "disco_ids": ["KAEDCO"]},
    )
    assert roi_resp.status_code == 200
    assert roi_resp.json()["shortfall_reduction_ngn"] > 0.0

    # 2. Waterfall policy comparison
    cmp_resp = client.post(
        "/api/v1/analytics/waterfall-compare",
        json={
            "snapshots": [snap_dict],
            "policies": {
                "mo_first": ["market_fees", "bilateral", "nbet", "spot"],
                "bilat_first": ["bilateral", "nbet", "market_fees", "spot"],
            },
        },
    )
    assert cmp_resp.status_code == 200
    assert set(cmp_resp.json()) == {"mo_first", "bilat_first"}

    # 3. Gas-liquidity feedback endpoint under collection crisis
    crisis = snap.model_copy(deep=True)
    for d in crisis.discos:
        for b in d.feeder_bands:
            b.atcc_loss_rate = 0.85
    liq_resp = client.post(
        "/api/v1/simulations/liquidity",
        json={
            "snapshots": [crisis.model_dump(mode="json")],
            "review_window_steps": 1,
            "persist": False,
        },
    )
    assert liq_resp.status_code == 200
    liq_data = liq_resp.json()
    assert liq_data["final_availability_factors"]["EGBIN_ST1"] < 1.0

    # 4. Invalid waterfall order returns 422 cleanly
    bad_resp = client.post(
        "/api/v1/simulations/run",
        json={
            "snapshots": [snap_dict],
            "waterfall_order": ["invalid", "bilateral", "nbet", "spot"],
        },
    )
    assert bad_resp.status_code == 422

    # 5. Phase 4 DisCo PPA sizing & GenCo counterparty credit endpoints
    ppa_resp = client.post(
        "/api/v1/analytics/ppa-sizing",
        json={
            "snapshots": [snap_dict],
            "disco_id": "IKEDC",
            "genco_unit_id": "AZURA_G1",
            "candidate_mw_grid": [0.0, 250.0, 385.0],
            "ppa_price_ngn_per_mwh": 95000.0,
        },
    )
    assert ppa_resp.status_code == 200
    assert ppa_resp.json()["recommended_mw"] == pytest.approx(385.0)

    credit_resp = client.post(
        "/api/v1/analytics/counterparty-credit",
        json={
            "snapshots": [snap_dict],
            "genco_unit_id": "AZURA_G1",
            "contracted_mw": 200.0,
        },
    )
    assert credit_resp.status_code == 200
    credit_body = credit_resp.json()
    assert len(credit_body["outcomes"]) >= 4
    assert credit_body["best_realized_cash_label"] == credit_body["outcomes"][0]["label"]
