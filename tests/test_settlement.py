"""Track B starter tests: Band A-E revenue, ATC&C losses, PCAF subsidy, and escrow waterfall."""

from pathlib import Path

import pytest

from nassem.clearing import HybridMeritOrderClearing
from nassem.ingestion import JsonSnapshotLoader
from nassem.settlement import EscrowWaterfallSettlement

SAMPLE_FILE = Path(__file__).resolve().parents[1] / "data" / "sample" / "mini_nesi.json"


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

    # IKEDC pays all obligations with zero shortfall and retains positive distribution margin
    assert disco_by_id["IKEDC"].market_shortfall_ngn == 0.0
    assert disco_by_id["IKEDC"].paid_bilateral_ngn > 0.0
    assert disco_by_id["IKEDC"].disco_retained_margin_ngn > 0.0

    # KAEDCO incurs a wholesale shortfall, while paying MO/TSP fees in full under default priority
    assert disco_by_id["KAEDCO"].market_shortfall_ngn > 0.0
    assert disco_by_id["KAEDCO"].effective_atcc_loss_rate > 0.50
    assert disco_by_id["KAEDCO"].paid_market_fees_ngn == pytest.approx(450.0 * 4500.0)

    # Azura (bilateral PPA with Ikeja) achieves higher cash remittance than spot-only Shiroro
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
    # Add cost-reflective MYTO benchmark on KAEDCO Band B & C to verify PCAF subsidy hook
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
