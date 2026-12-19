"""Canonical NESI entity normalization and MYTO/SERC reference defaults (Track B).

Standardizes the naming variants seen across NISO NHR spreadsheets (`P/H`, `Yola `,
`Kaduna`), NISO technical load tables (`KAD EDC`, `IBAD EDC`, `PH EDC`, `KEDCO`),
PSS/E fixed-width bus strings (`BENIN 3      330.00` -> `BENIN 3 330.00`),
and NERC regulatory reports (`KAEDCO`, `KEDCO`, `IKEDC`, `APLE`).
"""

from __future__ import annotations

from dataclasses import dataclass

from nassem.models.market import FeederBandProfile, FuelType, TariffBand

# Maps normalized uppercase tokens -> canonical NESI DisCo ID
DISCO_ALIASES: dict[str, str] = {
    "ABUJA": "AEDC",
    "ABUJA EDC": "AEDC",
    "ABUJA DISCO": "AEDC",
    "AEDC": "AEDC",
    "BENIN": "BEDC",
    "BENIN EDC": "BEDC",
    "BENIN DISCO": "BEDC",
    "BEDC": "BEDC",
    "EKO": "EKEDC",
    "EKO EDC": "EKEDC",
    "EKO DISCO": "EKEDC",
    "EKEDC": "EKEDC",
    "ENUGU": "EEDC",
    "ENUGU EDC": "EEDC",
    "ENUGU DISCO": "EEDC",
    "EEDC": "EEDC",
    "IBADAN": "IBEDC",
    "IBAD EDC": "IBEDC",
    "IBADAN EDC": "IBEDC",
    "IBADAN DISCO": "IBEDC",
    "IBEDC": "IBEDC",
    "IKEJA": "IKEDC",
    "IKEJA EDC": "IKEDC",
    "IKEJA DISCO": "IKEDC",
    "IKEDC": "IKEDC",
    "JOS": "JEDC",
    "JOS EDC": "JEDC",
    "JOS DISCO": "JEDC",
    "JED": "JEDC",
    "JEDC": "JEDC",
    "KADUNA": "KAEDCO",
    "KAD EDC": "KAEDCO",
    "KADUNA EDC": "KAEDCO",
    "KADUNA DISCO": "KAEDCO",
    "KAEDCO": "KAEDCO",
    "KANO": "KEDCO",
    "KANO EDC": "KEDCO",
    "KANO DISCO": "KEDCO",
    "KEDCO": "KEDCO",
    "P/H": "PHED",
    "PH": "PHED",
    "PH EDC": "PHED",
    "PH DISCO": "PHED",
    "P/H DISCO": "PHED",
    "PORT HARCOURT": "PHED",
    "PORTHARCOURT": "PHED",
    "PHED": "PHED",
    "YOLA": "YEDC",
    "YOLA EDC": "YEDC",
    "YOLA DISCO": "YEDC",
    "YEDC": "YEDC",
    "APLE": "APLE",
    "ABA": "APLE",
    "ABA POWER": "APLE",
}


def normalize_disco_id(raw_label: str) -> str | None:
    """Return canonical NESI DisCo ID (e.g. 'KAEDCO', 'IKEDC', 'APLE') or None."""
    cleaned = " ".join(raw_label.strip().upper().split())
    return DISCO_ALIASES.get(cleaned)


def normalize_bus_id(raw_bus: str) -> str:
    """Return canonical single-spaced uppercase ML4PS bus ID (strips PSS/E padding)."""
    return " ".join(raw_bus.strip().upper().split())


@dataclass(frozen=True)
class DisCoDefaults:
    """Default metadata and illustrative MYTO/SERC feeder profile for a Nigerian DisCo."""

    disco_id: str
    name: str
    default_bus_id: str
    zone: str
    serc_jurisdiction: str | None
    feeder_bands: tuple[FeederBandProfile, ...]


