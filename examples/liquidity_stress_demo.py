"""Phase 2 Track B Demo: DisCo/GenCo P&L, ATC&C ROI, and Gas-Liquidity Feedback Loop."""

from pathlib import Path

from nassem import NassemEngine
from nassem.ingestion import JsonSnapshotLoader
from nassem.settlement import (
    GasLiquidityFeedback,
    compare_waterfall_policies,
    evaluate_atcc_reduction_roi,
    summarize_settlement,
)

BENCHMARK = Path(__file__).resolve().parents[1] / "data" / "sample" / "nesi_48h_benchmark.json"


def main() -> None:
    snapshots = JsonSnapshotLoader(BENCHMARK).load()

    # 1. Baseline 48-hour DisCo & GenCo P&L summary
    steps = NassemEngine().run(snapshots)
    summary = summarize_settlement(snapshots, steps)

    print("=== 1. 48-Hour NESI Financial Summary (June 1-2, 2026) ===")
    print(
        f"Invoiced: NGN {summary.total_invoiced_ngn / 1e9:.2f}B | "
        f"Remitted: NGN {summary.total_remitted_ngn / 1e9:.2f}B "
        f"({summary.system_remittance_ratio * 100:.1f}%) | "
        f"Shortfall: NGN {summary.total_shortfall_ngn / 1e9:.2f}B | "
        f"PCAF Subsidy: NGN {summary.total_tariff_subsidy_ngn / 1e9:.2f}B"
    )

    print("\nTop 4 Highest-Shortfall DisCos (48h):")
    worst_discos = sorted(
        summary.disco_summaries, key=lambda d: d.market_shortfall_ngn, reverse=True
    )[:4]
    for d in worst_discos:
        print(
            f"  {d.disco_id:<7} | Eff. ATC&C: {d.weighted_atcc_loss_rate * 100:4.1f}% | "
            f"Coverage: {d.remittance_coverage_ratio * 100:5.1f}% | "
            f"Shortfall: NGN {d.market_shortfall_ngn / 1e6:7.1f}M"
        )

    print("\nGenCo Cash Realization & Margin Comparison (48h):")
    for g in sorted(summary.genco_summaries, key=lambda x: x.remittance_ratio, reverse=True):
        flag = " [GSA BREACH]" if g.gsa_breach else ""
        print(
            f"  {g.unit_id:<11} | Sold: {g.energy_sold_mwh:7.0f} MWh | "
            f"Remit: {g.remittance_ratio * 100:5.1f}% | "
            f"Realized: NGN {g.realized_ngn_per_mwh:8,.0f}/MWh{flag}"
        )

    # 2. ATC&C Loss-Reduction ROI on KAEDCO, JEDC, YEDC (-15 percentage points)
    impact = evaluate_atcc_reduction_roi(
        snapshots,
        reduction_pp=0.15,
        disco_ids={"KAEDCO", "JEDC", "YEDC"},
    )
    print("\n=== 2. ATC&C -15pp Investment ROI (KAEDCO, JEDC, YEDC over 48h) ===")
    print(
        f"Extra Cash Collected: NGN {impact.extra_cash_collected_ngn / 1e6:,.1f}M | "
        f"Shortfall Cut: NGN {impact.shortfall_reduction_ngn / 1e6:,.1f}M | "
        f"System Remittance Gain: +{impact.remittance_ratio_gain_pp:.2f} pp"
    )

    # 3. Escrow Priority Policy Comparison
    policies = compare_waterfall_policies(
        snapshots,
        {
            "mo_first": ("market_fees", "bilateral", "nbet", "spot"),
            "bilateral_first": ("bilateral", "nbet", "market_fees", "spot"),
        },
    )
    print("\n=== 3. NERC Escrow Priority Comparison ===")
    for name, res in policies.items():
        print(
            f"  {name:<16} | MO/TSP Fees Paid: NGN {res.total_mo_fees_ngn / 1e6:7.1f}M | "
            f"System Remittance: {res.system_remittance_ratio * 100:5.2f}%"
        )

    # 4. Gas-Liquidity Feedback Stress Test (worsened +20pp nationwide collection shock)
    stressed = []
    for snap in snapshots:
        new_discos = []
        for d in snap.discos:
            new_bands = [
                b.model_copy(update={"atcc_loss_rate": min(0.90, b.atcc_loss_rate + 0.20)})
                for b in d.feeder_bands
            ]
            new_discos.append(d.model_copy(update={"feeder_bands": new_bands}))
        stressed.append(snap.model_copy(update={"discos": new_discos}))

    fb = GasLiquidityFeedback(review_window_steps=24, min_availability_factor=0.35)
    fb_res = fb.run(stressed)
    derated = [e for e in fb_res.events if e.status == "derated"]
    print(f"\n=== 4. Gas-Liquidity Feedback Stress Test ({len(derated)} derating events) ===")
    for ev in derated[:6]:
        print(
            f"  Win {ev.window_index} | {ev.unit_id:<11} | "
            f"Realized: NGN {ev.realized_ngn_per_mwh:,.0f}/MWh < "
            f"GSA Floor NGN {ev.gsa_threshold_ngn_per_mwh:,.0f}/MWh | "
            f"Avail: {ev.prev_availability_factor * 100:.0f}% -> "
            f"{ev.new_availability_factor * 100:.0f}%"
        )


if __name__ == "__main__":
    main()
