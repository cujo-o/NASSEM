"""Track B tests: Band A-E revenue, ATC&C losses, escrow waterfall, P&Ls & gas-liquidity loop."""

from pathlib import Path

import pytest

from nassem import NassemEngine
from nassem.clearing import HybridMeritOrderClearing
from nassem.ingestion import JsonSnapshotLoader
from nassem.settlement import (
    EscrowWaterfallSettlement,
    GasLiquidityFeedback,
    compare_waterfall_policies,
    evaluate_atcc_reduction_roi,
    summarize_settlement,
)

SAMPLE_FILE = Path(__file__).resolve().parents[1] / "data" / "sample" / "mini_nesi.json"
BENCHMARK_48H = Path(__file__).resolve().parents[1] / "data" / "sample" / "nesi_48h_benchmark.json"


def _assert_ledger_balances(settlement) -> None:
    """Verify airtight double-entry Naira accounting identities."""
    assert settlement.total_invoiced_ngn == pytest.approx(
        settlement.total_remitted_ngn + settlement.total_shortfall_ngn
    )
    retained_total = sum(d.disco_retained_margin_ngn for d in settlement.disco_settlements)
    assert settlement.total_collected_ngn == pytest.approx(
        settlement.total_remitted_ngn + retained_total
    )
    genco_cash_total = sum(g.realized_cash_ngn for g in settlement.genco_settlements)
    assert settlement.total_remitted_ngn == pytest.approx(
        genco_cash_total + settlement.market_operator_fees_ngn
    )


def test_escrow_waterfall_captures_atcc_shortfall_and_bilateral_priority() -> None:
    snapshot = JsonSnapshotLoader(SAMPLE_FILE).load()[0]
    clearing = HybridMeritOrderClearing().clear(snapshot)
    settlement = EscrowWaterfallSettlement().settle(snapshot, clearing)

    _assert_ledger_balances(settlement)

    disco_by_id = {d.disco_id: d for d in settlement.disco_settlements}
    genco_by_id = {g.unit_id: g for g in settlement.genco_settlements}

    assert disco_by_id["IKEDC"].market_shortfall_ngn == 0.0
    assert disco_by_id["IKEDC"].paid_bilateral_ngn > 0.0
    assert disco_by_id["IKEDC"].disco_retained_margin_ngn > 0.0

    assert disco_by_id["KAEDCO"].market_shortfall_ngn > 0.0
    assert disco_by_id["KAEDCO"].effective_atcc_loss_rate > 0.50
    assert disco_by_id["KAEDCO"].paid_market_fees_ngn == pytest.approx(450.0 * 4500.0)

    assert genco_by_id["AZURA_G1"].remittance_ratio > genco_by_id["SHIRORO_H1"].remittance_ratio


def test_eligible_customer_bilateral_included_in_system_totals() -> None:
    snapshot = JsonSnapshotLoader(SAMPLE_FILE).load()[0]
    snapshot.bilateral_contracts[0].buyer_id = "DANGOTE_CEMENT_EC"

    clearing = HybridMeritOrderClearing().clear(snapshot)
    settlement = EscrowWaterfallSettlement().settle(snapshot, clearing)

    assert clearing.total_demand_mw == pytest.approx(1500.0)
    assert clearing.total_dispatched_mw == pytest.approx(1500.0)
    assert clearing.unserved_energy_mw == 0.0

    genco_invoiced = sum(g.invoiced_ngn for g in settlement.genco_settlements)
    assert settlement.total_invoiced_ngn >= genco_invoiced
    _assert_ledger_balances(settlement)


def test_configurable_waterfall_order_and_pcaf_subsidy() -> None:
    snapshot = JsonSnapshotLoader(SAMPLE_FILE).load()[0]
    for band in snapshot.discos[1].feeder_bands:
        if band.band in ("B", "C"):
            band.cost_reflective_tariff_ngn_per_mwh = 120000.0

    clearing = HybridMeritOrderClearing().clear(snapshot)
    engine = EscrowWaterfallSettlement(
        mo_tsp_fee_ngn_per_mwh=5000.0,
        waterfall_order=("bilateral", "nbet", "market_fees", "spot"),
    )
    settlement = engine.settle(snapshot, clearing)

    _assert_ledger_balances(settlement)
    assert settlement.total_tariff_subsidy_ngn > 0.0


