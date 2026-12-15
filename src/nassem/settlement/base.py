"""Abstract interface for NESI financial settlement engines (Track B)."""

from __future__ import annotations

from abc import ABC, abstractmethod

from nassem.models.market import ClearingResult, MarketSnapshot
from nassem.models.settlement import SettlementResult


class SettlementEngine(ABC):
    """Contract implemented by NASSEM Naira settlement & liquidity models."""

    @abstractmethod
    def settle(
        self,
        snapshot: MarketSnapshot,
        clearing: ClearingResult,
    ) -> SettlementResult:
        """Translate cleared MWh into DisCo collections, escrow flows, and GenCo cash."""