def _bands(
    shares: tuple[float, float, float],
    atcc: tuple[float, float, float],
    tariffs: tuple[float, float, float] = (209500.0, 68000.0, 56000.0),
    cost_reflective: float = 125000.0,
) -> tuple[FeederBandProfile, ...]:
    """Build compact Band A/B/C MYTO profiles with optional PCAF benchmark."""
    return (
        FeederBandProfile(
            band=TariffBand.A,
            demand_share=shares[0],
            tariff_ngn_per_mwh=tariffs[0],
            atcc_loss_rate=atcc[0],
            cost_reflective_tariff_ngn_per_mwh=tariffs[0],
        ),
        FeederBandProfile(
            band=TariffBand.B,
            demand_share=shares[1],
            tariff_ngn_per_mwh=tariffs[1],
            atcc_loss_rate=atcc[1],
            cost_reflective_tariff_ngn_per_mwh=cost_reflective,
        ),
        FeederBandProfile(
            band=TariffBand.C,
            demand_share=shares[2],
            tariff_ngn_per_mwh=tariffs[2],
            atcc_loss_rate=atcc[2],
            cost_reflective_tariff_ngn_per_mwh=cost_reflective,
        ),
    )


# Illustrative 2026 NERC MYTO defaults (overridable via custom tariff schedules)
DEFAULT_DISCO_PROFILES: dict[str, DisCoDefaults] = {
    "AEDC": DisCoDefaults(
        "AEDC", "Abuja Electric", normalize_bus_id("KATAMPE 3 330.00"), "NORTH_CENTRAL", None,
        _bands((0.45, 0.30, 0.25), (0.20, 0.34, 0.44)),
    ),
    "BEDC": DisCoDefaults(
        "BEDC", "Benin Electric", normalize_bus_id("BENIN 3 330.00"), "SOUTH_SOUTH", "ESERC",
        _bands((0.35, 0.35, 0.30), (0.26, 0.40, 0.50)),
    ),
    "EKEDC": DisCoDefaults(
        "EKEDC", "Eko Electric", normalize_bus_id("AJA 3 330.00"), "SOUTH_WEST", "LASERC",
        _bands((0.55, 0.25, 0.20), (0.14, 0.24, 0.32)),
    ),
    "EEDC": DisCoDefaults(
        "EEDC", "Enugu Electric", normalize_bus_id("NEW HAVEN 3 330.00"), "SOUTH_EAST", "EERC",
        _bands((0.35, 0.35, 0.30), (0.24, 0.38, 0.48)),
    ),
    "IBEDC": DisCoDefaults(
        "IBEDC", "Ibadan Electric", normalize_bus_id("AYEDE 3 330.00"), "SOUTH_WEST", "OYERC",
        _bands((0.40, 0.30, 0.30), (0.22, 0.35, 0.45)),
    ),
    "IKEDC": DisCoDefaults(
        "IKEDC", "Ikeja Electric", normalize_bus_id("IKEJA W 3 330.00"), "SOUTH_WEST", "LASERC",
        _bands((0.55, 0.25, 0.20), (0.14, 0.26, 0.35)),
    ),
    "JEDC": DisCoDefaults(
        "JEDC", "Jos Electric", normalize_bus_id("JOS 3 330.00"), "NORTH_CENTRAL", None,
        _bands((0.25, 0.35, 0.40), (0.38, 0.52, 0.65)),
    ),
    "KAEDCO": DisCoDefaults(
        "KAEDCO", "Kaduna Electric", normalize_bus_id("KADUNA 3 330.00"), "NORTH_WEST", None,
        _bands((0.20, 0.30, 0.50), (0.45, 0.65, 0.78)),
    ),
    "KEDCO": DisCoDefaults(
        "KEDCO", "Kano Electric", normalize_bus_id("KANO 3 330.00"), "NORTH_WEST", None,
        _bands((0.28, 0.32, 0.40), (0.35, 0.50, 0.62)),
    ),
    "PHED": DisCoDefaults(
        "PHED", "Port Harcourt Electric", normalize_bus_id("AFAM 3 330.00"), "SOUTH_SOUTH", None,
        _bands((0.35, 0.35, 0.30), (0.28, 0.42, 0.52)),
    ),
    "YEDC": DisCoDefaults(
        "YEDC", "Yola Electric", normalize_bus_id("YOLA 3 330.00"), "NORTH_EAST", None,
        _bands((0.20, 0.30, 0.50), (0.42, 0.58, 0.70)),
    ),
    "APLE": DisCoDefaults(
        "APLE", "Aba Power Limited Electric", normalize_bus_id("ALAOJI 3 330.00"),
        "SOUTH_EAST", "ASERA",
        _bands((0.50, 0.30, 0.20), (0.18, 0.28, 0.36)),
    ),
}


