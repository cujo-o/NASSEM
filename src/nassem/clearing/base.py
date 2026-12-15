"""Abstract interface for NESI market clearing engines (Track A)."""

from __future__ import annotations

from abc import ABC, abstractmethod

from nassem.models.market import ClearingResult, MarketBid, MarketSnapshot


class MarketClearingEngine(ABC):
    """Contract implemented by all NASSEM market clearing solvers."""

    @abstractmethod
    def clear(
        self,
        snapshot: MarketSnapshot,
        bids: list[MarketBid] | None = None,
    ) -> ClearingResult:
        """Clear a single market interval and return unit dispatches and prices."""

    def clear_horizon(
        self,
        snapshots: list[MarketSnapshot],
        bids_by_step: list[list[MarketBid] | None] | None = None,
    ) -> list[ClearingResult]:
        """Clear a multi-period horizon (e.g., 24h-8760h).

        Multi-period solvers (such as Track A's HiGHS LP/MILP engine) override this
        method to enforce inter-temporal ramp rates, unit commitment, hydro reservoir
        water values, and BESS state-of-charge coupling across the full horizon.
        """
        if bids_by_step is None:
            bids_by_step = [None] * len(snapshots)
        return [
            self.clear(snapshot, bids=step_bids)
            for snapshot, step_bids in zip(snapshots, bids_by_step, strict=True)
        ]