def test_summarize_settlement_and_atcc_reduction_roi() -> None:
    snapshots = JsonSnapshotLoader(BENCHMARK_48H).load()[:24]
    steps = NassemEngine().run(snapshots)
    summary = summarize_settlement(snapshots, steps)

    assert summary.intervals == 24
    assert len(summary.disco_summaries) == 12
    assert len(summary.genco_summaries) == 10
    assert summary.total_invoiced_ngn == pytest.approx(
        summary.total_remitted_ngn + summary.total_shortfall_ngn, abs=1.0
    )

    # Cutting KAEDCO ATC&C by 15 percentage points must reduce shortfall & raise remittance
    impact = evaluate_atcc_reduction_roi(snapshots, reduction_pp=0.15, disco_ids={"KAEDCO"})
    assert impact.target_discos == ["KAEDCO"]
    assert impact.extra_cash_collected_ngn > 0.0
    assert impact.shortfall_reduction_ngn > 0.0
    assert impact.remittance_ratio_gain_pp > 0.0


def test_compare_waterfall_policies_shifts_cash_priority() -> None:
    # Severe liquidity squeeze on KAEDCO with a firm bilateral contract so priority order matters
    snap = JsonSnapshotLoader(SAMPLE_FILE).load()[0]
    snap.bilateral_contracts[0].buyer_id = "KAEDCO"
    snap.bilateral_contracts[0].contracted_mw = 200.0

    comparison = compare_waterfall_policies(
        [snap],
        {
            "mo_first": ("market_fees", "bilateral", "nbet", "spot"),
            "bilateral_first": ("bilateral", "nbet", "market_fees", "spot"),
        },
    )

    mo_first = comparison["mo_first"]
    bilat_first = comparison["bilateral_first"]
    # When MO fees sit first, MO collects more fees; when bilateral sits first, Azura collects more
    assert mo_first.total_mo_fees_ngn > bilat_first.total_mo_fees_ngn
    azura_mo = next(g for g in mo_first.genco_summaries if g.unit_id == "AZURA_G1")
    azura_bilat = next(g for g in bilat_first.genco_summaries if g.unit_id == "AZURA_G1")
    assert azura_bilat.realized_cash_ngn > azura_mo.realized_cash_ngn


def test_gas_liquidity_feedback_derates_underpaid_thermal_and_recovers() -> None:
    base = JsonSnapshotLoader(SAMPLE_FILE).load()[0]

    # Window 0 & 1: severe ATC&C crisis across BOTH DisCos so Egbin's realized NGN/MWh < GSA floor
    crisis = base.model_copy(deep=True)
    for disco in crisis.discos:
        for band in disco.feeder_bands:
            band.atcc_loss_rate = 0.85

    # Window 2: DisCos recover collection discipline -> thermal capacity should begin recovering
    healthy = base.model_copy(deep=True)
    for disco in healthy.discos:
        for band in disco.feeder_bands:
            band.atcc_loss_rate = 0.10

    snaps = [
        crisis.model_copy(update={"timestep": "2026-07-15T01:00:00+01:00"}),
        crisis.model_copy(update={"timestep": "2026-07-15T02:00:00+01:00"}),
        healthy.model_copy(update={"timestep": "2026-07-15T03:00:00+01:00"}),
    ]

    loop = GasLiquidityFeedback(
        review_window_steps=1,
        min_availability_factor=0.35,
        derate_sensitivity=1.0,
        recovery_step=0.20,
    )
    res = loop.run(snaps)

    assert len(res.steps) == 3
    # Hydro units are never tracked in GSA gas-liquidity availability factors
    assert "KAINJI_H1" not in res.final_availability_factors

    egbin_events = [e for e in res.events if e.unit_id == "EGBIN_ST1"]
    assert len(egbin_events) == 3
    # Window 0: Egbin realized NGN/MWh falls below GSA floor (70k) -> derated
    assert egbin_events[0].status == "derated"
    assert egbin_events[0].new_availability_factor < 1.0
    # Window 2: Healthy collections -> Egbin recovers availability toward 1.0
    assert egbin_events[2].status == "recovered"
    assert egbin_events[2].new_availability_factor > egbin_events[1].new_availability_factor
