"""Track B Phase 4: DisCo PPA Sizing & GenCo Counterparty Credit Decision Tools.

Directly addresses Sections 5 & 6 of the NASSEM technical proposal:
  - DisCo Bilateral PPA Sizing & Take-or-Pay Risk Analysis (Band A coverage vs.
    over-contracting take-or-pay penalties across hourly load variations)
  - GenCo Counterparty Credit & Realized Cash-Flow Comparison (Spot Pool vs. NBET
    Vesting vs. high/low-remittance DisCo PPAs vs. Eligible Customers vs. Exports)
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from nassem.models.market import (
    BilateralContract,
    ContractTier,
    ExportObligation,
    MarketSnapshot,
    TariffBand,
)
from nassem.settlement.analytics import summarize_settlement

if TYPE_CHECKING:
    from nassem.engine import NassemEngine


class PpaSizingPoint(BaseModel):
    """Commercial and risk metrics for one candidate DisCo bilateral PPA volume."""

    contracted_mw: float = Field(ge=0.0)
    energy_delivered_mwh: float = Field(ge=0.0)
    effective_bilateral_mwh: float = Field(ge=0.0)
    take_or_pay_unused_mwh: float = Field(ge=0.0)
    take_or_pay_penalty_ngn: float = Field(ge=0.0)
    band_a_demand_mwh: float = Field(ge=0.0)
    band_a_coverage_ratio: float = Field(ge=0.0, le=1.0)
    disco_wholesale_cost_ngn: float = Field(ge=0.0)
    disco_market_shortfall_ngn: float = Field(ge=0.0)
    disco_net_retained_cash_ngn: float
    effective_landed_cost_ngn_per_mwh: float = Field(ge=0.0)


class PpaSizingReport(BaseModel):
    """Sweep of candidate bilateral PPA sizes for a single DisCo and GenCo."""

    disco_id: str
    genco_unit_id: str
    ppa_price_ngn_per_mwh: float = Field(ge=0.0)
    take_or_pay_penalty_rate: float = Field(ge=0.0, le=1.0)
    recommended_mw: float = Field(ge=0.0)
    points: list[PpaSizingPoint] = Field(default_factory=list)


class CounterpartyOption(BaseModel):
    """A candidate off-take structure for evaluating true GenCo Naira cash realization."""

    label: str
    channel: Literal[
        "spot_pool",
        "nbet_vesting",
        "disco_bilateral",
        "eligible_customer",
        "export",
    ]
    buyer_id: str | None = None
    price_ngn_per_mwh: float = Field(default=90000.0, ge=0.0)
    intertie_bus_id: str = "SAKETE 3 330.00"
    counterparty_remittance_cap: float = Field(
        default=1.0,
        gt=0.0,
        le=1.0,
        description="Optional credit/FX realization cap for direct EC or export off-takers.",
    )


class CounterpartyCreditOutcome(BaseModel):
    """Realized cash-flow and GSA solvency outcome for one GenCo off-take option."""

    label: str
    channel: str
    buyer_id: str | None = None
    energy_sold_mwh: float = Field(ge=0.0)
    invoiced_ngn: float = Field(ge=0.0)
    realized_cash_ngn: float = Field(ge=0.0)
    unpaid_receivables_ngn: float = Field(ge=0.0)
    remittance_ratio: float = Field(ge=0.0, le=1.0)
    realized_ngn_per_mwh: float = Field(ge=0.0)
    estimated_variable_cost_ngn: float = Field(ge=0.0)
    net_cash_margin_ngn: float
    gsa_breach: bool = False


class CounterpartyCreditReport(BaseModel):
    """Side-by-side GenCo cash realization comparison ranked by realized Naira cash."""

    genco_unit_id: str
    contracted_mw: float = Field(ge=0.0)
    best_realized_cash_label: str
    outcomes: list[CounterpartyCreditOutcome] = Field(default_factory=list)


def _band_a_share(snapshot: MarketSnapshot, disco_id: str) -> float:
    for d in snapshot.discos:
        if d.disco_id != disco_id:
            continue
        total_share = sum(b.demand_share for b in d.feeder_bands)
        if total_share <= 0:
            return 0.0
        band_a = sum(b.demand_share for b in d.feeder_bands if b.band == TariffBand.A)
        return band_a / total_share
    return 0.0


def analyze_disco_ppa_sizing(
    snapshots: list[MarketSnapshot],
    *,
    disco_id: str,
    genco_unit_id: str,
    candidate_mw_grid: list[float],
    ppa_price_ngn_per_mwh: float,
    take_or_pay_penalty_rate: float = 1.0,
    target_band_a_coverage: float = 0.95,
    replace_existing_disco_ppas: bool = True,
    engine: NassemEngine | None = None,
) -> PpaSizingReport:
    """Sweep candidate bilateral PPA MW sizes for a DisCo to balance Band A vs. take-or-pay risk."""
    from nassem.engine import NassemEngine

    if not snapshots:
        raise ValueError("snapshots must not be empty.")
    if not candidate_mw_grid:
        raise ValueError("candidate_mw_grid must contain at least one MW value.")
    if any(mw < 0 for mw in candidate_mw_grid):
        raise ValueError("All candidate_mw_grid entries must be non-negative.")

    sim_engine = engine or NassemEngine()
    points: list[PpaSizingPoint] = []

    for contracted_mw in sorted(set(candidate_mw_grid)):
        scenario_snaps: list[MarketSnapshot] = []
        for snap in snapshots:
            existing = [
                c
                for c in snap.bilateral_contracts
                if not (
                    replace_existing_disco_ppas
                    and c.tier == ContractTier.BILATERAL_FIRM
                    and c.buyer_id == disco_id
                )
            ]
            if contracted_mw > 0:
                existing.append(
                    BilateralContract(
                        contract_id=f"CANDIDATE_PPA_{genco_unit_id}_{disco_id}",
                        genco_unit_id=genco_unit_id,
                        buyer_id=disco_id,
                        contracted_mw=contracted_mw,
                        price_ngn_per_mwh=ppa_price_ngn_per_mwh,
                        tier=ContractTier.BILATERAL_FIRM,
                        take_or_pay=True,
                    )
                )
            scenario_snaps.append(snap.model_copy(update={"bilateral_contracts": existing}))

        steps = sim_engine.run(scenario_snaps)
        summary = summarize_settlement(scenario_snaps, steps)
        disco_summary = next((d for d in summary.disco_summaries if d.disco_id == disco_id), None)
        if disco_summary is None:
            raise ValueError(f"DisCo '{disco_id}' was not found in snapshots.")

        effective_bilat_mwh = 0.0
        contracted_mwh_total = 0.0
        band_a_demand_mwh = 0.0
        for snap, step in zip(scenario_snaps, steps, strict=True):
            dur = step.clearing.duration_hours
            contracted_mwh_total += contracted_mw * dur
            for d in snap.discos:
                if d.disco_id == disco_id:
                    band_a_demand_mwh += d.nomination_mw * dur * _band_a_share(snap, disco_id)
                    break
            for disp in step.clearing.dispatches:
                if (
                    disp.tier == ContractTier.BILATERAL_FIRM
                    and disp.buyer_id == disco_id
                    and disp.unit_id == genco_unit_id
                ):
                    effective_bilat_mwh += disp.dispatched_mw * dur

        unused_mwh = max(0.0, contracted_mwh_total - effective_bilat_mwh)
        penalty_ngn = unused_mwh * ppa_price_ngn_per_mwh * take_or_pay_penalty_rate
        band_a_cov = (
            min(1.0, effective_bilat_mwh / band_a_demand_mwh) if band_a_demand_mwh > 0 else 1.0
        )
        total_due_base = disco_summary.total_remitted_ngn + disco_summary.market_shortfall_ngn
        total_cost = total_due_base + penalty_ngn
        net_retained = disco_summary.disco_retained_margin_ngn - penalty_ngn
        landed = (
            total_cost / disco_summary.energy_delivered_mwh
            if disco_summary.energy_delivered_mwh > 0
            else 0.0
        )

        points.append(
            PpaSizingPoint(
                contracted_mw=round(contracted_mw, 3),
                energy_delivered_mwh=disco_summary.energy_delivered_mwh,
                effective_bilateral_mwh=round(effective_bilat_mwh, 4),
                take_or_pay_unused_mwh=round(unused_mwh, 4),
                take_or_pay_penalty_ngn=round(penalty_ngn, 2),
                band_a_demand_mwh=round(band_a_demand_mwh, 4),
                band_a_coverage_ratio=round(band_a_cov, 5),
                disco_wholesale_cost_ngn=round(total_cost, 2),
                disco_market_shortfall_ngn=disco_summary.market_shortfall_ngn,
                disco_net_retained_cash_ngn=round(net_retained, 2),
                effective_landed_cost_ngn_per_mwh=round(landed, 2),
            )
        )

    # Recommend the point meeting Band A target with highest net retained cash (lowest penalty),
    # or the highest Band A coverage point if none reaches the target threshold.
    qualifying = [p for p in points if p.band_a_coverage_ratio >= target_band_a_coverage]
    if qualifying:
        best = max(qualifying, key=lambda p: (p.disco_net_retained_cash_ngn, -p.contracted_mw))
    else:
        best = max(points, key=lambda p: (p.band_a_coverage_ratio, p.disco_net_retained_cash_ngn))

    return PpaSizingReport(
        disco_id=disco_id,
        genco_unit_id=genco_unit_id,
        ppa_price_ngn_per_mwh=ppa_price_ngn_per_mwh,
        take_or_pay_penalty_rate=take_or_pay_penalty_rate,
        recommended_mw=best.contracted_mw,
        points=points,
    )


def default_counterparty_options(
    snapshots: list[MarketSnapshot],
    *,
    ppa_price_ngn_per_mwh: float = 95000.0,
    vesting_price_ngn_per_mwh: float = 88000.0,
    export_price_ngn_per_mwh: float = 115000.0,
) -> list[CounterpartyOption]:
    """Build a representative Nigerian GenCo off-take menu from DisCos present in `snapshots`."""
    disco_ids = {d.disco_id for d in snapshots[0].discos}
    options: list[CounterpartyOption] = [
        CounterpartyOption(label="Spot Pool Only", channel="spot_pool", price_ngn_per_mwh=0.0),
        CounterpartyOption(
            label="NBET Vesting Pool",
            channel="nbet_vesting",
            buyer_id="NBET_POOL",
            price_ngn_per_mwh=vesting_price_ngn_per_mwh,
        ),
    ]
    if "IKEDC" in disco_ids:
        options.append(
            CounterpartyOption(
                label="IKEDC Bilateral PPA",
                channel="disco_bilateral",
                buyer_id="IKEDC",
                price_ngn_per_mwh=ppa_price_ngn_per_mwh,
            )
        )
    if "KAEDCO" in disco_ids:
        options.append(
            CounterpartyOption(
                label="KAEDCO Bilateral PPA",
                channel="disco_bilateral",
                buyer_id="KAEDCO",
                price_ngn_per_mwh=ppa_price_ngn_per_mwh,
            )
        )
    options.append(
        CounterpartyOption(
            label="Eligible Customer PPA",
            channel="eligible_customer",
            buyer_id="INDUSTRIAL_EC_01",
            price_ngn_per_mwh=ppa_price_ngn_per_mwh + 3000.0,
        )
    )
    options.append(
        CounterpartyOption(
            label="CEB Sakete Export",
            channel="export",
            buyer_id="CEB_Benin_Togo",
            price_ngn_per_mwh=export_price_ngn_per_mwh,
            intertie_bus_id="SAKETE 3 330.00",
        )
    )
    return options


def compare_genco_counterparties(
    snapshots: list[MarketSnapshot],
    *,
    genco_unit_id: str,
    contracted_mw: float,
    options: list[CounterpartyOption] | None = None,
    replace_existing_unit_contracts: bool = True,
    engine: NassemEngine | None = None,
) -> CounterpartyCreditReport:
    """Compare realized Naira cash flows for a GenCo across NESI off-take counterparties."""
    from nassem.engine import NassemEngine

    if not snapshots:
        raise ValueError("snapshots must not be empty.")
    if contracted_mw <= 0:
        raise ValueError("contracted_mw must be positive.")

    sim_engine = engine or NassemEngine()
    candidate_options = options or default_counterparty_options(snapshots)
    outcomes: list[CounterpartyCreditOutcome] = []

    for opt in candidate_options:
        scenario_snaps: list[MarketSnapshot] = []
        for snap in snapshots:
            contracts = (
                [c for c in snap.bilateral_contracts if c.genco_unit_id != genco_unit_id]
                if replace_existing_unit_contracts
                else list(snap.bilateral_contracts)
            )
            exports = (
                [e for e in snap.exports if e.genco_unit_id != genco_unit_id]
                if replace_existing_unit_contracts
                else list(snap.exports)
            )

            if opt.channel == "nbet_vesting":
                contracts.append(
                    BilateralContract(
                        contract_id=f"CAND_VEST_{genco_unit_id}",
                        genco_unit_id=genco_unit_id,
                        buyer_id=opt.buyer_id or "NBET_POOL",
                        contracted_mw=contracted_mw,
                        price_ngn_per_mwh=opt.price_ngn_per_mwh,
                        tier=ContractTier.NBET_VESTING,
                        take_or_pay=False,
                    )
                )
            elif opt.channel in ("disco_bilateral", "eligible_customer"):
                buyer = opt.buyer_id or (
                    "INDUSTRIAL_EC_01" if opt.channel == "eligible_customer" else "IKEDC"
                )
                contracts.append(
                    BilateralContract(
                        contract_id=f"CAND_BILAT_{genco_unit_id}_{buyer}",
                        genco_unit_id=genco_unit_id,
                        buyer_id=buyer,
                        contracted_mw=contracted_mw,
                        price_ngn_per_mwh=opt.price_ngn_per_mwh,
                        tier=ContractTier.BILATERAL_FIRM,
                        take_or_pay=True,
                    )
                )
            elif opt.channel == "export":
                exports.append(
                    ExportObligation(
                        export_id=f"CAND_EXP_{genco_unit_id}",
                        counterparty=opt.buyer_id or "CEB_Benin_Togo",
                        intertie_bus_id=opt.intertie_bus_id,
                        genco_unit_id=genco_unit_id,
                        scheduled_mw=contracted_mw,
                        price_ngn_per_mwh=opt.price_ngn_per_mwh,
                    )
                )

            scenario_snaps.append(
                snap.model_copy(
                    update={"bilateral_contracts": contracts, "exports": exports}
                )
            )

        steps = sim_engine.run(scenario_snaps)
        summary = summarize_settlement(scenario_snaps, steps)
        gs = next((g for g in summary.genco_summaries if g.unit_id == genco_unit_id), None)
        if gs is None:
            raise ValueError(f"GenCo unit '{genco_unit_id}' was not found in snapshots.")

        # Apply `counterparty_remittance_cap` strictly to the direct export / Eligible Customer
        # invoice slice so residual domestic spot revenue is never over-haircut.
        realized_cash = gs.realized_cash_ngn
        if opt.channel in ("eligible_customer", "export") and opt.counterparty_remittance_cap < 1.0:
            disco_ids = {d.disco_id for d in scenario_snaps[0].discos}
            direct_inv = 0.0
            for step in steps:
                dur = step.clearing.duration_hours
                for disp in step.clearing.dispatches:
                    if disp.unit_id != genco_unit_id:
                        continue
                    is_target_export = (
                        opt.channel == "export" and disp.tier == ContractTier.EXPORT_PRIORITY
                    )
                    is_target_ec = (
                        opt.channel == "eligible_customer"
                        and disp.tier == ContractTier.BILATERAL_FIRM
                        and disp.buyer_id is not None
                        and disp.buyer_id not in disco_ids
                    )
                    if is_target_export or is_target_ec:
                        direct_inv += disp.dispatched_mw * dur * disp.price_ngn_per_mwh
            haircut = direct_inv * (1.0 - opt.counterparty_remittance_cap)
            realized_cash = round(max(0.0, gs.realized_cash_ngn - haircut), 2)

        unpaid = round(max(0.0, gs.invoiced_ngn - realized_cash), 2)
        remit_ratio = (
            round(min(1.0, realized_cash / gs.invoiced_ngn), 5) if gs.invoiced_ngn > 0 else 1.0
        )
        realized_rate = (
            round(realized_cash / gs.energy_sold_mwh, 2) if gs.energy_sold_mwh > 0 else 0.0
        )
        net_margin = round(realized_cash - gs.estimated_variable_cost_ngn, 2)
        unit_meta = next(
            (u for u in scenario_snaps[0].gencos if u.unit_id == genco_unit_id), None
        )
        gsa_floor = unit_meta.gsa_take_or_pay_ngn_per_mwh if unit_meta else None
        gsa_breach = bool(
            gsa_floor is not None and gs.energy_sold_mwh > 0 and realized_rate < gsa_floor
        )

        outcomes.append(
            CounterpartyCreditOutcome(
                label=opt.label,
                channel=opt.channel,
                buyer_id=opt.buyer_id,
                energy_sold_mwh=gs.energy_sold_mwh,
                invoiced_ngn=gs.invoiced_ngn,
                realized_cash_ngn=realized_cash,
                unpaid_receivables_ngn=unpaid,
                remittance_ratio=remit_ratio,
                realized_ngn_per_mwh=realized_rate,
                estimated_variable_cost_ngn=gs.estimated_variable_cost_ngn,
                net_cash_margin_ngn=net_margin,
                gsa_breach=gsa_breach,
            )
        )

    outcomes.sort(key=lambda o: o.realized_cash_ngn, reverse=True)
    return CounterpartyCreditReport(
        genco_unit_id=genco_unit_id,
        contracted_mw=contracted_mw,
        best_realized_cash_label=outcomes[0].label if outcomes else "",
        outcomes=outcomes,
    )
