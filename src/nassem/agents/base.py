"""Standardized observe() -> bid() -> settle() agent interface (Track A).

TODO(Track A):
  - Implement AdaptiveMarkupGenCoAgent (scarcity bidding strategy over residual capacity).
  - Implement DisCoFeederAllocationAgent (Band A 20-hr compliance vs. revenue trade-off).
  - Implement BESSArbitrageAgent and AARConsumerAgent (captive solar/diesel defection).
  - Expose a Gymnasium-compatible multi-agent RL environment wrapper (`gym_env.py`).
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from nassem.models.market import ContractTier, GenCoUnit, MarketBid, MarketSnapshot
from nassem.models.settlement import SettlementResult


class MarketAgent(ABC):
    """Base lifecycle contract for GenCo, DisCo, BESS, and Consumer agents."""

    agent_id: str

    @abstractmethod
    def observe(self, snapshot: MarketSnapshot) -> None:
        """Receive the latest market state before submitting bids."""

    @abstractmethod
    def bid(
        self,
        snapshot: MarketSnapshot,
        residual_capacity_mw: float | None = None,
    ) -> list[MarketBid]:
        """Return zero or more spot-market bids over uncontracted residual capacity."""

    @abstractmethod
    def settle(self, settlement: SettlementResult) -> None:
        """Update internal state (e.g., cash balance, fuel budget) after settlement."""


class SRMCGenCoAgent(MarketAgent):
    """Truthful GenCo agent bidding residual uncontracted capacity at SRMC."""

    def __init__(self, unit: GenCoUnit) -> None:
        self.agent_id = unit.unit_id
        self.unit = unit
        self.last_remittance_ratio: float = 1.0

    def observe(self, snapshot: MarketSnapshot) -> None:
        for u in snapshot.gencos:
            if u.unit_id == self.unit.unit_id:
                self.unit = u
                break

    def bid(
        self,
        snapshot: MarketSnapshot,
        residual_capacity_mw: float | None = None,
    ) -> list[MarketBid]:
        if residual_capacity_mw is None:
            residual_capacity_mw = snapshot.residual_capacity_by_unit().get(
                self.unit.unit_id, self.unit.available_mw
            )
        if residual_capacity_mw <= 0:
            return []
        return [
            MarketBid(
                unit_id=self.unit.unit_id,
                quantity_mw=residual_capacity_mw,
                bid_price_ngn_per_mwh=self.unit.srmc_ngn_per_mwh,
                tier=ContractTier.SPOT_POOL,
            )
        ]

    def settle(self, settlement: SettlementResult) -> None:
        for gs in settlement.genco_settlements:
            if gs.unit_id == self.unit.unit_id:
                self.last_remittance_ratio = gs.remittance_ratio
                break
