"""Track B tests: Native NISO NHR and technical workbook ingestion (self-contained)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

openpyxl = pytest.importorskip("openpyxl")

from nassem import NassemEngine  # noqa: E402
from nassem.ingestion import (  # noqa: E402
    DEFAULT_DISCO_PROFILES,
    NisoNhrExcelLoader,
    discover_niso_nhr_files,
    normalize_bus_id,
    normalize_disco_id,
    parse_niso_nhr_workbook,
    parse_niso_technical_workbook,
)
from nassem.ingestion.registry import PLANT_GRID_DEFAULTS  # noqa: E402
from nassem.models.market import FuelType  # noqa: E402


def _make_sample_nhr_xlsx(
    path: Path,
    *,
    report_date: dt.date,
    include_aple: bool = True,
    swap_kano_kaduna_in_alloc: bool = False,
    sheet_name: str = "WorkBook",
    include_sheet1: bool = True,
) -> Path:
    """Create a minimal synthetic workbook mirroring real 2026 NISO NHR layouts."""
    wb = openpyxl.Workbook()
    first = wb.active

    if include_sheet1:
        first.title = "Sheet1"
        first["D1"] = dt.datetime.combine(report_date, dt.time(0, 0))
        first["F3"] = "ACTUAL (0100HRS) 50.43Hz"
        first["R3"] = "ACTUAL (0200HRS) 50.31Hz"
        first["B18"] = "Sent out Gen"
        first["E18"] = 4100.0
        first["F18"] = 3726.0
        first["N18"] = "Sent out Gen"
        first["Q18"] = 4050.0
        first["R18"] = 3680.0
        ws = wb.create_sheet(sheet_name)
    else:
        first.title = sheet_name
        ws = first

    discos_base = ["ABUJA", "IKEJA", "KADUNA", "KANO", "P/H", "YOLA"]
    if include_aple:
        discos_base.append("APLE")

    def write_block(start_row: int, title: str, header_lbl: str, names: list[str], base_mw: float):
        ws.cell(row=start_row, column=10, value=title)
        ws.cell(row=start_row + 1, column=2, value=header_lbl)
        for hr in range(1, 25):
            ws.cell(row=start_row + 1, column=2 + hr, value=hr)
        for idx, name in enumerate(names):
            r = start_row + 2 + idx
            ws.cell(row=r, column=2, value=name)
            for hr in range(1, 25):
                val: float | str = base_mw + idx * 10.0 + hr
                if name == "APLE" and hr == 1:
                    val = "#DIV/0!"  # Real NISO Excel error quirk
                ws.cell(row=r, column=2 + hr, value=val)

    write_block(2, "DISCOs HOURLY LOAD NOMINATION", "DISCOS/TIME", discos_base, 200.0)
    write_block(18, "DISCOs HOURLY LOAD ACTUAL", "HOURS", discos_base, 170.0)

    alloc_names = list(discos_base)
    if swap_kano_kaduna_in_alloc:
        i_kd, i_kn = alloc_names.index("KADUNA"), alloc_names.index("KANO")
        alloc_names[i_kd], alloc_names[i_kn] = alloc_names[i_kn], alloc_names[i_kd]
    alloc_start = 35 if include_aple else 34
    write_block(alloc_start, "DISCOs HOURLY LOAD ALLOCATION", "HOURS", alloc_names, 180.0)

    wb.save(path)
    return path


def _make_sample_technical_xlsx(path: Path) -> Path:
    """Create a synthetic workbook mirroring NISO's July 2026 ML4PS Technical Workbook."""
    wb = openpyxl.Workbook()
    ws_gen = wb.active
    ws_gen.title = "GENERATORS"
    ws_gen.append(["EXISTING GENERATION PLANTS DATA"])
    ws_gen.append(["S/N", "PLANT", "TURBINE", "UNIT", "TV", "PMax (MW)", "PMin (MW)"])
    # Forward-filled PLANT and TURBINE columns, just like NISO's spreadsheet
    ws_gen.append([1, "EGBIN", "STEAM", "EGBINST 1", 16, 220.0, 55.0])
    ws_gen.append([None, None, None, "EGBINST 2", 16, 220.0, 55.0])
    ws_gen.append([2, "KAINJI", "HYDRO", "KAINJI 1G5", 16, 120.0, 20.0])
    ws_gen.append([None, None, None, "KAINJI 1G6", 16, 120.0, 20.0])
    ws_gen.append([3, "AZURA", "GAS", "AZURA GT1", 16, 150.0, 75.0])

    ws_load = wb.create_sheet("LOAD")
    ws_load.append(["Bus  Name", "Zone Name", "In Service", "Pload (MW)", "Qload (Mvar)"])
    ws_load.append(["IKEJA W 3    330.00", "IKEJA EDC", 1, 300.0, 40.0])
    ws_load.append(["OKE_ARO_3    330.00", "IKEJA EDC", 1, 100.0, 15.0])
    ws_load.append(["OFFLINE_BUS  132.00", "IKEJA EDC", 0, 500.0, 50.0])  # out of service
    ws_load.append(["KADUNA 3     330.00", "KAD EDC", 1, 200.0, 25.0])
    ws_load.append(["SAKETE 3     330.00", "WAPP", 1, 120.0, 10.0])
    ws_load.append(["NIAMEY 1     132.00", "NIGERLEC", 1, 50.0, 5.0])
    ws_load.append(["KAM STEEL    132.00", "ELIG CSTMER", 1, 25.0, 4.0])

    wb.save(path)
    return path


