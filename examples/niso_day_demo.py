"""Run a real 24-hour NESI simulation from NISO Excel workbooks (Track B demo).

Requires the local gitignored NISO data folder under `data/complete niso files/`.
"""

from pathlib import Path

from nassem import NassemEngine
from nassem.ingestion import NisoNhrExcelLoader

ROOT = Path(__file__).resolve().parents[1] / "data" / "complete niso files"
TECH = (
    ROOT
    / "Final Technical Data to Support Research_ML4PS_FUT Minna_July 2026"
    / "Final Technical Data to Support Research_ML4PS_FUT Minna_July 2026"
    / "Final Modelling Data to Support Research_ML4PS_FUT Minna_July_2026.xlsx"
)


def main() -> None:
    if not ROOT.exists() or not TECH.exists():
        print(
            "Local NISO dataset not found under `data/complete niso files/`.\n"
            "Use `examples/quickstart_demo.py` for the built-in sample fixture."
        )
        return

    loader = NisoNhrExcelLoader(
        ROOT / "NHR  JUNE 2026",
        technical_workbook_path=TECH,
        start_date="2026-06-01",
        end_date="2026-06-01",
        availability_factor=0.55,
    )
    snapshots = loader.load()
    results = NassemEngine().run(snapshots)

    total_demand_mwh = sum(r.clearing.total_demand_mw for r in results)
    total_disp_mwh = sum(r.clearing.total_dispatched_mw for r in results)
    total_inv = sum(r.settlement.total_invoiced_ngn for r in results)
    total_rem = sum(r.settlement.total_remitted_ngn for r in results)
    total_short = sum(r.settlement.total_shortfall_ngn for r in results)
    total_pcaf = sum(r.settlement.total_tariff_subsidy_ngn for r in results)

    print("=== NASSEM Real NISO 24-Hour Simulation (2026-06-01) ===")
    print(f"Intervals: {len(results)} hrs | Plants: {len(snapshots[0].gencos)}")
    print(
        f"Demand: {total_demand_mwh:,.1f} MWh | Dispatched: {total_disp_mwh:,.1f} MWh | "
        f"Unserved: {total_demand_mwh - total_disp_mwh:,.1f} MWh"
    )
    print(
        f"Invoiced: NGN {total_inv / 1e9:.2f}B | Remitted: NGN {total_rem / 1e9:.2f}B | "
        f"Shortfall: NGN {total_short / 1e9:.2f}B | PCAF Subsidy: NGN {total_pcaf / 1e9:.2f}B"
    )


if __name__ == "__main__":
    main()
