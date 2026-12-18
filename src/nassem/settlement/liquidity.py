"""Dynamic multi-period Gas-Liquidity Feedback Loop for NESI (Track B - Phase 2).

Captures the core NESI liquidity-to-physics vicious cycle:
  High DisCo ATC&C losses -> Escrow cash shortfall -> Thermal GenCo realized cash
  drops below its Gas Supply Agreement (GSA) take-or-pay threshold -> Reduced gas
  nominations & derated available MW in subsequent settlement windows.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from nassem.models.market import FuelType, MarketSnapshot

if TYPE_CHECKING:
    from nassem.engine import NassemEngine


class LiquidityWindowEvent(BaseModel):
    """Audit record emitted at each review window for every GSA-constrained thermal GenCo."""

    window_index: int = Field(ge=0)
    unit_id: str
    energy_sold_mwh: float = Field(ge=0.0)
    realized_cash_ngn: float = Field(ge=0.0)
    realized_ngn_per_mwh: float = Field(ge=0.0)
    gsa_threshold_ngn_per_mwh: float = Field(ge=0.0)
    prev_availability_factor: float = Field(ge=0.0, le=1.0)
    new_availability_factor: float = Field(ge=0.0, le=1.0)
    status: Literal["derated", "recovered", "stable", "idle"]


class LiquiditySimulationResult(BaseModel):
    """Combined outputs from a multi-period simulation with gas-liquidity feedback."""

    steps: list[Any] = Field(description="Ordered StepResult outputs returned by NassemEngine.")
    events: list[LiquidityWindowEvent] = Field(default_factory=list)
    final_availability_factors: dict[str, float] = Field(default_factory=dict)


class GasLiquidityFeedback:
    """Couples multi-period GenCo Naira cash realization to thermal plant availability."""

    def __init__(
        self,
        *,
        review_window_steps: int = 24,
        min_availability_factor: float = 0.30,
        derate_sensitivity: float = 1.0,
        recovery_step: float = 0.15,
    ) -> None:
        if review_window_steps < 1:
            raise ValueError("review_window_steps must be >= 1.")
        if not (0.0 <= min_availability_factor <= 1.0):
            raise ValueError("min_availability_factor must lie in [0, 1].")
        if derate_sensitivity <= 0.0:
            raise ValueError("derate_sensitivity must be > 0.")
        if not (0.0 <= recovery_step <= 1.0):
            raise ValueError("recovery_step must lie in [0, 1].")

        self.review_window_steps = review_window_steps
        self.min_availability_factor = min_availability_factor
        self.derate_sensitivity = derate_sensitivity
        self.recovery_step = recovery_step

    def _apply_factors(
        self,
        snapshot: MarketSnapshot,
        factors: dict[str, float],
    ) -> MarketSnapshot:
        """Return a copy of `snapshot` with thermal `available_mw` scaled by current factors."""
        updated_gencos = []
        for unit in snapshot.gencos:
            factor = factors.get(unit.unit_id, 1.0)
            if factor < 1.0:
                new_avail = round(unit.available_mw * factor, 4)
                updated_gencos.append(
                    unit.model_copy(
                        update={
                            "available_mw": new_avail,
                            "min_stable_mw": min(unit.min_stable_mw, new_avail),
                        }
                    )
                )
            else:
                updated_gencos.append(unit)
        return snapshot.model_copy(update={"gencos": updated_gencos})

    def run(
        self,
        snapshots: list[MarketSnapshot],
        engine: NassemEngine | None = None,
        *,
        couple_within_window: bool | None = None,
    ) -> LiquiditySimulationResult:
        """Run `snapshots` in sequential review windows, updating gas-plant availability."""
        from nassem.engine import NassemEngine

        sim_engine = engine or NassemEngine()
        factors: dict[str, float] = {}
        all_steps: list[Any] = []
        events: list[LiquidityWindowEvent] = []

        # Track known GSA thresholds for gas-fired thermal units
        gsa_thresholds: dict[str, float] = {}
        for snap in snapshots:
            for unit in snap.gencos:
                if (
                    unit.fuel_type == FuelType.GAS
                    and unit.gsa_take_or_pay_ngn_per_mwh is not None
                    and unit.gsa_take_or_pay_ngn_per_mwh > 0
                ):
                    gsa_thresholds[unit.unit_id] = unit.gsa_take_or_pay_ngn_per_mwh
                    factors.setdefault(unit.unit_id, 1.0)

        window_idx = 0
        for start in range(0, len(snapshots), self.review_window_steps):
            raw_window = snapshots[start : start + self.review_window_steps]
            scaled_window = [self._apply_factors(s, factors) for s in raw_window]

            window_steps = sim_engine.run(scaled_window, couple_horizon=couple_within_window)
            all_steps.extend(window_steps)

            # Aggregate realized cash and energy sold per GSA-constrained thermal unit
            energy_by_unit: dict[str, float] = defaultdict(float)
            cash_by_unit: dict[str, float] = defaultdict(float)
            for step in window_steps:
                for gs in step.settlement.genco_settlements:
                    if gs.unit_id in gsa_thresholds:
                        energy_by_unit[gs.unit_id] += gs.energy_sold_mwh
                        cash_by_unit[gs.unit_id] += gs.realized_cash_ngn

            for unit_id, threshold in sorted(gsa_thresholds.items()):
                prev_factor = factors[unit_id]
                energy = energy_by_unit[unit_id]
                cash = cash_by_unit[unit_id]

                if energy <= 0.0:
                    events.append(
                        LiquidityWindowEvent(
                            window_index=window_idx,
                            unit_id=unit_id,
                            energy_sold_mwh=0.0,
                            realized_cash_ngn=0.0,
                            realized_ngn_per_mwh=0.0,
                            gsa_threshold_ngn_per_mwh=threshold,
                            prev_availability_factor=prev_factor,
                            new_availability_factor=prev_factor,
                            status="idle",
                        )
                    )
                    continue

                realized_rate = cash / energy
                if realized_rate < threshold:
                    shortfall_frac = (threshold - realized_rate) / threshold
                    target = prev_factor * max(
                        0.0, 1.0 - shortfall_frac * self.derate_sensitivity
                    )
                    new_factor = round(max(self.min_availability_factor, target), 4)
                    status: Literal["derated", "recovered", "stable", "idle"] = (
                        "derated" if new_factor < prev_factor else "stable"
                    )
                else:
                    if prev_factor < 1.0:
                        new_factor = round(min(1.0, prev_factor + self.recovery_step), 4)
                        status = "recovered" if new_factor > prev_factor else "stable"
                    else:
                        new_factor = 1.0
                        status = "stable"

                factors[unit_id] = new_factor
                events.append(
                    LiquidityWindowEvent(
                        window_index=window_idx,
                        unit_id=unit_id,
                        energy_sold_mwh=round(energy, 4),
                        realized_cash_ngn=round(cash, 2),
                        realized_ngn_per_mwh=round(realized_rate, 2),
                        gsa_threshold_ngn_per_mwh=threshold,
                        prev_availability_factor=prev_factor,
                        new_availability_factor=new_factor,
                        status=status,
                    )
                )

            window_idx += 1

        return LiquiditySimulationResult(
            steps=all_steps,
            events=events,
            final_availability_factors=dict(factors),
        )
