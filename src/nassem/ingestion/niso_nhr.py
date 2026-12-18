"""Native parser for NISO daily National Hourly Reading (NHR) Excel workbooks (Track B).

Supports both:
  - Full daily `NHR DDMMYYYY.xlsx` workbooks (`WorkBook` + optional `Sheet1` telemetry), and
  - Situation Room `NHR DDMMYYYY Template for Situation Room.xlsx` workbooks (`WorkSheet`).

Handles real-world 2026 NISO quirks observed across January-September 2026:
  - Dynamic section detection (11 DisCos in Jan vs. 12 DisCos with `APLE` in Jun-Sep)
  - Label-driven DisCo lookup (immune to `KANO`/`KADUNA` row-order swaps between sections)
  - Excel formula errors (`#DIV/0!`, `#VALUE!`) and lock/sample files (`~$*.xlsx`, `*SAMPLE*.xlsx`)
  - Optional hourly grid frequency (Hz) and `Sent out Gen` extraction from `Sheet1`
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from nassem.ingestion.loaders import MarketDataLoader
from nassem.ingestion.niso_technical import NisoTechnicalData, parse_niso_technical_workbook
from nassem.ingestion.registry import DEFAULT_DISCO_PROFILES, normalize_disco_id
from nassem.models.market import (
    BilateralContract,
    DisCo,
    ExportObligation,
    FeederBandProfile,
    GenCoUnit,
    MarketSnapshot,
    PricingRegime,
)

_FILENAME_DATE_RE = re.compile(r"NHR\s*(\d{2})(\d{2})(\d{4})", re.IGNORECASE)
_ACTUAL_FREQ_RE = re.compile(
    r"ACTUAL\s*\(\s*(\d{2})00\s*HRS\s*\)\s*([0-9]+(?:\.[0-9]+)?)\s*HZ",
    re.IGNORECASE,
)


class NisoNhrHourRecord(BaseModel):
    """Parsed NISO hourly DisCo nominations, allocations, actuals, and grid telemetry."""

    timestep: str = Field(description="ISO-8601 WAT (+01:00) timestamp for hour-ending interval.")
    hour: int = Field(ge=1, le=24)
    nominations_mw: dict[str, float] = Field(default_factory=dict)
    allocations_mw: dict[str, float] = Field(default_factory=dict)
    actuals_mw: dict[str, float] = Field(default_factory=dict)
    frequency_hz: float | None = None
    sent_out_gen_actual_mw: float | None = None
    sent_out_gen_allocated_mw: float | None = None


class NisoNhrDay(BaseModel):
    """Complete 24-hour operational record parsed from one daily NISO NHR workbook."""

    report_date: dt.date
    source_file: str
    hours: list[NisoNhrHourRecord] = Field(default_factory=list)


def _safe_mw(value: Any) -> float:
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    if isinstance(value, str):
        text = value.strip()
        if not text or text.startswith("#"):
            return 0.0
        try:
            return max(0.0, float(text))
        except ValueError:
            return 0.0
    return 0.0


def _hour_to_iso_wat(report_date: dt.date, hour: int) -> str:
    """Convert NISO hour 1..24 (0100HRS..2400HRS) to ISO-8601 WAT (+01:00)."""
    base = dt.datetime.combine(
        report_date,
        dt.time(0, 0),
        tzinfo=dt.timezone(dt.timedelta(hours=1)),
    )
    return (base + dt.timedelta(hours=hour)).isoformat()


def _extract_date_from_filename(path: Path) -> dt.date | None:
    match = _FILENAME_DATE_RE.search(path.name)
    if not match:
        return None
    day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def _extract_sheet1_metadata(
    ws: Any,
) -> tuple[dt.date | None, dict[int, float], dict[int, float], dict[int, float]]:
    """Extract report date, hourly frequency (Hz), and Sent-out Gen from `Sheet1`."""
    report_date: dt.date | None = None
    freq_by_hour: dict[int, float] = {}
    sent_actual_by_hour: dict[int, float] = {}
    sent_alloc_by_hour: dict[int, float] = {}

    # Track the active odd/even hour pair as we scan vertically through 2-column blocks
    current_left_hour: int | None = None
    current_right_hour: int | None = None

    for r_idx, row in enumerate(ws.iter_rows(min_row=1, max_col=22, values_only=True), start=1):
        if r_idx <= 3 and report_date is None:
            for cell in row[:10]:
                if isinstance(cell, dt.datetime):
                    report_date = cell.date()
                    break
                if isinstance(cell, dt.date):
                    report_date = cell
                    break

        for c_idx, cell in enumerate(row):
            if not isinstance(cell, str):
                continue
            m = _ACTUAL_FREQ_RE.search(cell)
            if m:
                hr = int(m.group(1))
                hz = float(m.group(2))
                if 1 <= hr <= 24:
                    freq_by_hour[hr] = hz
                    if c_idx < 10:
                        current_left_hour = hr
                    else:
                        current_right_hour = hr

        # Detect 'Sent out Gen' rows (left panel C2 -> C5 alloc / C6 actual; right C14 -> C17/C18)
        if len(row) >= 6 and isinstance(row[1], str) and "SENT OUT" in row[1].upper():
            if current_left_hour is not None:
                if isinstance(row[4], (int, float)):
                    sent_alloc_by_hour[current_left_hour] = float(row[4])
                if isinstance(row[5], (int, float)):
                    sent_actual_by_hour[current_left_hour] = float(row[5])
        if len(row) >= 18 and isinstance(row[13], str) and "SENT OUT" in row[13].upper():
            if current_right_hour is not None:
                if isinstance(row[16], (int, float)):
                    sent_alloc_by_hour[current_right_hour] = float(row[16])
                if isinstance(row[17], (int, float)):
                    sent_actual_by_hour[current_right_hour] = float(row[17])

    return report_date, freq_by_hour, sent_alloc_by_hour, sent_actual_by_hour


def _parse_workbook_matrix(ws: Any) -> dict[str, dict[str, list[float]]]:
    """Parse NOMINATION, ACTUAL, and ALLOCATION 24-hour matrices from `WorkBook`/`WorkSheet`."""
    sections: dict[str, dict[str, list[float]]] = {
        "nomination": {},
        "actual": {},
        "allocation": {},
    }
    rows = list(ws.iter_rows(min_row=1, max_row=65, max_col=28, values_only=True))

    active_section: str | None = None
    hour_col_indices: dict[int, int] = {}

    for row in rows:
        # 1. Detect section title row (e.g., 'DISCOs HOURLY LOAD NOMINATION')
        title_hit = None
        for cell in row:
            if isinstance(cell, str):
                upper = cell.upper()
                if "HOURLY" in upper and "LOAD" in upper:
                    if "NOMINATION" in upper:
                        title_hit = "nomination"
                    elif "ACTUAL" in upper:
                        title_hit = "actual"
                    elif "ALLOCATION" in upper:
                        title_hit = "allocation"
                    break
        if title_hit is not None:
            active_section = title_hit
            hour_col_indices = {}
            continue

        if active_section is None:
            continue

        # 2. Detect hour header row (`DISCOS/TIME` or `HOURS` followed by integers 1..24)
        col_map = {
            int(val): idx
            for idx, val in enumerate(row)
            if isinstance(val, (int, float))
            and not isinstance(val, bool)
            and float(val).is_integer()
            and 1 <= int(val) <= 24
        }
        if len(col_map) >= 12 and 1 in col_map and 24 in col_map:
            hour_col_indices = col_map
            continue

        if not hour_col_indices:
            continue

        # 3. Parse DisCo row using normalized label in column B (fallback col A)
        label_cell = row[1] if len(row) > 1 and isinstance(row[1], str) else None
        if label_cell is None and row and isinstance(row[0], str):
            label_cell = row[0]
        if label_cell is None:
            continue

        disco_id = normalize_disco_id(label_cell)
        if disco_id is None:
            continue

        hourly_vals = [
            round(_safe_mw(row[hour_col_indices[hr]]), 4) if hr in hour_col_indices else 0.0
            for hr in range(1, 25)
        ]
        sections[active_section][disco_id] = hourly_vals

    return sections


def parse_niso_nhr_workbook(
    workbook_path: str | Path,
    *,
    include_sheet1_telemetry: bool = True,
) -> NisoNhrDay:
    """Parse a single daily NISO NHR `.xlsx` workbook into a 24-hour `NisoNhrDay`."""
    try:
        import openpyxl
    except ImportError as exc:
        raise RuntimeError(
            "openpyxl is required to parse NISO Excel workbooks. "
            "Install it with `pip install openpyxl` or `pip install -e '.[etl]'`."
        ) from exc

    path = Path(workbook_path)
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        sheet_names = wb.sheetnames
        matrix_sheet = (
            "WorkBook"
            if "WorkBook" in sheet_names
            else ("WorkSheet" if "WorkSheet" in sheet_names else None)
        )
        if matrix_sheet is None:
            raise ValueError(
                f"{path.name} does not contain a 'WorkBook' or 'WorkSheet' tab "
                f"(found: {sheet_names})."
            )

        sections = _parse_workbook_matrix(wb[matrix_sheet])

        sheet1_date: dt.date | None = None
        freq_by_hour: dict[int, float] = {}
        sent_alloc_by_hour: dict[int, float] = {}
        sent_actual_by_hour: dict[int, float] = {}

        if include_sheet1_telemetry and "Sheet1" in sheet_names:
            sheet1_date, freq_by_hour, sent_alloc_by_hour, sent_actual_by_hour = (
                _extract_sheet1_metadata(wb["Sheet1"])
            )
    finally:
        wb.close()

    report_date = _extract_date_from_filename(path) or sheet1_date
    if report_date is None:
        raise ValueError(f"Could not determine report date from filename or Sheet1: {path.name}")

    hours: list[NisoNhrHourRecord] = []
    for hr in range(1, 25):
        idx = hr - 1
        hours.append(
            NisoNhrHourRecord(
                timestep=_hour_to_iso_wat(report_date, hr),
                hour=hr,
                nominations_mw={d: vals[idx] for d, vals in sections["nomination"].items()},
                allocations_mw={d: vals[idx] for d, vals in sections["allocation"].items()},
                actuals_mw={d: vals[idx] for d, vals in sections["actual"].items()},
                frequency_hz=freq_by_hour.get(hr),
                sent_out_gen_allocated_mw=sent_alloc_by_hour.get(hr),
                sent_out_gen_actual_mw=sent_actual_by_hour.get(hr),
            )
        )

    return NisoNhrDay(report_date=report_date, source_file=path.name, hours=hours)


def discover_niso_nhr_files(
    path: str | Path,
    *,
    start_date: dt.date | str | None = None,
    end_date: dt.date | str | None = None,
    include_templates: bool = False,
) -> list[tuple[dt.date, Path]]:
    """Find and date-sort daily NISO NHR workbooks from a file or directory tree.

    Automatically skips Excel lock files (`~$*.xlsx`), blank sample templates
    (`*SAMPLE*.xlsx`), and non-NHR folders (avoiding deep unrelated zip trees).
    """
    target = Path(path)
    start = dt.date.fromisoformat(start_date) if isinstance(start_date, str) else start_date
    end = dt.date.fromisoformat(end_date) if isinstance(end_date, str) else end_date

    if target.is_file():
        file_date = _extract_date_from_filename(target) or dt.date.today()
        return [(file_date, target)]

    # Scan only NHR subdirectories if pointed at a parent containing unrelated folders
    scan_roots: list[Path] = []
    nhr_children = [
        child
        for child in target.iterdir()
        if child.is_dir() and child.name.upper().startswith("NHR")
    ]
    if nhr_children:
        scan_roots.extend(sorted(nhr_children))
    else:
        scan_roots.append(target)

    by_date: dict[dt.date, Path] = {}
    for root in scan_roots:
        for file_path in sorted(root.rglob("*.xlsx")):
            name_lower = file_path.name.lower()
            if file_path.name.startswith("~$") or "sample" in name_lower:
                continue
            is_template = "template" in name_lower
            if is_template and not include_templates:
                continue

            file_date = _extract_date_from_filename(file_path)
            if file_date is None:
                continue
            if start is not None and file_date < start:
                continue
            if end is not None and file_date > end:
                continue

            # Prefer full NHR workbook over Situation Room template if both exist
            if file_date not in by_date or not is_template:
                by_date[file_date] = file_path

    return sorted(by_date.items(), key=lambda pair: pair[0])


class NisoNhrExcelLoader(MarketDataLoader):
    """Loads one or more NISO daily NHR Excel workbooks into NASSEM `MarketSnapshot`s."""

    def __init__(
        self,
        nhr_workbook_path: str | Path,
        *,
        gencos: list[GenCoUnit] | None = None,
        technical_workbook_path: str | Path | None = None,
        demand_basis: Literal["nomination", "allocation", "actual"] = "nomination",
        start_date: dt.date | str | None = None,
        end_date: dt.date | str | None = None,
        pricing_regime: PricingRegime = PricingRegime.UNIFORM,
        bilateral_contracts: list[BilateralContract] | None = None,
        exports: list[ExportObligation] | None = None,
        disco_feeder_overrides: dict[str, list[FeederBandProfile]] | None = None,
        availability_factor: float = 0.55,
        include_technical_exports: bool = True,
        include_sheet1_telemetry: bool = False,
    ) -> None:
        self.nhr_workbook_path = Path(nhr_workbook_path)
        self.gencos = gencos
        self.technical_workbook_path = (
            Path(technical_workbook_path) if technical_workbook_path else None
        )
        self.demand_basis = demand_basis
        self.start_date = start_date
        self.end_date = end_date
        self.pricing_regime = pricing_regime
        self.bilateral_contracts = bilateral_contracts or []
        self.exports = exports
        self.disco_feeder_overrides = disco_feeder_overrides or {}
        self.availability_factor = availability_factor
        self.include_technical_exports = include_technical_exports
        self.include_sheet1_telemetry = include_sheet1_telemetry

    def load_days(self) -> list[NisoNhrDay]:
        """Parse and return raw 24-hour `NisoNhrDay` records for diagnostics or ETL."""
        files = discover_niso_nhr_files(
            self.nhr_workbook_path,
            start_date=self.start_date,
            end_date=self.end_date,
        )
        return [
            parse_niso_nhr_workbook(
                file_path, include_sheet1_telemetry=self.include_sheet1_telemetry
            )
            for _, file_path in files
        ]

    def load(self) -> list[MarketSnapshot]:
        """Return ordered hourly `MarketSnapshot`s ready for `NassemEngine.run()`."""
        tech_data: NisoTechnicalData | None = None
        if self.technical_workbook_path is not None:
            tech_data = parse_niso_technical_workbook(
                self.technical_workbook_path,
                aggregate_by_plant=True,
                availability_factor=self.availability_factor,
            )

        gencos = self.gencos if self.gencos is not None else (tech_data.gencos if tech_data else [])
        exports = (
            self.exports
            if self.exports is not None
            else (tech_data.exports if (tech_data and self.include_technical_exports) else [])
        )
        bus_shares_by_disco = tech_data.disco_bus_load_shares if tech_data else {}

        days = self.load_days()
        snapshots: list[MarketSnapshot] = []

        for day in days:
            for hour_rec in day.hours:
                if self.demand_basis == "nomination":
                    demand_map = hour_rec.nominations_mw
                elif self.demand_basis == "allocation":
                    demand_map = hour_rec.allocations_mw
                else:
                    demand_map = hour_rec.actuals_mw

                discos: list[DisCo] = []
                for disco_id, mw in sorted(demand_map.items()):
                    defaults = DEFAULT_DISCO_PROFILES.get(disco_id)
                    feeders = self.disco_feeder_overrides.get(
                        disco_id,
                        list(defaults.feeder_bands) if defaults else [],
                    )
                    discos.append(
                        DisCo(
                            disco_id=disco_id,
                            name=defaults.name if defaults else disco_id,
                            bus_id=defaults.default_bus_id if defaults else f"BUS_{disco_id}",
                            bus_load_shares=bus_shares_by_disco.get(disco_id, {}),
                            zone=defaults.zone if defaults else "NATIONAL",
                            nomination_mw=mw,
                            feeder_bands=feeders,
                            serc_jurisdiction=defaults.serc_jurisdiction if defaults else None,
                        )
                    )

                snapshots.append(
                    MarketSnapshot(
                        timestep=hour_rec.timestep,
                        duration_hours=1.0,
                        pricing_regime=self.pricing_regime,
                        gencos=gencos,
                        discos=discos,
                        bilateral_contracts=self.bilateral_contracts,
                        exports=exports,
                    )
                )

        return snapshots
