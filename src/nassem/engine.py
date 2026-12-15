"""Lightweight orchestrator connecting NASSEM Track A and Track B modules."""

from __future__ import annotations

from pydantic import BaseModel

from nassem.agents.base import MarketAgent
from nassem.clearing.base import MarketClearingEngine
from nassem.clearing.merit_order import HybridMeritOrderClearing
from nassem.grid_bridge.bridge import (
    GridPhysicsBridge,
    PassthroughGridBridge,
    build_grid_payload,
)
from nassem.models.grid import GridAuditResult
from nassem.models.market import ClearingResult, MarketBid, MarketSnapshot
from nassem.models.settlement import SettlementResult
from nassem.settlement.base import SettlementEngine
from nassem.settlement.waterfall import EscrowWaterfallSettlement


class StepResult(BaseModel):
    """Combined commercial, grid-audit, and Naira settlement outputs for one interval."""

    clearing: ClearingResult
    grid_audit: GridAuditResult
    settlement: SettlementResult


class NassemEngine:
    """Runs the closed-loop NESI workflow: Agents -> Clearing -> Grid Audit -> Settlement.

    Supports both:
      - Coupled multi-period horizons via `clearing_engine.clear_horizon()` (ideal for
        Track A's Phase 1 HiGHS LP/MILP solver with ramp/hydro/BESS coupling), and
      - Sequential step-by-step agent execution where agents update after each settlement.
    """

    def __init__(
        self,
        clearing_engine: MarketClearingEngine | None = None,
        grid_bridge: GridPhysicsBridge | None = None,
        settlement_engine: SettlementEngine | None = None,
        agents: list[MarketAgent] | None = None,
    ) -> None:
        self.clearing_engine = clearing_engine or HybridMeritOrderClearing()
        self.grid_bridge = grid_bridge or PassthroughGridBridge()
        self.settlement_engine = settlement_engine or EscrowWaterfallSettlement()
        self.agents = agents or []

    def _collect_bids(self, snapshot: MarketSnapshot) -> list[MarketBid] | None:
        if not self.agents:
            return None
        residual_by_unit = snapshot.residual_capacity_by_unit()
        bids: list[MarketBid] = []
        for agent in self.agents:
            agent.observe(snapshot)
            bids.extend(
                agent.bid(snapshot, residual_capacity_mw=residual_by_unit.get(agent.agent_id))
            )
        return bids

    def _audit_and_settle(
        self, snapshot: MarketSnapshot, clearing: ClearingResult
    ) -> StepResult:
        # Physical verification via ML4PS grid bridge (Track A)
        grid_payload = build_grid_payload(snapshot, clearing)
        grid_audit = self.grid_bridge.verify_dispatch(grid_payload)

        # TODO(Track A - Phase 3): If `not grid_audit.grid_code_compliant`, trigger
        # congestion redispatch before final Naira settlement.

        # Naira cash-flow & NERC escrow waterfall settlement (Track B)
        settlement = self.settlement_engine.settle(snapshot, clearing)

        # Feed realized cash back to agents (enables RL and gas-liquidity feedback)
        for agent in self.agents:
            agent.settle(settlement)

        return StepResult(clearing=clearing, grid_audit=grid_audit, settlement=settlement)

    def run_step(self, snapshot: MarketSnapshot) -> StepResult:
        """Execute a single market interval end-to-end."""
        bids = self._collect_bids(snapshot)
        clearing = self.clearing_engine.clear(snapshot, bids=bids)
        return self._audit_and_settle(snapshot, clearing)

    def run(
        self,
        snapshots: list[MarketSnapshot],
        couple_horizon: bool | None = None,
    ) -> list[StepResult]:
        """Execute a multi-period simulation.

        Args:
            snapshots: Ordered market snapshots across the simulation horizon.
            couple_horizon: When True (or None with no stateful agents), delegates
                clearing to `clearing_engine.clear_horizon()` so multi-period LP/MILP
                solvers can enforce inter-temporal constraints across all timesteps.
                When False (or None with agents attached), runs sequentially so agents
                receive settlement feedback between intervals.
        """
        use_horizon = couple_horizon if couple_horizon is not None else (not self.agents)
        if use_horizon:
            bids_by_step = (
                [self._collect_bids(snap) for snap in snapshots] if self.agents else None
            )
            clearings = self.clearing_engine.clear_horizon(snapshots, bids_by_step=bids_by_step)
            return [
                self._audit_and_settle(snap, clearing)
                for snap, clearing in zip(snapshots, clearings, strict=True)
            ]
        return [self.run_step(snapshot) for snapshot in snapshots]