# Canonical ML4PS bus & NISO region for the 34 plants in the July 2026 workbook
PLANT_GRID_DEFAULTS: dict[str, tuple[str, str]] = {
    plant: (normalize_bus_id(bus), zone)
    for plant, (bus, zone) in {
        "AFAM VI (SHELL)": ("AFAM 3 330.00", "SOUTH_SOUTH"),
        "ALAOJI NIPP": ("ALAOJI 3 330.00", "SOUTH_EAST"),
        "AZURA": ("BENIN 3 330.00", "SOUTH_SOUTH"),
        "DADINKOWA": ("GOMBE 3 330.00", "NORTH_EAST"),
        "DELTA": ("DELTA 3 330.00", "SOUTH_SOUTH"),
        "EGBIN": ("EGBIN 3 330.00", "SOUTH_WEST"),
        "FIPL (OMOKU)": ("OMOKU 1 132.00", "SOUTH_SOUTH"),
        "GBARAIN NIPP": ("YENAGOA 1 132.00", "SOUTH_SOUTH"),
        "GEOMETRIC POWER": ("ALAOJI 3 330.00", "SOUTH_EAST"),
        "GEREGU": ("GEREGU 3 330.00", "NORTH_CENTRAL"),
        "GEREGU NIPP": ("GEREGU 3 330.00", "NORTH_CENTRAL"),
        "IBOM POWER": ("IKOT EKPENE3 330.00", "SOUTH_SOUTH"),
        "IHOVBOR": ("BENIN 3 330.00", "SOUTH_SOUTH"),
        "JEBBA": ("JEBBA G.S.3 330.00", "NORTH_CENTRAL"),
        "KAINJI": ("KAINJI 3 330.00", "NORTH_CENTRAL"),
        "KASHIMBILLA": ("JALINGO 1 132.00", "NORTH_EAST"),
        "MEPP": ("MAIDUGURI 3 330.00", "NORTH_EAST"),
        "ODUKPANI NIPP": ("ODUKPANI 3 330.00", "SOUTH_SOUTH"),
        "OKPAI": ("ONITSHA 3 330.00", "SOUTH_SOUTH"),
        "OLORUNSOGO": ("OLORUNSOGO3 330.00", "SOUTH_WEST"),
        "OLORUNSOGO NIPP": ("OLORUNSOGO3 330.00", "SOUTH_WEST"),
        "OMOTOSHO": ("OMOTOSHO3 330.00", "SOUTH_WEST"),
        "OMOTOSHO NIPP": ("OMOTOSHO3 330.00", "SOUTH_WEST"),
        "PARAS": ("SHAGAMU 1 132.00", "SOUTH_WEST"),
        "RIVERS IPP": ("AFAM 3 330.00", "SOUTH_SOUTH"),
        "SAPELE": ("SAPELE 3 330.00", "SOUTH_SOUTH"),
        "SAPELE NIPP": ("SAPELE 3 330.00", "SOUTH_SOUTH"),
        "SHIRORO": ("SHIRORO 3 330.00", "NORTH_CENTRAL"),
        "TAOPEX": ("EGBIN 1 132.00", "SOUTH_WEST"),
        "TRANS-AMADI": ("PT HARCO 1 132.00", "SOUTH_SOUTH"),
        "TRANSAFAM (AFAM 3 FAST POWER)": ("AFAM 3 330.00", "SOUTH_SOUTH"),
        "TRANSAFAM (AFAM 4)": ("AFAM 3 330.00", "SOUTH_SOUTH"),
        "TRANSAFAM (AFAM 5)": ("AFAM 3 330.00", "SOUTH_SOUTH"),
        "ZUNGERU": ("SHIRORO 3 330.00", "NORTH_CENTRAL"),
    }.items()
}

# Illustrative baseline SRMC & GSA thresholds (NGN/MWh) by turbine technology
TURBINE_COST_DEFAULTS: dict[str, tuple[FuelType, float, float | None]] = {
    "HYDRO": (FuelType.HYDRO, 32000.0, None),
    "GAS/STEAM": (FuelType.GAS, 74000.0, 62000.0),  # CCGT (e.g. Okpai)
    "GAS": (FuelType.GAS, 82000.0, 66000.0),  # OCGT / IPP gas
    "STEAM": (FuelType.GAS, 92000.0, 70000.0),  # Gas-fired steam thermal (Egbin, Sapele)
}
