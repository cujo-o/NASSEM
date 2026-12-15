"""Grid physics bridge connecting NASSEM to ML4PS FastAPI + Pandapower (Track A).

In standalone mode, `PassthroughGridBridge` allows rapid commercial/policy studies
without an active network solver. In integrated mode, `ML4PSGridClient` will forward
the cleared dispatch schedule to the ML4PS AC power-flow, N-1 contingency, RoCoF,
and Grid Code audit endpoints.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from nassem.models.grid import GridAuditResult, GridDispatchPayload
from nassem.models.market import ClearingResult, ContractTier, MarketSnapshot


def build_grid_payload(snapshot: MarketSnapshot, clearing: ClearingResult) -> GridDispatchPayload:
    """Build per-unit injections and multi-bus DisCo loads for the ML4PS grid engine."""
    unit_bus = {u.unit_id: u.bus_id for u in snapshot.gencos}
    disco_by_id = {d.disco_id: d for d in snapshot.discos}

    # Preserve per-unit identity (multiple GenCos may share one 330 kV bus)
    injections: dict[str, float] = {}
    unit_bus_map: dict[str, str] = {}
    for disp in clearing.dispatches:
        injections[disp.unit_id] = injections.get(disp.unit_id, 0.0) + disp.dispatched_mw
        if disp.unit_id in unit_bus:
            unit_bus_map[disp.unit_id] = unit_bus[disp.unit_id]

    # Distribute each DisCo's load across its multi-bus trading points (or fallback bus_id)
    loads: dict[str, float] = {}
    for disco_id, mw in clearing.disco_allocations_mw.items():
        disco = disco_by_id.get(disco_id)
        if disco is None:
            loads[disco_id] = loads.get(disco_id, 0.0) + mw
            continue
        if disco.bus_load_shares:
            total_share = sum(disco.bus_load_shares.values())
            if total_share > 0:
                for bus_id, share in disco.bus_load_shares.items():
                    loads[bus_id] = loads.get(bus_id, 0.0) + mw * (share / total_share)
                continue
        loads[disco.bus_id] = loads.get(disco.bus_id, 0.0) + mw

    exports: dict[str, float] = {}
    export_bus = {e.counterparty: e.intertie_bus_id for e in snapshot.exports}
    for disp in clearing.dispatches:
        if disp.tier == ContractTier.EXPORT_PRIORITY and disp.buyer_id:
            bus_id = export_bus.get(disp.buyer_id, disp.buyer_id)
            exports[bus_id] = exports.get(bus_id, 0.0) + disp.dispatched_mw

    return GridDispatchPayload(
        timestep=clearing.timestep,
        unit_injections_mw=injections,
        unit_bus_map=unit_bus_map,
        disco_loads_mw=loads,
        export_flows_mw=exports,
    )


class GridPhysicsBridge(ABC):
    """Interface for physical verification of commercial market schedules."""

    @abstractmethod
    def verify_dispatch(self, payload: GridDispatchPayload) -> GridAuditResult:
        """Run AC power-flow / security checks and return violations and losses."""


class PassthroughGridBridge(GridPhysicsBridge):
    """Standalone no-op bridge for offline commercial-only market runs."""

    def verify_dispatch(self, payload: GridDispatchPayload) -> GridAuditResult:
        return GridAuditResult(
            timestep=payload.timestep,
            converged=True,
            ac_losses_mw=0.0,
            grid_code_compliant=True,
            violations=[],
            source="passthrough",
        )


class ML4PSGridClient(GridPhysicsBridge):
    """HTTP client targeting the existing ML4PS FastAPI + Pandapower service.

    TODO(Track A - Phase 3):
      - POST `payload.model_dump()` to `{base_url}/api/v1/grid/audit` using httpx.
      - Handle AC Newton-Raphson results, N-1 flags, RoCoF limits, and Grid Code violations.
    """

    def __init__(self, base_url: str, workspace_id: str, api_token: str | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.workspace_id = workspace_id
        self.api_token = api_token

    def verify_dispatch(self, payload: GridDispatchPayload) -> GridAuditResult:
        raise NotImplementedError(
            "ML4PSGridClient is a Phase 3 stub (Track A). "
            "Use PassthroughGridBridge for standalone runs."
        )
