"""Multi-period DisCo/GenCo P&L statements and stress-test analytics (Track B - Phase 2)."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from nassem.clearing.base import MarketClearingEngine
from nassem.models.market import FuelType, MarketSnapshot
from nassem.settlement.waterfall import EscrowWaterfallSettlement

if TYPE_CHECKING:
    from nassem.engine import NassemEngine, StepResult


class DisCoFinancialSummary(BaseModel):
    """Aggregated multi-period financial statement for one DisCo."""

    disco_id: str
    intervals: int = Field(ge=0)
    energy_delivered_mwh: float = Field(ge=0.0)
    billed_revenue_ngn: float = Field(ge=0.0)
    collected_revenue_ngn: float = Field(ge=0.0)
    weighted_atcc_loss_rate: float = Field(ge=0.0, le=1.0)
    paid_bilateral_ngn: float = Field(ge=0.0)
    paid_nbet_ngn: float = Field(ge=0.0)
    paid_market_fees_ngn: float = Field(ge=0.0)
    paid_spot_pool_ngn: float = Field(ge=0.0)
    total_remitted_ngn: float = Field(ge=0.0)
    disco_retained_margin_ngn: float = Field(ge=0.0)
    market_shortfall_ngn: float = Field(ge=0.0)
    tariff_subsidy_ngn: float = Field(ge=0.0)
    remittance_coverage_ratio: float = Field(ge=0.0, le=1.0)


class GenCoFinancialSummary(BaseModel):
    """Aggregated multi-period cash realization & operating margin for one GenCo unit."""

    unit_id: str
    fuel_type: FuelType | None = None
    energy_sold_mwh: float = Field(ge=0.0)
    invoiced_ngn: float = Field(ge=0.0)
    realized_cash_ngn: float = Field(ge=0.0)
    unpaid_receivables_ngn: float = Field(ge=0.0)
    remittance_ratio: float = Field(ge=0.0, le=1.0)
    realized_ngn_per_mwh: float = Field(ge=0.0)
    estimated_variable_cost_ngn: float = Field(ge=0.0)
    net_cash_margin_ngn: float
    gsa_breach: bool = False


class MarketSettlementSummary(BaseModel):
    """System-wide commercial and Naira liquidity report across a simulation horizon."""

    intervals: int = Field(ge=0)
    total_demand_mwh: float = Field(ge=0.0)
    total_dispatched_mwh: float = Field(ge=0.0)
    total_unserved_mwh: float = Field(ge=0.0)
    average_spot_price_ngn_per_mwh: float = Field(ge=0.0)
    total_invoiced_ngn: float = Field(ge=0.0)
    total_collected_ngn: float = Field(ge=0.0)
    total_remitted_ngn: float = Field(ge=0.0)
    total_shortfall_ngn: float = Field(ge=0.0)
    total_mo_fees_ngn: float = Field(ge=0.0)
    total_tariff_subsidy_ngn: float = Field(ge=0.0)
    system_remittance_ratio: float = Field(ge=0.0, le=1.0)
    disco_summaries: list[DisCoFinancialSummary] = Field(default_factory=list)
    genco_summaries: list[GenCoFinancialSummary] = Field(default_factory=list)


class AtccReductionImpact(BaseModel):
    """Quantified financial ROI from cutting ATC&C losses across one or more DisCos."""

    target_discos: list[str]
    reduction_pp: float = Field(ge=0.0, le=1.0)
    baseline: MarketSettlementSummary
    improved: MarketSettlementSummary
    extra_cash_collected_ngn: float
    extra_wholesale_remitted_ngn: float
    shortfall_reduction_ngn: float
    remittance_ratio_gain_pp: float


def summarize_settlement(
    snapshots: list[MarketSnapshot],
    steps: list[StepResult],
) -> MarketSettlementSummary:
    """Aggregate hourly `StepResult`s into DisCo P&Ls, GenCo cash statements, and system KPIs."""
    if len(snapshots) != len(steps):
        raise ValueError(
            f"snapshots ({len(snapshots)}) and steps ({len(steps)}) must have equal length."
        )

    disco_acc: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    genco_acc: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    unit_fuel: dict[str, FuelType] = {}
    unit_gsa: dict[str, float | None] = {}

    total_demand_mwh = 0.0
    total_dispatched_mwh = 0.0
    total_unserved_mwh = 0.0
    spot_price_sum = 0.0
    total_invoiced_ngn = 0.0
    total_collected_ngn = 0.0
    total_remitted_ngn = 0.0
    total_shortfall_ngn = 0.0
    total_mo_fees_ngn = 0.0
    total_subsidy_ngn = 0.0

    for snap, step in zip(snapshots, steps, strict=True):
        c = step.clearing
        s = step.settlement
        dur = c.duration_hours

        unit_srmc = {u.unit_id: u.srmc_ngn_per_mwh for u in snap.gencos}
        for u in snap.gencos:
            unit_fuel[u.unit_id] = u.fuel_type
            unit_gsa[u.unit_id] = u.gsa_take_or_pay_ngn_per_mwh

        total_demand_mwh += c.total_demand_mw * dur
        total_dispatched_mwh += c.total_dispatched_mw * dur
        total_unserved_mwh += c.unserved_energy_mw * dur
        spot_price_sum += c.clearing_price_ngn_per_mwh

        total_invoiced_ngn += s.total_invoiced_ngn
        total_collected_ngn += s.total_collected_ngn
        total_remitted_ngn += s.total_remitted_ngn
        total_shortfall_ngn += s.total_shortfall_ngn
        total_mo_fees_ngn += s.market_operator_fees_ngn
        total_subsidy_ngn += s.total_tariff_subsidy_ngn

        for ds in s.disco_settlements:
            acc = disco_acc[ds.disco_id]
            acc["intervals"] += 1
            acc["energy_delivered_mwh"] += ds.energy_delivered_mwh
            acc["billed_revenue_ngn"] += ds.billed_revenue_ngn
            acc["collected_revenue_ngn"] += ds.collected_revenue_ngn
            acc["paid_bilateral_ngn"] += ds.paid_bilateral_ngn
            acc["paid_nbet_ngn"] += ds.paid_nbet_ngn
            acc["paid_market_fees_ngn"] += ds.paid_market_fees_ngn
            acc["paid_spot_pool_ngn"] += ds.paid_spot_pool_ngn
            acc["disco_retained_margin_ngn"] += ds.disco_retained_margin_ngn
            acc["market_shortfall_ngn"] += ds.market_shortfall_ngn
            acc["tariff_subsidy_ngn"] += ds.tariff_subsidy_ngn

        for gs in s.genco_settlements:
            acc = genco_acc[gs.unit_id]
            acc["energy_sold_mwh"] += gs.energy_sold_mwh
            acc["invoiced_ngn"] += gs.invoiced_ngn
            acc["realized_cash_ngn"] += gs.realized_cash_ngn
            acc["var_cost_ngn"] += gs.energy_sold_mwh * unit_srmc.get(gs.unit_id, 0.0)

    disco_summaries: list[DisCoFinancialSummary] = []
    for disco_id in sorted(disco_acc):
        a = disco_acc[disco_id]
        billed = a["billed_revenue_ngn"]
        collected = a["collected_revenue_ngn"]
        remitted = (
            a["paid_bilateral_ngn"]
            + a["paid_nbet_ngn"]
            + a["paid_market_fees_ngn"]
            + a["paid_spot_pool_ngn"]
        )
        shortfall = a["market_shortfall_ngn"]
        total_due = remitted + shortfall
        disco_summaries.append(
            DisCoFinancialSummary(
                disco_id=disco_id,
                intervals=int(a["intervals"]),
                energy_delivered_mwh=round(a["energy_delivered_mwh"], 4),
                billed_revenue_ngn=round(billed, 2),
                collected_revenue_ngn=round(collected, 2),
                weighted_atcc_loss_rate=round(
                    (1.0 - collected / billed) if billed > 0 else 0.0, 5
                ),
                paid_bilateral_ngn=round(a["paid_bilateral_ngn"], 2),
                paid_nbet_ngn=round(a["paid_nbet_ngn"], 2),
                paid_market_fees_ngn=round(a["paid_market_fees_ngn"], 2),
                paid_spot_pool_ngn=round(a["paid_spot_pool_ngn"], 2),
                total_remitted_ngn=round(remitted, 2),
                disco_retained_margin_ngn=round(a["disco_retained_margin_ngn"], 2),
                market_shortfall_ngn=round(shortfall, 2),
                tariff_subsidy_ngn=round(a["tariff_subsidy_ngn"], 2),
                remittance_coverage_ratio=round(
                    min(1.0, remitted / total_due) if total_due > 0 else 1.0, 5
                ),
            )
        )

    genco_summaries: list[GenCoFinancialSummary] = []
    for unit_id in sorted(genco_acc):
        a = genco_acc[unit_id]
        energy = a["energy_sold_mwh"]
        invoiced = a["invoiced_ngn"]
        realized = a["realized_cash_ngn"]
        var_cost = a["var_cost_ngn"]
        realized_rate = (realized / energy) if energy > 0 else 0.0
        gsa_floor = unit_gsa.get(unit_id)
        genco_summaries.append(
            GenCoFinancialSummary(
                unit_id=unit_id,
                fuel_type=unit_fuel.get(unit_id),
                energy_sold_mwh=round(energy, 4),
                invoiced_ngn=round(invoiced, 2),
                realized_cash_ngn=round(realized, 2),
                unpaid_receivables_ngn=round(max(0.0, invoiced - realized), 2),
                remittance_ratio=round(min(1.0, realized / invoiced) if invoiced > 0 else 1.0, 5),
                realized_ngn_per_mwh=round(realized_rate, 2),
                estimated_variable_cost_ngn=round(var_cost, 2),
                net_cash_margin_ngn=round(realized - var_cost, 2),
                gsa_breach=bool(
                    gsa_floor is not None and energy > 0 and realized_rate < gsa_floor
                ),
            )
        )

    intervals = len(steps)
    return MarketSettlementSummary(
        intervals=intervals,
        total_demand_mwh=round(total_demand_mwh, 4),
        total_dispatched_mwh=round(total_dispatched_mwh, 4),
        total_unserved_mwh=round(total_unserved_mwh, 4),
        average_spot_price_ngn_per_mwh=round(
            (spot_price_sum / intervals) if intervals > 0 else 0.0, 2
        ),
        total_invoiced_ngn=round(total_invoiced_ngn, 2),
        total_collected_ngn=round(total_collected_ngn, 2),
        total_remitted_ngn=round(total_remitted_ngn, 2),
        total_shortfall_ngn=round(total_shortfall_ngn, 2),
        total_mo_fees_ngn=round(total_mo_fees_ngn, 2),
        total_tariff_subsidy_ngn=round(total_subsidy_ngn, 2),
        system_remittance_ratio=round(
            min(1.0, total_remitted_ngn / total_invoiced_ngn) if total_invoiced_ngn > 0 else 1.0,
            5,
        ),
        disco_summaries=disco_summaries,
        genco_summaries=genco_summaries,
    )


def compare_waterfall_policies(
    snapshots: list[MarketSnapshot],
    policies: dict[str, tuple[str, ...]],
    *,
    mo_tsp_fee_ngn_per_mwh: float = 4500.0,
    clearing_engine: MarketClearingEngine | None = None,
) -> dict[str, MarketSettlementSummary]:
    """Compare alternative NERC escrow waterfall priority orderings on the same horizon."""
    from nassem.engine import NassemEngine

    results: dict[str, MarketSettlementSummary] = {}
    for name, order in policies.items():
        settlement = EscrowWaterfallSettlement(
            mo_tsp_fee_ngn_per_mwh=mo_tsp_fee_ngn_per_mwh,
            waterfall_order=order,
        )
        engine = NassemEngine(clearing_engine=clearing_engine, settlement_engine=settlement)
        steps = engine.run(snapshots)
        results[name] = summarize_settlement(snapshots, steps)
    return results


def apply_atcc_reduction(
    snapshots: list[MarketSnapshot],
    *,
    reduction_pp: float,
    disco_ids: set[str] | None = None,
    min_atcc_floor: float = 0.05,
) -> list[MarketSnapshot]:
    """Return copied snapshots with ATC&C losses reduced by `reduction_pp` (e.g. 0.10 = 10pp)."""
    if not (0.0 <= reduction_pp <= 1.0):
        raise ValueError("reduction_pp must lie in [0, 1].")

    updated_snaps: list[MarketSnapshot] = []
    for snap in snapshots:
        new_discos = []
        for disco in snap.discos:
            if disco_ids is None or disco.disco_id in disco_ids:
                new_bands = [
                    band.model_copy(
                        update={
                            "atcc_loss_rate": round(
                                max(min_atcc_floor, band.atcc_loss_rate - reduction_pp), 5
                            )
                        }
                    )
                    for band in disco.feeder_bands
                ]
                new_discos.append(disco.model_copy(update={"feeder_bands": new_bands}))
            else:
                new_discos.append(disco)
        updated_snaps.append(snap.model_copy(update={"discos": new_discos}))
    return updated_snaps


def evaluate_atcc_reduction_roi(
    snapshots: list[MarketSnapshot],
    *,
    reduction_pp: float,
    disco_ids: set[str] | None = None,
    engine: NassemEngine | None = None,
    min_atcc_floor: float = 0.05,
) -> AtccReductionImpact:
    """Measure cash collection, shortfall reduction, and remittance uplift from cutting ATC&C."""
    from nassem.engine import NassemEngine

    sim_engine = engine or NassemEngine()
    base_steps = sim_engine.run(snapshots)
    base_summary = summarize_settlement(snapshots, base_steps)

    improved_snaps = apply_atcc_reduction(
        snapshots,
        reduction_pp=reduction_pp,
        disco_ids=disco_ids,
        min_atcc_floor=min_atcc_floor,
    )
    imp_steps = sim_engine.run(improved_snaps)
    imp_summary = summarize_settlement(improved_snaps, imp_steps)

    targets = (
        sorted(disco_ids)
        if disco_ids is not None
        else sorted({d.disco_id for s in snapshots for d in s.discos})
    )
    return AtccReductionImpact(
        target_discos=targets,
        reduction_pp=reduction_pp,
        baseline=base_summary,
        improved=imp_summary,
        extra_cash_collected_ngn=round(
            imp_summary.total_collected_ngn - base_summary.total_collected_ngn, 2
        ),
        extra_wholesale_remitted_ngn=round(
            imp_summary.total_remitted_ngn - base_summary.total_remitted_ngn, 2
        ),
        shortfall_reduction_ngn=round(
            base_summary.total_shortfall_ngn - imp_summary.total_shortfall_ngn, 2
        ),
        remittance_ratio_gain_pp=round(
            (imp_summary.system_remittance_ratio - base_summary.system_remittance_ratio) * 100.0,
            3,
        ),
    )
