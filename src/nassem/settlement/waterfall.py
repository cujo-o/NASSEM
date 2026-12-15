"""Baseline Band A-E ATC&C accounting and NERC escrow payment waterfall (Track B).

Models Nigeria's wholesale settlement ledger with:
  - Volumetric MYTO MO/NISO/TSP transmission & administrative charges (`mo_tsp_fee_ngn_per_mwh`)
  - Configurable escrow payment waterfall order (defaults to MO/TSP payment discipline first,
    then firm bilateral PPAs, NBET vesting, and residual spot pool)
  - Separate tracking of DisCo retained distribution margin vs. wholesale cash remitted
  - Direct settlement accounting for cross-border exports and Eligible Customer bilaterals
  - Optional PCAF tariff subsidy calculation when `cost_reflective_tariff_ngn_per_mwh` is set

TODO(Track B - Phase 2):
  - Add multi-period gas-liquidity feedback loop (derate thermal GenCo capacity when realized
    Naira remittance stays below `gsa_take_or_pay_ngn_per_mwh`).
  - Export monthly DisCo/GenCo P&L summaries and counterparty credit comparison tables.
"""

from __future__ import annotations

from collections import defaultdict

from nassem.models.market import ClearingResult, ContractTier, DisCo, MarketSnapshot
from nassem.models.settlement import DisCoSettlement, GenCoSettlement, SettlementResult
from nassem.settlement.base import SettlementEngine

WATERFALL_BUCKETS = frozenset({"market_fees", "bilateral", "nbet", "spot"})
DEFAULT_WATERFALL_ORDER: tuple[str, ...] = ("market_fees", "bilateral", "nbet", "spot")