def test_normalize_disco_id_handles_all_niso_and_myto_aliases() -> None:
    assert normalize_disco_id("Kaduna") == "KAEDCO"
    assert normalize_disco_id("KAD EDC") == "KAEDCO"
    assert normalize_disco_id("Kano") == "KEDCO"
    assert normalize_disco_id("P/H") == "PHED"
    assert normalize_disco_id("PH EDC") == "PHED"
    assert normalize_disco_id("Port Harcourt") == "PHED"
    assert normalize_disco_id("Yola ") == "YEDC"
    assert normalize_disco_id("Aple") == "APLE"
    assert normalize_disco_id("IBAD EDC") == "IBEDC"
    assert normalize_disco_id("Total") is None


def test_bus_ids_are_canonically_single_spaced_across_registry() -> None:
    assert normalize_bus_id("BENIN 3      330.00 ") == "BENIN 3 330.00"
    for prof in DEFAULT_DISCO_PROFILES.values():
        assert "  " not in prof.default_bus_id
        assert prof.default_bus_id == normalize_bus_id(prof.default_bus_id)
    for bus_id, _ in PLANT_GRID_DEFAULTS.values():
        assert "  " not in bus_id
        assert bus_id == normalize_bus_id(bus_id)


def test_parse_niso_nhr_handles_row_swaps_aple_and_sheet1_telemetry(tmp_path: Path) -> None:
    jan_file = _make_sample_nhr_xlsx(
        tmp_path / "NHR 01012026.xlsx",
        report_date=dt.date(2026, 1, 1),
        include_aple=False,
        swap_kano_kaduna_in_alloc=True,
    )
    jan_day = parse_niso_nhr_workbook(jan_file, include_sheet1_telemetry=True)

    assert jan_day.report_date == dt.date(2026, 1, 1)
    assert len(jan_day.hours) == 24
    assert "APLE" not in jan_day.hours[0].nominations_mw
    # KANO and KADUNA were swapped in ALLOCATION: verify label lookup didn't mix them up
    assert jan_day.hours[0].allocations_mw["KAEDCO"] == pytest.approx(211.0)
    assert jan_day.hours[0].allocations_mw["KEDCO"] == pytest.approx(201.0)
    # Sheet1 telemetry extracted cleanly
    assert jan_day.hours[0].frequency_hz == pytest.approx(50.43)
    assert jan_day.hours[0].sent_out_gen_actual_mw == pytest.approx(3726.0)
    assert jan_day.hours[1].frequency_hz == pytest.approx(50.31)

    # Situation Room template with APLE and #DIV/0! error cell
    tpl_file = _make_sample_nhr_xlsx(
        tmp_path / "NHR 01062026 Template for Situation Room.xlsx",
        report_date=dt.date(2026, 6, 1),
        include_aple=True,
        sheet_name="WorkSheet",
        include_sheet1=False,
    )
    tpl_day = parse_niso_nhr_workbook(tpl_file)
    assert tpl_day.hours[0].nominations_mw["APLE"] == 0.0  # #DIV/0! safely coerced to 0.0
    assert tpl_day.hours[1].nominations_mw["APLE"] > 0.0


