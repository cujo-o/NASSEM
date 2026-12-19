"""Parser for the NISO / ML4PS Technical Modelling Workbook (Track B).

Reads `Final Modelling Data to Support Research_ML4PS_FUT Minna_July_2026.xlsx`:
  - `GENERATORS` sheet -> `list[GenCoUnit]` (either 156 individual units or 34 plants)
  - `LOAD` sheet -> multi-bus `disco_bus_load_shares`, cross-border `ExportObligation`s
    (`WAPP` / `NIGERLEC`), and `ELIG CSTMER` industrial Eligible Customer loads.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from nassem.ingestion.registry import (
    PLANT_GRID_DEFAULTS,
    TURBINE_COST_DEFAULTS,
    normalize_bus_id,
    normalize_disco_id,
)
from nassem.models.market import ExportObligation, FuelType, GenCoUnit


class NisoTechnicalData(BaseModel):
    """Structured fleet, multi-bus DisCo load weights, exports, and Eligible Customers."""

    gencos: list[GenCoUnit] = Field(default_factory=list)
    disco_bus_load_shares: dict[str, dict[str, float]] = Field(default_factory=dict)
    exports: list[ExportObligation] = Field(default_factory=list)
    eligible_customer_loads_mw: dict[str, float] = Field(default_factory=dict)


def _slugify(value: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", value.strip().upper()).strip("_")


def _safe_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text or text.startswith("#"):
            return default
        try:
            return float(text)
        except ValueError:
            return default
    return default


def parse_niso_technical_workbook(
    workbook_path: str | Path,
    *,
    aggregate_by_plant: bool = True,
    availability_factor: float = 1.0,
    export_price_ngn_per_mwh: float = 115000.0,
    srmc_overrides: dict[str, float] | None = None,
) -> NisoTechnicalData:
    """Parse NISO's ML4PS technical Excel workbook into NASSEM market primitives.

    Args:
        workbook_path: Path to `Final Modelling Data to Support Research_*.xlsx`.
        aggregate_by_plant: If True, aggregates individual turbines into 34 plant-level
            `GenCoUnit`s; if False, emits all ~156 individual generating units.
        availability_factor: Uniform derating multiplier in (0, 1] applied to `PMax (MW)`
            (e.g., 0.55 to approximate typical Nigerian operational availability).
        export_price_ngn_per_mwh: Default bilateral export tariff for WAPP/NIGERLEC rows.
        srmc_overrides: Optional mapping of plant name or unit_id -> custom SRMC (NGN/MWh).
    """
    try:
        import openpyxl
    except ImportError as exc:
        raise RuntimeError(
            "openpyxl is required to parse NISO Excel workbooks. "
            "Install it with `pip install openpyxl` or `pip install -e '.[etl]'`."
        ) from exc

    path = Path(workbook_path)
    overrides = {k.strip().upper(): v for k, v in (srmc_overrides or {}).items()}

    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        gencos = _parse_generators_sheet(
            wb["GENERATORS"],
            aggregate_by_plant=aggregate_by_plant,
            availability_factor=availability_factor,
            srmc_overrides=overrides,
        )
        disco_shares, exports, ec_loads = _parse_load_sheet(
            wb["LOAD"],
            export_price_ngn_per_mwh=export_price_ngn_per_mwh,
        )
    finally:
        wb.close()

    return NisoTechnicalData(
        gencos=gencos,
        disco_bus_load_shares=disco_shares,
        exports=exports,
        eligible_customer_loads_mw=ec_loads,
    )


def _parse_generators_sheet(
    ws: Any,
    *,
    aggregate_by_plant: bool,
    availability_factor: float,
    srmc_overrides: dict[str, float],
) -> list[GenCoUnit]:
    raw_units: list[tuple[str, str, str, float, float]] = []
    cur_plant = ""
    cur_turbine = "GAS"

    for row in ws.iter_rows(min_row=3, values_only=True):
        if not row or not any(row):
            continue
        if len(row) > 1 and row[1] is not None and str(row[1]).strip():
            cur_plant = str(row[1]).strip().upper()
        if len(row) > 2 and row[2] is not None and str(row[2]).strip():
            cur_turbine = str(row[2]).strip().upper()

        unit_raw = row[3] if len(row) > 3 else None
        pmax_raw = row[5] if len(row) > 5 else None
        pmin_raw = row[6] if len(row) > 6 else 0.0
        if unit_raw is None or pmax_raw is None:
            continue

        pmax = _safe_float(pmax_raw, default=-1.0)
        if pmax <= 0.0:
            continue
        pmin = max(0.0, _safe_float(pmin_raw, default=0.0))
        raw_units.append((cur_plant, cur_turbine, str(unit_raw).strip(), pmax, pmin))

    units_out: list[GenCoUnit] = []
    if aggregate_by_plant:
        grouped: dict[str, list[tuple[str, float, float]]] = defaultdict(list)
        for plant, turbine, _, pmax, pmin in raw_units:
            grouped[plant].append((turbine, pmax, pmin))

        for plant, entries in sorted(grouped.items()):
            turbine = entries[0][0]
            fuel_type, default_srmc, default_gsa = TURBINE_COST_DEFAULTS.get(
                turbine, (FuelType.GAS, 82000.0, 66000.0)
            )
            bus_id, zone = PLANT_GRID_DEFAULTS.get(plant, (f"BUS_{_slugify(plant)}", "NATIONAL"))
            total_pmax = sum(e[1] for e in entries) * availability_factor
            # When aggregating a multi-unit plant, min_stable reflects a single unit floor
            min_unit_pmin = min((e[2] for e in entries if e[2] > 0), default=0.0)
            unit_id = _slugify(plant)
            srmc = srmc_overrides.get(unit_id, srmc_overrides.get(plant, default_srmc))

            units_out.append(
                GenCoUnit(
                    unit_id=unit_id,
                    name=plant.title(),
                    fuel_type=fuel_type,
                    bus_id=bus_id,
                    zone=zone,
                    available_mw=round(total_pmax, 3),
                    min_stable_mw=round(min(min_unit_pmin, total_pmax), 3),
                    srmc_ngn_per_mwh=srmc,
                    gsa_take_or_pay_ngn_per_mwh=default_gsa,
                )
            )
    else:
        seen_ids: dict[str, int] = {}
        for plant, turbine, unit_name, pmax, pmin in raw_units:
            fuel_type, default_srmc, default_gsa = TURBINE_COST_DEFAULTS.get(
                turbine, (FuelType.GAS, 82000.0, 66000.0)
            )
            bus_id, zone = PLANT_GRID_DEFAULTS.get(plant, (f"BUS_{_slugify(plant)}", "NATIONAL"))
            base_id = _slugify(unit_name)
            count = seen_ids.get(base_id, 0) + 1
            seen_ids[base_id] = count
            unit_id = base_id if count == 1 else f"{base_id}_{count}"
            avail = pmax * availability_factor
            srmc = srmc_overrides.get(unit_id, srmc_overrides.get(plant, default_srmc))

            units_out.append(
                GenCoUnit(
                    unit_id=unit_id,
                    name=f"{plant.title()} ({unit_name})",
                    fuel_type=fuel_type,
                    bus_id=bus_id,
                    zone=zone,
                    available_mw=round(avail, 3),
                    min_stable_mw=round(min(pmin, avail), 3),
                    srmc_ngn_per_mwh=srmc,
                    gsa_take_or_pay_ngn_per_mwh=default_gsa,
                )
            )

    return units_out


def _parse_load_sheet(
    ws: Any,
    *,
    export_price_ngn_per_mwh: float,
) -> tuple[dict[str, dict[str, float]], list[ExportObligation], dict[str, float]]:
    disco_bus_mw: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    export_rows: dict[tuple[str, str], float] = defaultdict(float)
    ec_loads: dict[str, float] = defaultdict(float)

    for row in ws.iter_rows(min_row=2, values_only=True):
        if not row or row[0] is None or len(row) < 4:
            continue
        bus_name = normalize_bus_id(str(row[0]))
        zone_raw = str(row[1]).strip().upper() if row[1] is not None else ""
        in_service = _safe_float(row[2], default=0.0)
        pload_mw = max(0.0, _safe_float(row[3], default=0.0))

        if in_service <= 0 or pload_mw <= 0:
            continue

        if zone_raw in ("WAPP", "NIGERLEC"):
            export_rows[(zone_raw, bus_name)] += pload_mw
        elif zone_raw == "ELIG CSTMER":
            ec_id = f"EC_{_slugify(bus_name)}"
            ec_loads[ec_id] += pload_mw
        else:
            disco_id = normalize_disco_id(zone_raw)
            if disco_id:
                disco_bus_mw[disco_id][bus_name] += pload_mw

    # Convert in-service MW weights into normalized per-DisCo bus_load_shares
    disco_shares: dict[str, dict[str, float]] = {}
    for disco_id, bus_map in sorted(disco_bus_mw.items()):
        total = sum(bus_map.values())
        if total > 0:
            disco_shares[disco_id] = {
                bus: round(mw / total, 6) for bus, mw in sorted(bus_map.items())
            }

    exports: list[ExportObligation] = []
    for (zone_raw, bus_name), mw in sorted(export_rows.items()):
        counterparty = (
            "CEB_Sakete" if "SAKETE" in bus_name.upper() else f"{zone_raw}_{_slugify(bus_name)}"
        )
        exports.append(
            ExportObligation(
                export_id=f"EXP_{_slugify(bus_name)}",
                counterparty=counterparty,
                intertie_bus_id=bus_name,
                genco_unit_id=None,
                scheduled_mw=round(mw, 3),
                price_ngn_per_mwh=export_price_ngn_per_mwh,
            )
        )

    return disco_shares, exports, {k: round(v, 3) for k, v in sorted(ec_loads.items())}
