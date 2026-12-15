"""Shared API contract between NASSEM and the ML4PS Grid Modelling Platform."""

from __future__ import annotations

from pydantic import BaseModel, Field


class GridDispatchPayload(BaseModel):
    """Market dispatch schedule sent from NASSEM to the ML4PS Pandapower engine."""

    timestep: str
    unit_injections_mw: dict[str, float] = Field(
        default_factory=dict,
        description="Mapping of GenCo `unit_id` -> active power injection (MW).",
    )
    unit_bus_map: dict[str, str] = Field(
        default_factory=dict,
        description="Mapping of GenCo `unit_id` -> ML4PS `bus_id` (preserves per-unit identity).",
    )
    disco_loads_mw: dict[str, float] = Field(
        default_factory=dict,
        description="Mapping of ML4PS trading `bus_id` -> active power withdrawal (MW).",
    )
    export_flows_mw: dict[str, float] = Field(
        default_factory=dict,
        description="Mapping of intertie `bus_id` -> cross-border export flow (MW).",
    )


class GridViolation(BaseModel):
    """A Nigerian Grid Code voltage, thermal, N-1, or RoCoF violation flagged by ML4PS."""

    element_type: str = Field(description="e.g., 'bus', 'line', 'transformer', 'frequency'.")
    element_id: str
    metric: str = Field(description="e.g., 'vm_pu', 'loading_percent', 'rocof_hz_s'.")
    value: float
    limit: float
    severity: str = "warning"


class GridAuditResult(BaseModel):
    """Physical verification response returned by the ML4PS Grid Engine."""

    timestep: str
    converged: bool = True
    ac_losses_mw: float = Field(default=0.0, ge=0.0)
    grid_code_compliant: bool = True
    violations: list[GridViolation] = Field(default_factory=list)
    source: str = Field(default="passthrough", description="'passthrough' or 'ml4ps_api'.")
