"""Naira cash-flow, ATC&C accounting, PCAF subsidy, and escrow waterfall schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field


class DisCoSettlement(BaseModel):
    """Financial statement for one DisCo in a settlement interval."""

    disco_id: str
    energy_delivered_mwh: float = Field(ge=0.0)
    billed_revenue_ngn: float = Field(ge=0.0)
    collected_revenue_ngn: float = Field(ge=0.0)
    effective_atcc_loss_rate: float = Field(ge=0.0, le=1.0)
    paid_bilateral_ngn: float = Field(default=0.0, ge=0.0)
    paid_nbet_ngn: float = Field(default=0.0, ge=0.0)
    paid_market_fees_ngn: float = Field(default=0.0, ge=0.0)
    paid_spot_pool_ngn: float = Field(default=0.0, ge=0.0)
    disco_retained_margin_ngn: float = Field(
        default=0.0,
        ge=0.0,
        description="Retail cash retained by the DisCo after settling wholesale/MO obligations.",
    )
    market_shortfall_ngn: float = Field(default=0.0, ge=0.0)
    tariff_subsidy_ngn: float = Field(
        default=0.0,
        ge=0.0,
        description="Federal/state tariff shortfall (PCAF) when allowed tariff < cost-reflective.",
    )


class GenCoSettlement(BaseModel):
    """Invoiced vs. realized Naira cash flow for one GenCo unit."""

    unit_id: str
    energy_sold_mwh: float = Field(ge=0.0)
    invoiced_ngn: float = Field(ge=0.0)
    realized_cash_ngn: float = Field(ge=0.0)
    remittance_ratio: float = Field(ge=0.0, le=1.0)


class SettlementResult(BaseModel):
    """System-wide Naira settlement and liquidity summary for one interval.

    Accounting identities enforced by `EscrowWaterfallSettlement`:
      - `total_invoiced_ngn == total_remitted_ngn + total_shortfall_ngn`
      - `total_remitted_ngn == sum(genco.realized_cash_ngn) + market_operator_fees_ngn`
      - `total_collected_ngn == total_remitted_ngn + sum(disco.disco_retained_margin_ngn)`
    """

    timestep: str
    disco_settlements: list[DisCoSettlement] = Field(default_factory=list)
    genco_settlements: list[GenCoSettlement] = Field(default_factory=list)
    total_invoiced_ngn: float = Field(ge=0.0)
    total_collected_ngn: float = Field(
        ge=0.0,
        description="Total retail DisCo cash collected plus direct export/Eligible Customer cash.",
    )
    total_remitted_ngn: float = Field(
        ge=0.0,
        description="Total cash actually remitted to wholesale GenCos and Market Operator/TSP.",
    )
    total_shortfall_ngn: float = Field(ge=0.0)
    market_operator_fees_ngn: float = Field(default=0.0, ge=0.0)
    total_tariff_subsidy_ngn: float = Field(default=0.0, ge=0.0)
