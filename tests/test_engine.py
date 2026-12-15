"""Shared end-to-end smoke tests wiring ingestion -> agents -> clearing -> grid -> settlement."""

from pathlib import Path

from nassem import NassemEngine
from nassem.agents import SRMCGenCoAgent
from nassem.clearing import HybridMeritOrderClearing
from nassem.ingestion import JsonSnapshotLoader
from nassem.models.market import ClearingResult, MarketBid, MarketSnapshot

SAMPLE_FILE = Path(__file__).resolve().parents[1] / "data" / "sample" / "mini_nesi.json"


def test_end_to_end_smoke_step() -> None:
    snapshots = JsonSnapshotLoader(SAMPLE_FILE).load()
    agents = [SRMCGenCoAgent(unit) for unit in snapshots[0].gencos]

    results = NassemEngine(agents=agents).run(snapshots)

    assert len(results) == 1
    step = results[0]
    assert step.grid_audit.converged is True
    assert step.grid_audit.source == "passthrough"
    assert step.settlement.total_shortfall_ngn > 0.0
    assert all(0.0 <= a.last_remittance_ratio <= 1.0 for a in agents)


def test_engine_calls_clear_horizon_for_coupled_multi_period_runs() -> None:
    base = JsonSnapshotLoader(SAMPLE_FILE).load()[0]
    snap_h2 = base.model_copy(update={"timestep": "2026-07-15T13:00:00+01:00"})

    class HorizonSpyClearing(HybridMeritOrderClearing):
        def __init__(self) -> None:
            self.horizon_calls: list[int] = []

        def clear_horizon(
            self,
            snapshots: list[MarketSnapshot],
            bids_by_step: list[list[MarketBid] | None] | None = None,
        ) -> list[ClearingResult]:
            self.horizon_calls.append(len(snapshots))
            return super().clear_horizon(snapshots, bids_by_step=bids_by_step)

    spy = HorizonSpyClearing()
    results = NassemEngine(clearing_engine=spy).run([base, snap_h2])

    assert len(results) == 2
    assert spy.horizon_calls == [2]
