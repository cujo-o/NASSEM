"""Request and response schemas for the NASSEM FastAPI service (Track B - Phase 3)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from nassem.engine import StepResult
from nassem.models.market import MarketSnapshot
from nassem.settlement.analytics import MarketSettlementSummary
from nassem.settlement.decision_tools import CounterpartyOption
from nassem.settlement.liquidity import LiquidityWindowEvent
from nassem.settlement.waterfall import DEFAULT_WATERFALL_ORDER


class HealthResponse(BaseModel):
    status: str = "ok"
    service: str = "nassem"
    version: str
    storage_backend: str


class WaterfallSankeyLink(BaseModel):
    """Directed Naira cash-flow edge for the ML4PS portal waterfall Sankey chart."""

    source: str
    target: str
    amount_ngn: float = Field(ge=0.0)


class SimulationRunRequest(BaseModel):
    """Multi-period commercial clearing & Naira escrow waterfall run request."""

    snapshots: list[MarketSnapshot] = Field(min_length=1)
    run_id: str | None = None
    workspace_id: str | None = None
    owner_id: str | None = Field(
        default=None,
        description="Optional fallback owner UUID for local runs; overridden by verified JWT.",
    )
    scenario_name: str = ""
    mo_tsp_fee_ngn_per_mwh: float = Field(default=4500.0, ge=0.0)
    waterfall_order: tuple[str, str, str, str] = DEFAULT_WATERFALL_ORDER
    persist: bool = True
    include_steps: bool = False


class SimulationRunResponse(BaseModel):
    run_id: str
    persisted: bool
    storage_backend: str
    summary: MarketSettlementSummary
    waterfall_sankey: list[WaterfallSankeyLink] = Field(default_factory=list)
    steps: list[StepResult] | None = None


class LiquidityRunRequest(BaseModel):
    """Multi-window simulation request with dynamic gas-liquidity feedback."""

    snapshots: list[MarketSnapshot] = Field(min_length=1)
    run_id: str | None = None
    workspace_id: str | None = None
    owner_id: str | None = None
    scenario_name: str = ""
    mo_tsp_fee_ngn_per_mwh: float = Field(default=4500.0, ge=0.0)
    waterfall_order: tuple[str, str, str, str] = DEFAULT_WATERFALL_ORDER
    review_window_steps: int = Field(default=24, ge=1)
    min_availability_factor: float = Field(default=0.30, ge=0.0, le=1.0)
    derate_sensitivity: float = Field(default=1.0, gt=0.0)
    recovery_step: float = Field(default=0.15, ge=0.0, le=1.0)
    persist: bool = False


class LiquidityRunResponse(BaseModel):
    run_id: str
    persisted: bool
    storage_backend: str
    summary: MarketSettlementSummary
    events: list[LiquidityWindowEvent] = Field(default_factory=list)
    final_availability_factors: dict[str, float] = Field(default_factory=dict)


class AtccRoiRequest(BaseModel):
    """Request to quantify financial ROI from reducing DisCo ATC&C losses."""

    snapshots: list[MarketSnapshot] = Field(min_length=1)
    reduction_pp: float = Field(ge=0.0, le=1.0, description="Reduction fraction (0.10 = 10 pp).")
    disco_ids: list[str] | None = None
    mo_tsp_fee_ngn_per_mwh: float = Field(default=4500.0, ge=0.0)
    min_atcc_floor: float = Field(default=0.05, ge=0.0, le=1.0)


class WaterfallCompareRequest(BaseModel):
    """Side-by-side comparison of named NERC escrow waterfall priority orderings."""

    snapshots: list[MarketSnapshot] = Field(min_length=1)
    policies: dict[str, tuple[str, str, str, str]] = Field(min_length=1)
    mo_tsp_fee_ngn_per_mwh: float = Field(default=4500.0, ge=0.0)


class PpaSizingRequest(BaseModel):
    """DisCo bilateral PPA sizing & take-or-pay risk sweep request."""

    snapshots: list[MarketSnapshot] = Field(min_length=1)
    disco_id: str
    genco_unit_id: str
    candidate_mw_grid: list[float] = Field(min_length=1)
    ppa_price_ngn_per_mwh: float = Field(ge=0.0)
    take_or_pay_penalty_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    target_band_a_coverage: float = Field(default=0.95, ge=0.0, le=1.0)
    mo_tsp_fee_ngn_per_mwh: float = Field(default=4500.0, ge=0.0)


class CounterpartyCreditRequest(BaseModel):
    """GenCo counterparty credit & realized cash-flow comparison request."""

    snapshots: list[MarketSnapshot] = Field(min_length=1)
    genco_unit_id: str
    contracted_mw: float = Field(gt=0.0)
    options: list[CounterpartyOption] | None = None
    mo_tsp_fee_ngn_per_mwh: float = Field(default=4500.0, ge=0.0)


class RunListResponse(BaseModel):
    storage_backend: str
    runs: list[dict[str, Any]] = Field(default_factory=list)


def build_waterfall_sankey(summary: MarketSettlementSummary) -> list[WaterfallSankeyLink]:
    """Build a strictly conserved, single-component Naira cash-flow Sankey DAG.

    Every intermediate node satisfies `sum(inflows) == sum(outflows)` with zero orphan
    subgraphs, including both DisCo retail escrow flows and direct export / Eligible
    Customer receipts converging into `Total Wholesale Invoiced`.
    """
    discos = summary.disco_summaries
    billed = sum(d.billed_revenue_ngn for d in discos)
    disco_collected = sum(d.collected_revenue_ngn for d in discos)
    atcc_lost = max(0.0, billed - disco_collected)
    retained = sum(d.disco_retained_margin_ngn for d in discos)
    paid_fees = sum(d.paid_market_fees_ngn for d in discos)
    paid_bilat = sum(d.paid_bilateral_ngn for d in discos)
    paid_nbet = sum(d.paid_nbet_ngn for d in discos)
    paid_spot = sum(d.paid_spot_pool_ngn for d in discos)

    disco_remitted = paid_fees + paid_bilat + paid_nbet + paid_spot
    direct_receipts = max(0.0, summary.total_remitted_ngn - disco_remitted)
    total_remitted = disco_remitted + direct_receipts

    raw_links = [
        # Stage 1: Retail Billing -> ATC&C Losses vs. DisCo Cash Collected
        ("Retail Billed", "ATC&C Losses", atcc_lost),
        ("Retail Billed", "DisCo Cash Collected", disco_collected),
        # Stage 2: DisCo Cash Collected -> Retained Margin + Statutory Escrow Tiers
        ("DisCo Cash Collected", "DisCo Retained Margin", retained),
        ("DisCo Cash Collected", "MO/NISO/TSP Fees", paid_fees),
        ("DisCo Cash Collected", "DisCo Bilateral Payments", paid_bilat),
        ("DisCo Cash Collected", "NBET Vesting Payments", paid_nbet),
        ("DisCo Cash Collected", "Spot Pool Payments", paid_spot),
        # Stage 3: Escrow Tiers + Direct Exports/ECs -> Wholesale Market Remitted
        ("MO/NISO/TSP Fees", "Wholesale Market Remitted", paid_fees),
        ("DisCo Bilateral Payments", "Wholesale Market Remitted", paid_bilat),
        ("NBET Vesting Payments", "Wholesale Market Remitted", paid_nbet),
        ("Spot Pool Payments", "Wholesale Market Remitted", paid_spot),
        ("Direct Exports & Eligible Customers", "Wholesale Market Remitted", direct_receipts),
        # Stage 4: Remitted Cash + Unpaid Shortfall -> Total Wholesale Invoiced
        ("Wholesale Market Remitted", "Total Wholesale Invoiced", total_remitted),
        ("Unpaid Market Shortfall", "Total Wholesale Invoiced", summary.total_shortfall_ngn),
    ]
    return [
        WaterfallSankeyLink(source=src, target=dst, amount_ngn=round(val, 2))
        for src, dst, val in raw_links
        if val > 0.0
    ]
