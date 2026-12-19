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
    sankey = data["waterfall_sankey"]
    assert len(sankey) >= 10
    summary = data["summary"]
    assert summary["total_invoiced_ngn"] == pytest.approx(
        summary["total_remitted_ngn"] + summary["total_shortfall_ngn"]
    )

    # Verify Sankey strict flow conservation on every intermediate node & single connected graph
    inflows: dict[str, float] = {}
    outflows: dict[str, float] = {}
    adj: dict[str, set[str]] = {}
    for link in sankey:
        src, dst, amt = link["source"], link["target"], link["amount_ngn"]
        outflows[src] = outflows.get(src, 0.0) + amt
        inflows[dst] = inflows.get(dst, 0.0) + amt
        adj.setdefault(src, set()).add(dst)
        adj.setdefault(dst, set()).add(src)

    intermediate_nodes = set(inflows) & set(outflows)
    for node in intermediate_nodes:
        assert inflows[node] == pytest.approx(outflows[node], abs=1.0)
    assert inflows["Total Wholesale Invoiced"] == pytest.approx(
        summary["total_invoiced_ngn"], abs=1.0
    )
    assert any(link["source"] == "Direct Exports & Eligible Customers" for link in sankey)

    # Single connected component (no orphan nodes)
    start_node = next(iter(adj))
    visited: set[str] = set()
    stack = [start_node]
    while stack:
        cur = stack.pop()
        if cur not in visited:
            visited.add(cur)
            stack.extend(adj[cur] - visited)
    assert visited == set(adj)

    # Stored run is retrievable via GET /api/v1/runs and GET /api/v1/runs/{run_id}
    runs_list = client.get("/api/v1/runs").json()["runs"]
    assert any(r["run_id"] == "api_smoke_01" for r in runs_list)

    detail = client.get("/api/v1/runs/api_smoke_01")
    assert detail.status_code == 200
    assert detail.json()["workspace_id"] == "ws_portal_demo"

    assert client.get("/api/v1/runs/does_not_exist").status_code == 404


def test_bearer_auth_propagates_verified_owner_id_and_enforces_401(tmp_path: Path) -> None:
    pytest.importorskip("duckdb")
    store = DuckDBResultStore(tmp_path / "auth_test.duckdb")
    app = create_app(
        store=store,
        require_auth=True,
        auth_verifier=lambda tok: "user-uuid-42" if tok == "valid-jwt" else None,
    )
    client = TestClient(app)
    snap = JsonSnapshotLoader(MINI_SAMPLE).load()[0].model_dump(mode="json")

    # Missing or invalid token rejected with 401
    assert client.post("/api/v1/simulations/run", json={"snapshots": [snap]}).status_code == 401
    assert (
        client.post(
            "/api/v1/simulations/run",
            json={"snapshots": [snap]},
            headers={"Authorization": "Bearer expired-jwt"},
        ).status_code
        == 401
    )

    # Valid Supabase JWT persists verified owner_id overriding any spoofed payload owner_id
    ok = client.post(
        "/api/v1/simulations/run",
        json={"snapshots": [snap], "run_id": "owned_run_1", "owner_id": "spoofed-id"},
        headers={"Authorization": "Bearer valid-jwt"},
    )
    assert ok.status_code == 200
    stored = store.get_run_summary("owned_run_1")
    assert stored is not None
    assert stored["owner_id"] == "user-uuid-42"

    # GET /api/v1/runs filters cleanly to the authenticated owner
    runs_resp = client.get("/api/v1/runs", headers={"Authorization": "Bearer valid-jwt"})
    assert runs_resp.status_code == 200
    assert [r["run_id"] for r in runs_resp.json()["runs"]] == ["owned_run_1"]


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
