"""FastAPI application factory for embedding NASSEM into the ML4PS portal (Track B - Phase 3).

Serve locally with:
    uvicorn nassem.api.app:create_app --factory --reload --port 8001

Storage backend selection (automatic unless `store` is injected):
  1. `SupabaseResultStore` when `SUPABASE_URL` and `SUPABASE_KEY` are set
  2. `DuckDBResultStore` (`outputs/nassem.duckdb`) when `duckdb` is installed
  3. `JsonResultStore` (`outputs/`) fallback
"""

from __future__ import annotations

import datetime as dt
import os
import uuid
from pathlib import Path
from typing import Any

from nassem import __version__
from nassem.api.schemas import (
    AtccRoiRequest,
    CounterpartyCreditRequest,
    HealthResponse,
    LiquidityRunRequest,
    LiquidityRunResponse,
    PpaSizingRequest,
    RunListResponse,
    SimulationRunRequest,
    SimulationRunResponse,
    WaterfallCompareRequest,
    build_waterfall_sankey,
)
from nassem.engine import NassemEngine
from nassem.ingestion import JsonSnapshotLoader
from nassem.models.market import MarketSnapshot
from nassem.settlement import (
    AtccReductionImpact,
    CounterpartyCreditReport,
    EscrowWaterfallSettlement,
    GasLiquidityFeedback,
    MarketSettlementSummary,
    PpaSizingReport,
    analyze_disco_ppa_sizing,
    compare_genco_counterparties,
    compare_waterfall_policies,
    evaluate_atcc_reduction_roi,
    summarize_settlement,
)
from nassem.storage import (
    DuckDBResultStore,
    JsonResultStore,
    ResultStore,
    SupabaseResultStore,
)

_SAMPLE_DIR = Path(__file__).resolve().parents[3] / "data" / "sample"
_BENCHMARK_FILES: dict[str, str] = {
    "mini_nesi": "mini_nesi.json",
    "nesi_48h_benchmark": "nesi_48h_benchmark.json",
}


def _resolve_default_store() -> tuple[ResultStore, str]:
    if os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_KEY"):
        return SupabaseResultStore(), "supabase"
    try:
        import duckdb  # noqa: F401

        return DuckDBResultStore(), "duckdb"
    except ImportError:
        return JsonResultStore(), "json"


def _store_backend_name(store: ResultStore) -> str:
    if isinstance(store, SupabaseResultStore):
        return "supabase"
    if isinstance(store, DuckDBResultStore):
        return "duckdb"
    if isinstance(store, JsonResultStore):
        return "json"
    return store.__class__.__name__.lower()


def _make_run_id(prefix: str = "run") -> str:
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}_{stamp}_{uuid.uuid4().hex[:6]}"


