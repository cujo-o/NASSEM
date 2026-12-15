"""FastAPI application factory for embedding NASSEM into the ML4PS portal (Track B).

Install optional API dependencies before serving:
    pip install -e ".[api]"
    uvicorn nassem.api.app:create_app --factory --reload

TODO(Track B - Phase 3):
  - Wire Supabase auth & ML4PS workspace context.
  - Add endpoints for multi-period runs, waterfall Sankey summaries, and CSV/Parquet export.
"""

from __future__ import annotations

from typing import Any

from nassem.engine import NassemEngine
from nassem.models.market import MarketSnapshot


def create_app() -> Any:
    """Create and configure the NASSEM FastAPI application."""
    try:
        from fastapi import FastAPI
    except ImportError as exc:
        raise RuntimeError(
            "FastAPI is not installed. Run `pip install -e '.[api]'` to enable the web service."
        ) from exc

    app = FastAPI(
        title="NASSEM Market Simulation API",
        version="0.1.0",
        description="Native Nigerian Electricity Market Simulation Software (ML4PS Integration)",
    )
    engine = NassemEngine()

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "nassem"}

    @app.post("/api/v1/simulations/step")
    def run_single_step(snapshot: MarketSnapshot) -> dict[str, Any]:
        result = engine.run_step(snapshot)
        return result.model_dump()

    return app
