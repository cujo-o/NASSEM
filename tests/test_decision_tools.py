"""Track B Phase 4 tests: DisCo PPA sizing & GenCo counterparty credit comparison."""

from pathlib import Path

import pytest

from nassem.ingestion import JsonSnapshotLoader
from nassem.settlement import (
    CounterpartyOption,
    analyze_disco_ppa_sizing,
    compare_genco_counterparties,
)

MINI_SAMPLE = Path(__file__).resolve().parents[1] / "data" / "sample" / "mini_nesi.json"
BENCHMARK_48H = Path(__file__).resolve().parents[1] / "data" / "sample" / "nesi_48h_benchmark.json"


def test_disco_ppa_sizing_detects_overcontracting_and_protects_band_a() -> None:
    snap = JsonSnapshotLoader(MINI_SAMPLE).load()[0]
    # IKEDC nomination = 700 MW, Band A share = 55% (385 MW), AZURA_G1 avail = 450 MW.
    # Contracting 500 MW exceeds Azura's 450 MW -> triggers take-or-pay unused MWh penalty.
    report = analyze_disco_ppa_sizing(
        [snap],
        disco_id="IKEDC",
        genco_unit_id="AZURA_G1",
        candidate_mw_grid=[0.0, 200.0, 385.0, 500.0],
        ppa_price_ngn_per_mwh=95000.0,
        take_or_pay_penalty_rate=1.0,
        target_band_a_coverage=0.95,
    )

    by_mw = {p.contracted_mw: p for p in report.points}
    assert by_mw[0.0].band_a_coverage_ratio == 0.0
    assert by_mw[0.0].take_or_pay_penalty_ngn == 0.0

    assert by_mw[385.0].band_a_coverage_ratio == pytest.approx(1.0)
    assert by_mw[385.0].take_or_pay_unused_mwh == 0.0
    assert by_mw[385.0].take_or_pay_penalty_ngn == 0.0

    # Over-contracting at 500 MW incurs unused take-or-pay penalty & reduces net retained cash
    assert by_mw[500.0].take_or_pay_unused_mwh == pytest.approx(50.0)
    assert by_mw[500.0].take_or_pay_penalty_ngn == pytest.approx(50.0 * 95000.0)
    assert by_mw[385.0].disco_net_retained_cash_ngn > by_mw[500.0].disco_net_retained_cash_ngn

    # Recommends 385 MW (meets 95% Band A target without over-contracting penalty)
    assert report.recommended_mw == pytest.approx(385.0)


def test_genco_counterparty_comparison_ranks_realized_cash_over_nominal_invoice() -> None:
    snapshots = JsonSnapshotLoader(BENCHMARK_48H).load()[:12]

    options = [
        CounterpartyOption(
            label="IKEDC Bilateral PPA",
            channel="disco_bilateral",
            buyer_id="IKEDC",
            price_ngn_per_mwh=95000.0,
        ),
        CounterpartyOption(
            label="KAEDCO Bilateral PPA",
            channel="disco_bilateral",
            buyer_id="KAEDCO",
            price_ngn_per_mwh=95000.0,
        ),
        CounterpartyOption(
            label="CEB Sakete Export",
            channel="export",
            buyer_id="CEB_Benin_Togo",
            price_ngn_per_mwh=115000.0,
        ),
        CounterpartyOption(
            label="Spot Pool Only",
            channel="spot_pool",
            price_ngn_per_mwh=0.0,
        ),
    ]

    report = compare_genco_counterparties(
        snapshots,
        genco_unit_id="OLORUNSOGO",
        contracted_mw=150.0,
        options=options,
    )

    by_label = {o.label: o for o in report.outcomes}
    # Outcomes are ranked descending by realized cash
    assert report.outcomes[0].label == report.best_realized_cash_label
    assert report.outcomes[0].realized_cash_ngn >= report.outcomes[-1].realized_cash_ngn

    # At the exact same nominal PPA price (NGN 95k/MWh), IKEDC yields higher realized cash
    # and higher remittance ratio than high-ATC&C KAEDCO
    assert by_label["IKEDC Bilateral PPA"].remittance_ratio > (
        by_label["KAEDCO Bilateral PPA"].remittance_ratio
    )
    assert by_label["IKEDC Bilateral PPA"].realized_cash_ngn > (
        by_label["KAEDCO Bilateral PPA"].realized_cash_ngn
    )
    # CEB Sakete export boosts blended plant remittance well above spot-only
    # (residual uncontracted MW above 150 MW still clears in the domestic spot pool)
    assert by_label["CEB Sakete Export"].remittance_ratio > (
        by_label["Spot Pool Only"].remittance_ratio
    )
    assert by_label["CEB Sakete Export"].realized_cash_ngn > (
        by_label["IKEDC Bilateral PPA"].realized_cash_ngn
    )


def test_counterparty_remittance_cap_haircuts_only_direct_slice() -> None:
    snap = JsonSnapshotLoader(MINI_SAMPLE).load()[0]
    # KAINJI_H1 has 420 MW: 100 MW exported @ NGN 115,000/MWh + 320 MW sold to domestic spot.
    # A 0.80 cap on the export must cut ONLY 20% of the export invoice (NGN 2.30M),
    # never touching domestic spot cash.
    full = compare_genco_counterparties(
        [snap],
        genco_unit_id="KAINJI_H1",
        contracted_mw=100.0,
        options=[
            CounterpartyOption(
                label="Export 100%",
                channel="export",
                buyer_id="CEB_Benin_Togo",
                price_ngn_per_mwh=115000.0,
                counterparty_remittance_cap=1.0,
            ),
            CounterpartyOption(
                label="Export 80%",
                channel="export",
                buyer_id="CEB_Benin_Togo",
                price_ngn_per_mwh=115000.0,
                counterparty_remittance_cap=0.80,
            ),
        ],
    )
    by_lbl = {o.label: o for o in full.outcomes}
    expected_haircut = 100.0 * 115000.0 * 0.20  # NGN 2,300,000 strictly on the export slice
    actual_diff = by_lbl["Export 100%"].realized_cash_ngn - by_lbl["Export 80%"].realized_cash_ngn
    assert actual_diff == pytest.approx(expected_haircut)