class EscrowWaterfallSettlement(SettlementEngine):
    """Starter Naira settlement waterfall translating MWh into balanced cash ledgers."""

    def __init__(
        self,
        mo_tsp_fee_ngn_per_mwh: float = 4500.0,
        waterfall_order: tuple[str, ...] = DEFAULT_WATERFALL_ORDER,
    ) -> None:
        if mo_tsp_fee_ngn_per_mwh < 0:
            raise ValueError("mo_tsp_fee_ngn_per_mwh must be non-negative.")
        if set(waterfall_order) != WATERFALL_BUCKETS or len(waterfall_order) != 4:
            raise ValueError(
                f"waterfall_order must be a permutation of {sorted(WATERFALL_BUCKETS)}, "
                f"got {waterfall_order!r}."
            )
        self.mo_tsp_fee_ngn_per_mwh = mo_tsp_fee_ngn_per_mwh
        self.waterfall_order = waterfall_order

    def _compute_disco_revenue(
        self, disco: DisCo, delivered_mwh: float
    ) -> tuple[float, float, float]:
        """Return (billed_revenue_ngn, collected_revenue_ngn, tariff_subsidy_ngn)."""
        if delivered_mwh <= 0 or not disco.feeder_bands:
            return 0.0, 0.0, 0.0

        total_share = sum(b.demand_share for b in disco.feeder_bands)
        if total_share <= 0:
            return 0.0, 0.0, 0.0

        billed = 0.0
        collected = 0.0
        subsidy = 0.0
        for band in disco.feeder_bands:
            band_mwh = delivered_mwh * (band.demand_share / total_share)
            band_billed = band_mwh * band.tariff_ngn_per_mwh
            billed += band_billed
            collected += band_billed * (1.0 - band.atcc_loss_rate)
            if band.cost_reflective_tariff_ngn_per_mwh is not None:
                gap = max(0.0, band.cost_reflective_tariff_ngn_per_mwh - band.tariff_ngn_per_mwh)
                subsidy += band_mwh * gap
        return billed, collected, subsidy

    def settle(
        self,
        snapshot: MarketSnapshot,
        clearing: ClearingResult,
    ) -> SettlementResult:
        duration = clearing.duration_hours
        disco_ids = {d.disco_id for d in snapshot.discos}

        # Separate wholesale invoices by statutory tier
        bilateral_by_buyer: dict[str, float] = defaultdict(float)
        bilateral_by_buyer_unit: dict[tuple[str, str], float] = defaultdict(float)
        nbet_total_inv = 0.0
        spot_total_inv = 0.0

        genco_energy: dict[str, float] = defaultdict(float)
        genco_export_inv: dict[str, float] = defaultdict(float)
        genco_nbet_inv: dict[str, float] = defaultdict(float)
        genco_spot_inv: dict[str, float] = defaultdict(float)

        for disp in clearing.dispatches:
            mwh = disp.dispatched_mw * duration
            inv = mwh * disp.price_ngn_per_mwh
            genco_energy[disp.unit_id] += mwh

            if disp.tier == ContractTier.EXPORT_PRIORITY:
                genco_export_inv[disp.unit_id] += inv
            elif disp.tier == ContractTier.BILATERAL_FIRM and disp.buyer_id:
                bilateral_by_buyer[disp.buyer_id] += inv
                bilateral_by_buyer_unit[(disp.buyer_id, disp.unit_id)] += inv
            elif disp.tier == ContractTier.NBET_VESTING:
                nbet_total_inv += inv
                genco_nbet_inv[disp.unit_id] += inv
            elif disp.tier == ContractTier.SPOT_POOL:
                spot_total_inv += inv
                genco_spot_inv[disp.unit_id] += inv

        # Pool MWh received by each DisCo (delivered energy minus bilateral MWh)
        bilateral_mwh_by_buyer: dict[str, float] = defaultdict(float)
        for disp in clearing.dispatches:
            if disp.tier == ContractTier.BILATERAL_FIRM and disp.buyer_id:
                bilateral_mwh_by_buyer[disp.buyer_id] += disp.dispatched_mw * duration

        disco_pool_mwh: dict[str, float] = {}
        for disco in snapshot.discos:
            delivered_mwh = clearing.disco_allocations_mw.get(disco.disco_id, 0.0) * duration
            disco_pool_mwh[disco.disco_id] = max(
                0.0, delivered_mwh - bilateral_mwh_by_buyer[disco.disco_id]
            )
        total_pool_mwh = sum(disco_pool_mwh.values())

        # Execute DisCo retail collection & configurable NERC escrow waterfall
        disco_settlements: list[DisCoSettlement] = []
        paid_bilateral_by_buyer: dict[str, float] = {}
        total_nbet_paid = 0.0
        total_spot_paid = 0.0
        total_fees_paid = 0.0
        total_disco_invoiced = 0.0
        total_disco_collected = 0.0
        total_disco_remitted = 0.0
        total_shortfall = 0.0
        total_subsidy = 0.0

        for disco in snapshot.discos:
            delivered_mwh = clearing.disco_allocations_mw.get(disco.disco_id, 0.0) * duration
            billed, collected, subsidy = self._compute_disco_revenue(disco, delivered_mwh)
            eff_atcc = (1.0 - collected / billed) if billed > 0 else 0.0

            pool_share = (
                disco_pool_mwh[disco.disco_id] / total_pool_mwh if total_pool_mwh > 0 else 0.0
            )
            dues = {
                "market_fees": delivered_mwh * self.mo_tsp_fee_ngn_per_mwh,
                "bilateral": bilateral_by_buyer[disco.disco_id],
                "nbet": nbet_total_inv * pool_share,
                "spot": spot_total_inv * pool_share,
            }
            total_due = sum(dues.values())

            cash = collected
            paid: dict[str, float] = {}
            for bucket in self.waterfall_order:
                payment = min(cash, dues[bucket])
                paid[bucket] = payment
                cash -= payment

            remitted = sum(paid.values())
            retained_margin = cash
            shortfall = max(0.0, total_due - remitted)

            paid_bilateral_by_buyer[disco.disco_id] = paid["bilateral"]
            total_nbet_paid += paid["nbet"]
            total_spot_paid += paid["spot"]
            total_fees_paid += paid["market_fees"]
            total_disco_invoiced += total_due
            total_disco_collected += collected
            total_disco_remitted += remitted
            total_shortfall += shortfall
            total_subsidy += subsidy

            disco_settlements.append(
                DisCoSettlement(
                    disco_id=disco.disco_id,
                    energy_delivered_mwh=delivered_mwh,
                    billed_revenue_ngn=billed,
                    collected_revenue_ngn=collected,
                    effective_atcc_loss_rate=eff_atcc,
                    paid_bilateral_ngn=paid["bilateral"],
                    paid_nbet_ngn=paid["nbet"],
                    paid_market_fees_ngn=paid["market_fees"],
                    paid_spot_pool_ngn=paid["spot"],
                    disco_retained_margin_ngn=retained_margin,
                    market_shortfall_ngn=shortfall,
                    tariff_subsidy_ngn=subsidy,
                )
            )

        # Direct non-DisCo bilateral (Eligible Customers) and cross-border export receipts
        ec_bilat_inv = sum(
            inv for buyer_id, inv in bilateral_by_buyer.items() if buyer_id not in disco_ids
        )
        export_inv_total = sum(genco_export_inv.values())
        direct_wholesale_receipts = export_inv_total + ec_bilat_inv

        # Allocate realized cash back to each GenCo unit
        nbet_remit_rate = (total_nbet_paid / nbet_total_inv) if nbet_total_inv > 0 else 1.0
        spot_remit_rate = (total_spot_paid / spot_total_inv) if spot_total_inv > 0 else 1.0

        genco_settlements: list[GenCoSettlement] = []
        for unit in snapshot.gencos:
            uid = unit.unit_id
            export_inv = genco_export_inv[uid]
            export_cash = export_inv

            bilat_inv = 0.0
            bilat_cash = 0.0
            for (buyer_id, unit_id), inv in bilateral_by_buyer_unit.items():
                if unit_id != uid:
                    continue
                bilat_inv += inv
                buyer_total_bilat = bilateral_by_buyer[buyer_id]
                buyer_rate = (
                    paid_bilateral_by_buyer.get(buyer_id, buyer_total_bilat) / buyer_total_bilat
                    if buyer_total_bilat > 0
                    else 1.0
                )
                bilat_cash += inv * buyer_rate

            nbet_inv = genco_nbet_inv[uid]
            nbet_cash = nbet_inv * nbet_remit_rate

            spot_inv = genco_spot_inv[uid]
            spot_cash = spot_inv * spot_remit_rate

            total_inv = export_inv + bilat_inv + nbet_inv + spot_inv
            total_cash = export_cash + bilat_cash + nbet_cash + spot_cash
            remit_ratio = min(1.0, total_cash / total_inv) if total_inv > 0 else 1.0

            genco_settlements.append(
                GenCoSettlement(
                    unit_id=uid,
                    energy_sold_mwh=genco_energy[uid],
                    invoiced_ngn=total_inv,
                    realized_cash_ngn=total_cash,
                    remittance_ratio=remit_ratio,
                )
            )

        return SettlementResult(
            timestep=clearing.timestep,
            disco_settlements=disco_settlements,
            genco_settlements=genco_settlements,
            total_invoiced_ngn=total_disco_invoiced + direct_wholesale_receipts,
            total_collected_ngn=total_disco_collected + direct_wholesale_receipts,
            total_remitted_ngn=total_disco_remitted + direct_wholesale_receipts,
            total_shortfall_ngn=total_shortfall,
            market_operator_fees_ngn=total_fees_paid,
            total_tariff_subsidy_ngn=total_subsidy,
        )