def create_app(
    *,
    store: ResultStore | None = None,
    cors_origins: list[str] | None = None,
    require_auth: bool | None = None,
    auth_verifier: Any | None = None,
) -> Any:
    """Create and configure the NASSEM FastAPI application.

    Args:
        store: Optional explicit `ResultStore` instance (auto-resolved if None).
        cors_origins: Allowed CORS origins for the ML4PS React portal.
        require_auth: When True (or `NASSEM_REQUIRE_AUTH=true`), requires a valid
            `Authorization: Bearer <supabase_jwt>` header on run/write endpoints so
            every persisted run receives a verified `owner_id` matching Supabase RLS.
        auth_verifier: Optional callable `(token: str) -> str | None` for testing or
            custom JWT verification; defaults to verifying via Supabase `/auth/v1/user`.
    """
    try:
        from fastapi import FastAPI, Header, HTTPException
        from fastapi.middleware.cors import CORSMiddleware
    except ImportError as exc:
        raise RuntimeError(
            "FastAPI is not installed. Run `pip install -e '.[api]'` to enable the web service."
        ) from exc

    active_store, backend_name = (
        (store, _store_backend_name(store)) if store is not None else _resolve_default_store()
    )
    enforce_auth = (
        require_auth
        if require_auth is not None
        else os.getenv("NASSEM_REQUIRE_AUTH", "").lower() in ("1", "true", "yes")
    )

    def _verify_supabase_bearer(token: str) -> str | None:
        if auth_verifier is not None:
            return auth_verifier(token)
        supabase_url = (
            active_store.url
            if isinstance(active_store, SupabaseResultStore)
            else os.getenv("SUPABASE_URL", "").rstrip("/")
        )
        api_key = (
            active_store.api_key
            if isinstance(active_store, SupabaseResultStore)
            else os.getenv("SUPABASE_KEY", "")
        )
        if not supabase_url or not api_key:
            return None
        import httpx

        resp = httpx.get(
            f"{supabase_url}/auth/v1/user",
            headers={"apikey": api_key, "Authorization": f"Bearer {token}"},
            timeout=10.0,
        )
        if resp.status_code != 200:
            return None
        user_data = resp.json()
        user_id = user_data.get("id")
        return str(user_id) if user_id else None

    def _resolve_owner_id(
        authorization: str | None,
        fallback_owner_id: str | None = None,
    ) -> str | None:
        if authorization:
            parts = authorization.strip().split(None, 1)
            if len(parts) != 2 or parts[0].lower() != "bearer":
                raise HTTPException(status_code=401, detail="Invalid Authorization header.")
            verified = _verify_supabase_bearer(parts[1].strip())
            if not verified:
                raise HTTPException(status_code=401, detail="Invalid or expired Supabase token.")
            return verified
        if enforce_auth:
            raise HTTPException(status_code=401, detail="Bearer authentication required.")
        return fallback_owner_id

    app = FastAPI(
        title="NASSEM Market Simulation API",
        version=__version__,
        description=(
            "Native Nigerian Electricity Market Simulation Software — "
            "Market & Settlement Studio API for ML4PS Portal integration."
        ),
    )

    origins = cors_origins or [
        o.strip()
        for o in os.getenv(
            "NASSEM_CORS_ORIGINS",
            "http://localhost:3000,http://localhost:5173",
        ).split(",")
        if o.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    default_engine = NassemEngine()

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            service="nassem",
            version=__version__,
            storage_backend=backend_name,
        )

    @app.post("/api/v1/simulations/step")
    def run_single_step(snapshot: MarketSnapshot) -> dict[str, Any]:
        result = default_engine.run_step(snapshot)
        return result.model_dump()

    @app.post("/api/v1/simulations/run", response_model=SimulationRunResponse)
    def run_simulation(
        req: SimulationRunRequest,
        authorization: str | None = Header(default=None),
    ) -> SimulationRunResponse:
        owner_id = _resolve_owner_id(authorization, fallback_owner_id=req.owner_id)
        try:
            settlement = EscrowWaterfallSettlement(
                mo_tsp_fee_ngn_per_mwh=req.mo_tsp_fee_ngn_per_mwh,
                waterfall_order=req.waterfall_order,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        engine = NassemEngine(settlement_engine=settlement)
        steps = engine.run(req.snapshots)
        summary = summarize_settlement(req.snapshots, steps)
        run_id = req.run_id or _make_run_id("sim")
        pricing_regime = req.snapshots[0].pricing_regime.value

        persisted = False
        if req.persist:
            active_store.save_steps(
                run_id,
                steps,
                workspace_id=req.workspace_id,
                owner_id=owner_id,
                scenario_name=req.scenario_name,
                pricing_regime=pricing_regime,
            )
            persisted = True

        return SimulationRunResponse(
            run_id=run_id,
            persisted=persisted,
            storage_backend=backend_name,
            summary=summary,
            waterfall_sankey=build_waterfall_sankey(summary),
            steps=steps if req.include_steps else None,
        )

    @app.post("/api/v1/simulations/liquidity", response_model=LiquidityRunResponse)
    def run_liquidity_simulation(
        req: LiquidityRunRequest,
        authorization: str | None = Header(default=None),
    ) -> LiquidityRunResponse:
        owner_id = _resolve_owner_id(authorization, fallback_owner_id=req.owner_id)
        try:
            settlement = EscrowWaterfallSettlement(
                mo_tsp_fee_ngn_per_mwh=req.mo_tsp_fee_ngn_per_mwh,
                waterfall_order=req.waterfall_order,
            )
            feedback = GasLiquidityFeedback(
                review_window_steps=req.review_window_steps,
                min_availability_factor=req.min_availability_factor,
                derate_sensitivity=req.derate_sensitivity,
                recovery_step=req.recovery_step,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        engine = NassemEngine(settlement_engine=settlement)
        fb_res = feedback.run(req.snapshots, engine=engine)
        summary = summarize_settlement(req.snapshots, fb_res.steps)
        run_id = req.run_id or _make_run_id("liq")

        persisted = False
        if req.persist:
            active_store.save_steps(
                run_id,
                fb_res.steps,
                workspace_id=req.workspace_id,
                owner_id=owner_id,
                scenario_name=req.scenario_name,
                pricing_regime=req.snapshots[0].pricing_regime.value,
                metadata={"liquidity_events": [e.model_dump() for e in fb_res.events]},
            )
            persisted = True

        return LiquidityRunResponse(
            run_id=run_id,
            persisted=persisted,
            storage_backend=backend_name,
            summary=summary,
            events=fb_res.events,
            final_availability_factors=fb_res.final_availability_factors,
        )

    @app.post("/api/v1/analytics/atcc-roi", response_model=AtccReductionImpact)
    def atcc_roi(req: AtccRoiRequest) -> AtccReductionImpact:
        settlement = EscrowWaterfallSettlement(
            mo_tsp_fee_ngn_per_mwh=req.mo_tsp_fee_ngn_per_mwh
        )
        engine = NassemEngine(settlement_engine=settlement)
        return evaluate_atcc_reduction_roi(
            req.snapshots,
            reduction_pp=req.reduction_pp,
            disco_ids=set(req.disco_ids) if req.disco_ids is not None else None,
            engine=engine,
            min_atcc_floor=req.min_atcc_floor,
        )

    @app.post(
        "/api/v1/analytics/waterfall-compare",
        response_model=dict[str, MarketSettlementSummary],
    )
    def waterfall_compare(req: WaterfallCompareRequest) -> dict[str, MarketSettlementSummary]:
        try:
            return compare_waterfall_policies(
                req.snapshots,
                req.policies,
                mo_tsp_fee_ngn_per_mwh=req.mo_tsp_fee_ngn_per_mwh,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/v1/analytics/ppa-sizing", response_model=PpaSizingReport)
    def ppa_sizing(req: PpaSizingRequest) -> PpaSizingReport:
        settlement = EscrowWaterfallSettlement(
            mo_tsp_fee_ngn_per_mwh=req.mo_tsp_fee_ngn_per_mwh
        )
        engine = NassemEngine(settlement_engine=settlement)
        try:
            return analyze_disco_ppa_sizing(
                req.snapshots,
                disco_id=req.disco_id,
                genco_unit_id=req.genco_unit_id,
                candidate_mw_grid=req.candidate_mw_grid,
                ppa_price_ngn_per_mwh=req.ppa_price_ngn_per_mwh,
                take_or_pay_penalty_rate=req.take_or_pay_penalty_rate,
                target_band_a_coverage=req.target_band_a_coverage,
                engine=engine,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/v1/analytics/counterparty-credit", response_model=CounterpartyCreditReport)
    def counterparty_credit(req: CounterpartyCreditRequest) -> CounterpartyCreditReport:
        settlement = EscrowWaterfallSettlement(
            mo_tsp_fee_ngn_per_mwh=req.mo_tsp_fee_ngn_per_mwh
        )
        engine = NassemEngine(settlement_engine=settlement)
        try:
            return compare_genco_counterparties(
                req.snapshots,
                genco_unit_id=req.genco_unit_id,
                contracted_mw=req.contracted_mw,
                options=req.options,
                engine=engine,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/v1/runs", response_model=RunListResponse)
    def list_runs(
        workspace_id: str | None = None,
        limit: int = 50,
        authorization: str | None = Header(default=None),
    ) -> RunListResponse:
        owner_id = _resolve_owner_id(authorization)
        if hasattr(active_store, "list_runs"):
            return RunListResponse(
                storage_backend=backend_name,
                runs=active_store.list_runs(
                    workspace_id=workspace_id,
                    owner_id=owner_id,
                    limit=limit,
                ),
            )
        return RunListResponse(storage_backend=backend_name, runs=[])

    @app.get("/api/v1/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        if not hasattr(active_store, "get_run_summary"):
            raise HTTPException(
                status_code=501,
                detail=f"Storage backend '{backend_name}' does not support summary queries.",
            )
        summary = active_store.get_run_summary(run_id)
        if summary is None:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
        return summary

    @app.get("/api/v1/benchmarks")
    def list_benchmarks() -> dict[str, list[str]]:
        available = [
            name for name, fname in _BENCHMARK_FILES.items() if (_SAMPLE_DIR / fname).exists()
        ]
        return {"benchmarks": available}

    @app.get("/api/v1/benchmarks/{name}/snapshots")
    def get_benchmark_snapshots(name: str, limit: int | None = None) -> list[dict[str, Any]]:
        fname = _BENCHMARK_FILES.get(name)
        if fname is None or not (_SAMPLE_DIR / fname).exists():
            raise HTTPException(status_code=404, detail=f"Benchmark '{name}' not found.")
        snaps = JsonSnapshotLoader(_SAMPLE_DIR / fname).load()
        if limit is not None and limit > 0:
            snaps = snaps[:limit]
        return [s.model_dump(mode="json") for s in snaps]

    return app
