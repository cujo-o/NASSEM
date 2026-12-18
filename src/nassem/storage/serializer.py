"""Normalized relational serialization shared by DuckDB and Supabase stores (Track B)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nassem.engine import StepResult


@dataclass
class NormalizedRunTables:
    """Four flat table payloads ready for DuckDB or Supabase Postgres insertion."""

    run_summary: dict[str, Any]
    dispatches: list[dict[str, Any]]
    disco_settlements: list[dict[str, Any]]
    genco_settlements: list[dict[str, Any]]


def serialize_steps(
    run_id: str,
    steps: list[StepResult],
    *,
    workspace_id: str | None = None,
    owner_id: str | None = None,
    scenario_name: str = "",
    pricing_regime: str = "uniform",
    metadata: dict[str, Any] | None = None,
) -> NormalizedRunTables:
    """Flatten a sequence of `StepResult` objects into normalized 4-table records."""
    dispatches: list[dict[str, Any]] = []
    disco_rows: list[dict[str, Any]] = []
    genco_rows: list[dict[str, Any]] = []

    total_demand_mwh = 0.0
    total_dispatched_mwh = 0.0
    total_unserved_mwh = 0.0
    total_invoiced_ngn = 0.0
    total_collected_ngn = 0.0
    total_remitted_ngn = 0.0
    total_shortfall_ngn = 0.0
    total_mo_fees_ngn = 0.0
    total_tariff_subsidy_ngn = 0.0

    for step in steps:
        c = step.clearing
        s = step.settlement
        dur = c.duration_hours

        total_demand_mwh += c.total_demand_mw * dur
        total_dispatched_mwh += c.total_dispatched_mw * dur
        total_unserved_mwh += c.unserved_energy_mw * dur

        total_invoiced_ngn += s.total_invoiced_ngn
        total_collected_ngn += s.total_collected_ngn
        total_remitted_ngn += s.total_remitted_ngn
        total_shortfall_ngn += s.total_shortfall_ngn
        total_mo_fees_ngn += s.market_operator_fees_ngn
        total_tariff_subsidy_ngn += s.total_tariff_subsidy_ngn

        for d in c.dispatches:
            dispatches.append(
                {
                    "run_id": run_id,
                    "timestep": c.timestep,
                    "unit_id": d.unit_id,
                    "tier": d.tier.value,
                    "buyer_id": d.buyer_id,
                    "dispatched_mw": round(d.dispatched_mw, 4),
                    "price_ngn_per_mwh": round(d.price_ngn_per_mwh, 2),
                }
            )

        for ds in s.disco_settlements:
            disco_rows.append(
                {
                    "run_id": run_id,
                    "timestep": s.timestep,
                    "disco_id": ds.disco_id,
                    "energy_delivered_mwh": round(ds.energy_delivered_mwh, 4),
                    "billed_revenue_ngn": round(ds.billed_revenue_ngn, 2),
                    "collected_revenue_ngn": round(ds.collected_revenue_ngn, 2),
                    "effective_atcc_loss_rate": round(ds.effective_atcc_loss_rate, 5),
                    "paid_bilateral_ngn": round(ds.paid_bilateral_ngn, 2),
                    "paid_nbet_ngn": round(ds.paid_nbet_ngn, 2),
                    "paid_market_fees_ngn": round(ds.paid_market_fees_ngn, 2),
                    "paid_spot_pool_ngn": round(ds.paid_spot_pool_ngn, 2),
                    "disco_retained_margin_ngn": round(ds.disco_retained_margin_ngn, 2),
                    "market_shortfall_ngn": round(ds.market_shortfall_ngn, 2),
                    "tariff_subsidy_ngn": round(ds.tariff_subsidy_ngn, 2),
                }
            )

        for gs in s.genco_settlements:
            genco_rows.append(
                {
                    "run_id": run_id,
                    "timestep": s.timestep,
                    "unit_id": gs.unit_id,
                    "energy_sold_mwh": round(gs.energy_sold_mwh, 4),
                    "invoiced_ngn": round(gs.invoiced_ngn, 2),
                    "realized_cash_ngn": round(gs.realized_cash_ngn, 2),
                    "remittance_ratio": round(gs.remittance_ratio, 5),
                }
            )

    run_summary: dict[str, Any] = {
        "run_id": run_id,
        "workspace_id": workspace_id,
        "owner_id": owner_id,
        "scenario_name": scenario_name,
        "pricing_regime": pricing_regime,
        "intervals_count": len(steps),
        "total_demand_mwh": round(total_demand_mwh, 4),
        "total_dispatched_mwh": round(total_dispatched_mwh, 4),
        "total_unserved_mwh": round(total_unserved_mwh, 4),
        "total_invoiced_ngn": round(total_invoiced_ngn, 2),
        "total_collected_ngn": round(total_collected_ngn, 2),
        "total_remitted_ngn": round(total_remitted_ngn, 2),
        "total_shortfall_ngn": round(total_shortfall_ngn, 2),
        "total_mo_fees_ngn": round(total_mo_fees_ngn, 2),
        "total_tariff_subsidy_ngn": round(total_tariff_subsidy_ngn, 2),
        "metadata": metadata or {},
    }

    return NormalizedRunTables(
        run_summary=run_summary,
        dispatches=dispatches,
        disco_settlements=disco_rows,
        genco_settlements=genco_rows,
    )
