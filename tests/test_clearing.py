"""Track A starter tests: Hybrid NESI clearing, residual agent bids, and grid payloads."""

from pathlib import Path

import pytest

from nassem.agents import SRMCGenCoAgent
from nassem.clearing import HybridMeritOrderClearing
from nassem.grid_bridge.bridge import build_grid_payload
from nassem.ingestion import JsonSnapshotLoader
from nassem.models.market import ContractTier

SAMPLE_FILE = Path(__file__).resolve().parents[1] / "data" / "sample" / "mini_nesi.json"


def test_hybrid_clearing_respects_statutory_priority() -> None:
    snapshot = JsonSnapshotLoader(SAMPLE_FILE).load()[0]
    result = HybridMeritOrderClearing().clear(snapshot)

    assert result.total_demand_mw == 1250.0
    assert result.total_dispatched_mw == 1250.0
    assert result.unserved_energy_mw == 0.0

    tiers_cleared = {d.tier for d in result.dispatches}
    assert ContractTier.EXPORT_PRIORITY in tiers_cleared
    assert ContractTier.BILATERAL_FIRM in tiers_cleared
    assert ContractTier.NBET_VESTING in tiers_cleared
    assert ContractTier.SPOT_POOL in tiers_cleared

    # Marginal spot unit in mini_nesi.json is AZURA_G1 @ NGN 78,000/MWh
    assert result.clearing_price_ngn_per_mwh == 78000.0


def test_pool_backed_export_dispatches_instead_of_unserved() -> None:
    snapshot = JsonSnapshotLoader(SAMPLE_FILE).load()[0]
    snapshot.exports[0].genco_unit_id = None

    result = HybridMeritOrderClearing().clear(snapshot)

    assert result.total_demand_mw == 1250.0
    assert result.total_dispatched_mw == 1250.0
    assert result.unserved_energy_mw == 0.0

    export_dispatches = [d for d in result.dispatches if d.tier == ContractTier.EXPORT_PRIORITY]
    assert sum(d.dispatched_mw for d in export_dispatches) == pytest.approx(100.0)
    assert export_dispatches[0].unit_id == "KAINJI_H1"


def test_srmc_agent_bids_residual_capacity_only() -> None:
    snapshot = JsonSnapshotLoader(SAMPLE_FILE).load()[0]
    bids_by_unit = {}
    for unit in snapshot.gencos:
        agent = SRMCGenCoAgent(unit)
        agent.observe(snapshot)
        bids = agent.bid(snapshot)
        bids_by_unit[unit.unit_id] = sum(b.quantity_mw for b in bids)

    # Gross minus dedicated export / firm bilateral / NBET vesting
    assert bids_by_unit["KAINJI_H1"] == pytest.approx(320.0)  # 420 - 100 export
    assert bids_by_unit["SHIRORO_H1"] == pytest.approx(350.0)  # no contracts
    assert bids_by_unit["AZURA_G1"] == pytest.approx(200.0)  # 450 - 250 bilateral
    assert bids_by_unit["EGBIN_ST1"] == pytest.approx(400.0)  # 600 - 200 vesting


def test_grid_payload_preserves_unit_identity_and_splits_multibus_disco() -> None:
    snapshot = JsonSnapshotLoader(SAMPLE_FILE).load()[0]
    clearing = HybridMeritOrderClearing().clear(snapshot)
    payload = build_grid_payload(snapshot, clearing)

    # Per-unit identity preserved alongside bus mapping
    assert "KAINJI_H1" in payload.unit_injections_mw
    assert payload.unit_injections_mw["KAINJI_H1"] == pytest.approx(420.0)
    assert payload.unit_bus_map["KAINJI_H1"] == "BUS_KAINJI_330"

    # IKEDC (700 MW) splits 50/30/20 across its three 330 kV trading points
    assert payload.disco_loads_mw["BUS_IKEJA_WEST_330"] == pytest.approx(350.0)
    assert payload.disco_loads_mw["BUS_EGBIN_330"] == pytest.approx(210.0)
    assert payload.disco_loads_mw["BUS_OKE_ARO_330"] == pytest.approx(140.0)
    assert payload.disco_loads_mw["BUS_KADUNA_330"] == pytest.approx(450.0)
