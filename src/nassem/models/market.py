"""Core NESI commercial and physical market schemas (shared by Track A & Track B)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class FuelType(StrEnum):
    GAS = "gas"
    HYDRO = "hydro"
    SOLAR = "solar"
    BESS = "bess"
    DIESEL = "diesel"


class TariffBand(StrEnum):
    """NERC Service-Based Tariff bands (Band A = 20+ hrs/day down to Band E)."""

    A = "A"
    B = "B"
    C = "C"
    D = "D"
    E = "E"


class PricingRegime(StrEnum):
    UNIFORM = "uniform"
    ZONAL = "zonal"
    LMP = "lmp"


class ContractTier(StrEnum):
    """Statutory NESI clearing and settlement hierarchy."""

    EXPORT_PRIORITY = "export_priority"
    BILATERAL_FIRM = "bilateral_firm"
    NBET_VESTING = "nbet_vesting"
    SPOT_POOL = "spot_pool"


class GenCoUnit(BaseModel):
    """A generating plant or aggregated unit mapped to an ML4PS grid bus."""

    unit_id: str
    name: str
    fuel_type: FuelType
    bus_id: str = Field(description="Bus identifier in the ML4PS grid topology.")
    zone: str = "NATIONAL"
    available_mw: float = Field(ge=0.0)
    min_stable_mw: float = Field(default=0.0, ge=0.0)
    srmc_ngn_per_mwh: float = Field(ge=0.0, description="Short-run marginal cost (NGN/MWh).")
    ramp_rate_mw_per_hr: float | None = Field(default=None, ge=0.0)
    gsa_take_or_pay_ngn_per_mwh: float | None = Field(
        default=None,
        ge=0.0,
        description="Gas supply threshold used by the gas-liquidity feedback loop.",
    )


class StorageUnit(BaseModel):
    """Utility-scale or embedded Battery Energy Storage System (BESS) asset."""

    storage_id: str
    name: str
    bus_id: str = Field(description="Bus identifier in the ML4PS grid topology.")
    zone: str = "NATIONAL"
    power_mw: float = Field(ge=0.0, description="Max charge/discharge active power rating (MW).")
    energy_mwh: float = Field(ge=0.0, description="Usable energy storage capacity (MWh).")
    charge_efficiency: float = Field(default=0.92, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.92, gt=0.0, le=1.0)
    initial_soc_mwh: float = Field(default=0.0, ge=0.0)
    min_soc_mwh: float = Field(default=0.0, ge=0.0)


class FeederBandProfile(BaseModel):
    """Share of a DisCo's load, MYTO/SERC tariff, and ATC&C loss rate for one tariff band."""

    band: TariffBand
    demand_share: float = Field(ge=0.0, le=1.0)
    tariff_ngn_per_mwh: float = Field(ge=0.0, description="Allowed end-user tariff (NGN/MWh).")
    atcc_loss_rate: float = Field(
        ge=0.0,
        le=1.0,
        description="Combined Aggregate Technical, Commercial & Collection loss fraction.",
    )
    cost_reflective_tariff_ngn_per_mwh: float | None = Field(
        default=None,
        ge=0.0,
        description="Optional MYTO/SERC cost-reflective benchmark for PCAF subsidy calculation.",
    )


class DisCo(BaseModel):
    """A Nigerian Distribution Company franchise."""

    disco_id: str
    name: str
    bus_id: str = Field(description="Fallback primary withdrawal bus ID in the ML4PS grid model.")
    bus_load_shares: dict[str, float] = Field(
        default_factory=dict,
        description=(
            "Optional multi-node withdrawal shares across 330/132 kV trading points "
            "(ML4PS bus_id -> share). Falls back to 100% on `bus_id` when empty."
        ),
    )
    zone: str = "NATIONAL"
    nomination_mw: float = Field(ge=0.0, description="Hourly load nomination (MW).")
    feeder_bands: list[FeederBandProfile] = Field(default_factory=list)
    serc_jurisdiction: str | None = Field(
        default=None,
        description="Optional State Electricity Regulatory Commission (SERC) code.",
    )


class BilateralContract(BaseModel):
    """Bilateral PPA or NBET vesting contract between a GenCo unit and a buyer."""

    contract_id: str
    genco_unit_id: str
    buyer_id: str = Field(description="DisCo ID, Eligible Customer ID, or 'NBET_POOL'.")
    contracted_mw: float = Field(ge=0.0)
    price_ngn_per_mwh: float = Field(ge=0.0)
    tier: ContractTier = ContractTier.BILATERAL_FIRM
    take_or_pay: bool = True


class ExportObligation(BaseModel):
    """Cross-border bilateral export (e.g., Ikeja West-Sakete 330 kV to CEB)."""

    export_id: str
    counterparty: str
    intertie_bus_id: str
    genco_unit_id: str | None = Field(
        default=None,
        description="Dedicated GenCo unit backing the export; if None, served from pool priority.",
    )
    scheduled_mw: float = Field(ge=0.0)
    price_ngn_per_mwh: float = Field(ge=0.0)


class MarketBid(BaseModel):
    """Price-quantity offer submitted by a participant agent for spot clearing."""

    unit_id: str
    quantity_mw: float = Field(ge=0.0)
    bid_price_ngn_per_mwh: float = Field(ge=0.0)
    tier: ContractTier = ContractTier.SPOT_POOL


class MarketSnapshot(BaseModel):
    """Complete input state for a single market clearing interval."""

    timestep: str = Field(
        description="ISO-8601 timestamp or period label (e.g. '2026-07-15T12:00')."
    )
    duration_hours: float = Field(default=1.0, gt=0.0)
    pricing_regime: PricingRegime = PricingRegime.UNIFORM
    gencos: list[GenCoUnit]
    discos: list[DisCo]
    bilateral_contracts: list[BilateralContract] = Field(default_factory=list)
    exports: list[ExportObligation] = Field(default_factory=list)
    storage_units: list[StorageUnit] = Field(default_factory=list)

    def residual_capacity_by_unit(self) -> dict[str, float]:
        """Return each GenCo unit's uncontracted capacity (MW) available for spot bidding."""
        remaining = {u.unit_id: u.available_mw for u in self.gencos}
        for exp in self.exports:
            if exp.genco_unit_id and exp.genco_unit_id in remaining:
                remaining[exp.genco_unit_id] = max(
                    0.0, remaining[exp.genco_unit_id] - exp.scheduled_mw
                )
        for contract in self.bilateral_contracts:
            if contract.genco_unit_id in remaining and contract.tier in (
                ContractTier.BILATERAL_FIRM,
                ContractTier.NBET_VESTING,
            ):
                remaining[contract.genco_unit_id] = max(
                    0.0, remaining[contract.genco_unit_id] - contract.contracted_mw
                )
        return remaining


class UnitDispatch(BaseModel):
    """Cleared generation slice for a single GenCo unit under a specific contract tier."""

    unit_id: str
    dispatched_mw: float = Field(ge=0.0)
    tier: ContractTier
    price_ngn_per_mwh: float = Field(ge=0.0)
    buyer_id: str | None = None


class ClearingResult(BaseModel):
    """Output of the hybrid NESI market clearing engine for one interval."""

    timestep: str
    duration_hours: float = 1.0
    clearing_price_ngn_per_mwh: float = Field(ge=0.0)
    total_demand_mw: float = Field(ge=0.0)
    total_dispatched_mw: float = Field(ge=0.0)
    unserved_energy_mw: float = Field(default=0.0, ge=0.0)
    dispatches: list[UnitDispatch] = Field(default_factory=list)
    disco_allocations_mw: dict[str, float] = Field(default_factory=dict)
