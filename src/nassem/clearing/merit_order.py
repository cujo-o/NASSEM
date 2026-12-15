"""Baseline single-period hybrid NESI merit-order clearing engine (Track A).

Enforces Nigeria's statutory commercial dispatch hierarchy:
  1. Dedicated international bilateral exports & firm bilateral take-or-pay PPAs,
     followed by pool-backed priority international exports
  2. NBET vesting contract allocations
  3. Competitive residual spot auction (uniform pay-as-clear)

TODO(Track A):
  - Add a HiGHS LP/MILP solver (`highs_clearing.py`) overriding `clear_horizon()` for
    coupled multi-period (24h-8760h) dispatch.
  - Enforce thermal minimum stable generation, ramp rates, hydro water values, and BESS SOC.
  - Support Zonal and Locational Marginal Pricing (LMP) regimes plus congestion redispatch.
"""

from __future__ import annotations

from nassem.clearing.base import MarketClearingEngine
from nassem.models.market import (
    ClearingResult,
    ContractTier,
    MarketBid,
    MarketSnapshot,
    UnitDispatch,
)


class HybridMeritOrderClearing(MarketClearingEngine):
    """Lightweight starter clearing engine with zero external solver dependencies."""

    def clear(
        self,
        snapshot: MarketSnapshot,
        bids: list[MarketBid] | None = None,
    ) -> ClearingResult:
        remaining_cap = {u.unit_id: u.available_mw for u in snapshot.gencos}
        unit_by_id = {u.unit_id: u for u in snapshot.gencos}

        disco_remaining = {d.disco_id: d.nomination_mw for d in snapshot.discos}
        disco_allocated = {d.disco_id: 0.0 for d in snapshot.discos}
        dispatches: list[UnitDispatch] = []

        # Price reference for merit-order selection (respects agent bids when supplied)
        bid_price_by_unit = {u.unit_id: u.srmc_ngn_per_mwh for u in snapshot.gencos}
        if bids is not None:
            for bid in bids:
                if bid.unit_id in bid_price_by_unit:
                    bid_price_by_unit[bid.unit_id] = bid.bid_price_ngn_per_mwh

        # 1a. Dedicated cross-border exports (e.g., Ikeja West-Sakete backed by a GenCo)
        pool_backed_exports = []
        for export in snapshot.exports:
            if export.genco_unit_id and export.genco_unit_id in remaining_cap:
                mw = min(export.scheduled_mw, remaining_cap[export.genco_unit_id])
                if mw > 0:
                    remaining_cap[export.genco_unit_id] -= mw
                    dispatches.append(
                        UnitDispatch(
                            unit_id=export.genco_unit_id,
                            dispatched_mw=mw,
                            tier=ContractTier.EXPORT_PRIORITY,
                            price_ngn_per_mwh=export.price_ngn_per_mwh,
                            buyer_id=export.counterparty,
                        )
                    )
            else:
                pool_backed_exports.append(export)

        # 1b. Firm bilateral PPAs (DisCos and direct Eligible Customers)
        ec_demand_mw = 0.0
        for contract in snapshot.bilateral_contracts:
            if contract.tier != ContractTier.BILATERAL_FIRM:
                continue
            is_disco = contract.buyer_id in disco_remaining
            if not is_disco:
                ec_demand_mw += contract.contracted_mw
            avail = remaining_cap.get(contract.genco_unit_id, 0.0)
            buyer_need = disco_remaining[contract.buyer_id] if is_disco else contract.contracted_mw
            mw = min(contract.contracted_mw, avail, buyer_need)
            if mw <= 0:
                continue
            remaining_cap[contract.genco_unit_id] -= mw
            if is_disco:
                disco_remaining[contract.buyer_id] -= mw
                disco_allocated[contract.buyer_id] += mw
            dispatches.append(
                UnitDispatch(
                    unit_id=contract.genco_unit_id,
                    dispatched_mw=mw,
                    tier=ContractTier.BILATERAL_FIRM,
                    price_ngn_per_mwh=contract.price_ngn_per_mwh,
                    buyer_id=contract.buyer_id,
                )
            )

        # 1c. Pool-backed priority cross-border exports (`genco_unit_id=None`)
        # Served from cheapest remaining capacity ahead of NBET vesting and domestic spot.
        for export in pool_backed_exports:
            export_remaining = export.scheduled_mw
            for unit in sorted(snapshot.gencos, key=lambda u: bid_price_by_unit[u.unit_id]):
                if export_remaining <= 0:
                    break
                avail = remaining_cap[unit.unit_id]
                mw = min(export_remaining, avail)
                if mw <= 0:
                    continue
                remaining_cap[unit.unit_id] -= mw
                export_remaining -= mw
                dispatches.append(
                    UnitDispatch(
                        unit_id=unit.unit_id,
                        dispatched_mw=mw,
                        tier=ContractTier.EXPORT_PRIORITY,
                        price_ngn_per_mwh=export.price_ngn_per_mwh,
                        buyer_id=export.counterparty,
                    )
                )

        # 2. NBET vesting contracts serving residual domestic pool demand
        pool_demand_remaining = sum(disco_remaining.values())
        pool_dispatched_mw = 0.0

        for contract in snapshot.bilateral_contracts:
            if contract.tier != ContractTier.NBET_VESTING:
                continue
            avail = remaining_cap.get(contract.genco_unit_id, 0.0)
            mw = min(contract.contracted_mw, avail, pool_demand_remaining)
            if mw <= 0:
                continue
            remaining_cap[contract.genco_unit_id] -= mw
            pool_demand_remaining -= mw
            pool_dispatched_mw += mw
            dispatches.append(
                UnitDispatch(
                    unit_id=contract.genco_unit_id,
                    dispatched_mw=mw,
                    tier=ContractTier.NBET_VESTING,
                    price_ngn_per_mwh=contract.price_ngn_per_mwh,
                    buyer_id=contract.buyer_id,
                )
            )

        # 3. Residual competitive spot pool (merit-order pay-as-clear)
        spot_bids = (
            bids
            if bids is not None
            else [
                MarketBid(
                    unit_id=u.unit_id,
                    quantity_mw=remaining_cap[u.unit_id],
                    bid_price_ngn_per_mwh=u.srmc_ngn_per_mwh,
                    tier=ContractTier.SPOT_POOL,
                )
                for u in snapshot.gencos
                if remaining_cap[u.unit_id] > 0
            ]
        )

        spot_dispatches: list[UnitDispatch] = []
        marginal_price = 0.0

        for bid in sorted(spot_bids, key=lambda b: b.bid_price_ngn_per_mwh):
            if pool_demand_remaining <= 0:
                break
            avail = remaining_cap.get(bid.unit_id, 0.0)
            mw = min(bid.quantity_mw, avail, pool_demand_remaining)
            if mw <= 0 or bid.unit_id not in unit_by_id:
                continue
            remaining_cap[bid.unit_id] -= mw
            pool_demand_remaining -= mw
            pool_dispatched_mw += mw
            marginal_price = bid.bid_price_ngn_per_mwh
            spot_dispatches.append(
                UnitDispatch(
                    unit_id=bid.unit_id,
                    dispatched_mw=mw,
                    tier=ContractTier.SPOT_POOL,
                    price_ngn_per_mwh=bid.bid_price_ngn_per_mwh,
                    buyer_id="SPOT_POOL",
                )
            )

        # Pay-as-clear uniform spot price across all cleared spot slices
        for sd in spot_dispatches:
            sd.price_ngn_per_mwh = marginal_price
        dispatches.extend(spot_dispatches)

        # Allocate NBET + spot pool energy pro-rata to DisCos' remaining nominations
        total_disco_remaining = sum(disco_remaining.values())
        if total_disco_remaining > 0 and pool_dispatched_mw > 0:
            for disco_id, rem_mw in disco_remaining.items():
                share = rem_mw / total_disco_remaining
                disco_allocated[disco_id] += pool_dispatched_mw * share

        total_demand_mw = (
            sum(d.nomination_mw for d in snapshot.discos)
            + sum(e.scheduled_mw for e in snapshot.exports)
            + ec_demand_mw
        )
        total_dispatched_mw = sum(d.dispatched_mw for d in dispatches)
        clearing_price = (
            marginal_price
            if spot_dispatches
            else max((d.price_ngn_per_mwh for d in dispatches), default=0.0)
        )

        return ClearingResult(
            timestep=snapshot.timestep,
            duration_hours=snapshot.duration_hours,
            clearing_price_ngn_per_mwh=clearing_price,
            total_demand_mw=total_demand_mw,
            total_dispatched_mw=total_dispatched_mw,
            unserved_energy_mw=max(0.0, total_demand_mw - total_dispatched_mw),
            dispatches=dispatches,
            disco_allocations_mw=disco_allocated,
        )
