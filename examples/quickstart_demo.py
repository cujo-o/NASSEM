"""Minimal end-to-end smoke demo using data/sample/mini_nesi.json."""

from pathlib import Path

from nassem import NassemEngine
from nassem.agents import SRMCGenCoAgent
from nassem.ingestion import JsonSnapshotLoader


def main() -> None:
    sample_path = Path(__file__).resolve().parents[1] / "data" / "sample" / "mini_nesi.json"
    snapshots = JsonSnapshotLoader(sample_path).load()
    snapshot = snapshots[0]

    agents = [SRMCGenCoAgent(unit) for unit in snapshot.gencos]
    engine = NassemEngine(agents=agents)
    result = engine.run_step(snapshot)

    c = result.clearing
    s = result.settlement

    print(f"=== NASSEM Smoke Run ({c.timestep}) ===")
    print(
        f"Demand: {c.total_demand_mw:.1f} MW | Dispatched: {c.total_dispatched_mw:.1f} MW | "
        f"Unserved: {c.unserved_energy_mw:.1f} MW | "
        f"Spot Price: NGN {c.clearing_price_ngn_per_mwh:,.0f}/MWh"
    )
    print("\n--- Dispatches by Statutory Tier ---")
    for d in c.dispatches:
        print(
            f"  {d.tier.value:<16} | {d.unit_id:<10} -> {str(d.buyer_id):<15} | "
            f"{d.dispatched_mw:6.1f} MW @ NGN {d.price_ngn_per_mwh:,.0f}/MWh"
        )

    print("\n--- DisCo Cash Waterfall (NGN) ---")
    for ds in s.disco_settlements:
        print(
            f"  {ds.disco_id:<10} | Delivered: {ds.energy_delivered_mwh:5.1f} MWh | "
            f"Eff. ATC&C: {ds.effective_atcc_loss_rate * 100:4.1f}% | "
            f"Collected: NGN {ds.collected_revenue_ngn:,.0f} | "
            f"Retained: NGN {ds.disco_retained_margin_ngn:,.0f} | "
            f"Shortfall: NGN {ds.market_shortfall_ngn:,.0f}"
        )

    print("\n--- GenCo Realized Cash & Remittance ---")
    for gs in s.genco_settlements:
        print(
            f"  {gs.unit_id:<10} | Sold: {gs.energy_sold_mwh:5.1f} MWh | "
            f"Invoiced: NGN {gs.invoiced_ngn:,.0f} | "
            f"Realized: NGN {gs.realized_cash_ngn:,.0f} ({gs.remittance_ratio * 100:5.1f}%)"
        )

    print("\n--- System Ledger Balance ---")
    print(
        f"  Invoiced: NGN {s.total_invoiced_ngn:,.0f} | "
        f"Remitted: NGN {s.total_remitted_ngn:,.0f} | "
        f"Shortfall: NGN {s.total_shortfall_ngn:,.0f} | "
        f"MO/TSP Fees: NGN {s.market_operator_fees_ngn:,.0f}"
    )


if __name__ == "__main__":
    main()