def test_discover_niso_nhr_skips_locks_samples_and_filters_dates(tmp_path: Path) -> None:
    nhr_dir = tmp_path / "NHR JUNE 2026"
    nhr_dir.mkdir()
    _make_sample_nhr_xlsx(nhr_dir / "NHR 01062026.xlsx", report_date=dt.date(2026, 6, 1))
    _make_sample_nhr_xlsx(nhr_dir / "NHR 02062026.xlsx", report_date=dt.date(2026, 6, 2))
    _make_sample_nhr_xlsx(nhr_dir / "NHR 03062026.xlsx", report_date=dt.date(2026, 6, 3))
    (nhr_dir / "~$NHR 01062026.xlsx").write_bytes(b"lock")
    (nhr_dir / "NHR SAMPLE NEW.xlsx").write_bytes(b"sample")
    (nhr_dir / "NHR 02062026 Template for Situation Room.xlsx").write_bytes(b"tpl")

    found = discover_niso_nhr_files(tmp_path, start_date="2026-06-01", end_date="2026-06-02")
    assert [d for d, _ in found] == [dt.date(2026, 6, 1), dt.date(2026, 6, 2)]
    assert all("Template" not in p.name for _, p in found)


def test_parse_technical_workbook_and_run_24h_engine(tmp_path: Path) -> None:
    tech_file = _make_sample_technical_xlsx(tmp_path / "tech.xlsx")
    nhr_file = _make_sample_nhr_xlsx(
        tmp_path / "NHR 01062026.xlsx",
        report_date=dt.date(2026, 6, 1),
        include_aple=True,
    )

    tech = parse_niso_technical_workbook(tech_file, aggregate_by_plant=True)
    assert len(tech.gencos) == 3
    by_id = {g.unit_id: g for g in tech.gencos}
    assert by_id["EGBIN"].available_mw == pytest.approx(440.0)
    assert by_id["KAINJI"].fuel_type == FuelType.HYDRO
    assert by_id["KAINJI"].available_mw == pytest.approx(240.0)

    # Multi-bus IKEDC shares ignore out-of-service row: 300/(300+100)=0.75, 100/400=0.25
    assert tech.disco_bus_load_shares["IKEDC"]["IKEJA W 3 330.00"] == pytest.approx(0.75)
    assert tech.disco_bus_load_shares["IKEDC"]["OKE_ARO_3 330.00"] == pytest.approx(0.25)

    # Exports & Eligible Customers separated cleanly from DisCos
    assert {e.export_id for e in tech.exports} == {
        "EXP_SAKETE_3_330_00",
        "EXP_NIAMEY_1_132_00",
    }
    assert tech.eligible_customer_loads_mw["EC_KAM_STEEL_132_00"] == pytest.approx(25.0)

    # Full 24-hour end-to-end load + clearing + Naira settlement run
    loader = NisoNhrExcelLoader(
        nhr_file,
        technical_workbook_path=tech_file,
        availability_factor=1.0,
    )
    snapshots = loader.load()
    assert len(snapshots) == 24
    results = NassemEngine().run(snapshots)
    assert len(results) == 24
    for step in results:
        s = step.settlement
        assert s.total_invoiced_ngn == pytest.approx(s.total_remitted_ngn + s.total_shortfall_ngn)
