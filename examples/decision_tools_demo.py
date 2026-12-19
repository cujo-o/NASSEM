"""Phase 4 Track B Demo: DisCo Bilateral PPA Sizing & GenCo Counterparty Credit Ranking."""

from pathlib import Path

from nassem.ingestion import JsonSnapshotLoader
from nassem.settlement import analyze_disco_ppa_sizing, compare_genco_counterparties

BENCHMARK = Path(__file__).resolve().parents[1] / "data" / "sample" / "nesi_48h_benchmark.json"


def main() -> None:
    snapshots = JsonSnapshotLoader(BENCHMARK).load()[:24]

    # 1. DisCo Bilateral PPA Sizing (IKEDC contracting with AZURA over 24 hours)
    ppa = analyze_disco_ppa_sizing(
        snapshots,
        disco_id="IKEDC",
        genco_unit_id="AZURA",
        candidate_mw_grid=[0.0, 150.0, 260.0, 360.0, 420.0],
        ppa_price_ngn_per_mwh=95000.0,
        take_or_pay_penalty_rate=1.0,
    )
    print(f"=== 1. DisCo PPA Sizing Sweep: {ppa.disco_id} x {ppa.genco_unit_id} (24h) ===")
    print(f"Recommended PPA Volume: {ppa.recommended_mw:.1f} MW")
    for pt in ppa.points:
        print(
            f"  {pt.contracted_mw:5.0f} MW | Band A Cov: {pt.band_a_coverage_ratio * 100:5.1f}% | "
            f"Unused ToP: {pt.take_or_pay_unused_mwh:6.1f} MWh | "
            f"Penalty: NGN {pt.take_or_pay_penalty_ngn / 1e6:6.1f}M | "
            f"Net Retained: NGN {pt.disco_net_retained_cash_ngn / 1e6:6.1f}M"
        )

    # 2. GenCo Counterparty Credit & Realized Cash Comparison (OLORUNSOGO 150 MW slice)
    credit = compare_genco_counterparties(
        snapshots,
        genco_unit_id="OLORUNSOGO",
        contracted_mw=150.0,
    )
    print(
        f"\n=== 2. GenCo Counterparty Credit Ranking: "
        f"{credit.genco_unit_id} ({credit.contracted_mw:.0f} MW, 24h) ==="
    )
    print(f"Best Realized Cash Option: {credit.best_realized_cash_label}")
    for o in credit.outcomes:
        flag = " [GSA BREACH]" if o.gsa_breach else ""
        print(
            f"  {o.label:<23} | Remit: {o.remittance_ratio * 100:5.1f}% | "
            f"Invoiced: NGN {o.invoiced_ngn / 1e6:6.1f}M | "
            f"Realized: NGN {o.realized_cash_ngn / 1e6:6.1f}M | "
            f"Net Margin: NGN {o.net_cash_margin_ngn / 1e6:6.1f}M{flag}"
        )


if __name__ == "__main__":
    main()
