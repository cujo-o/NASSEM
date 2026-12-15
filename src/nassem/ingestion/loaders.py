"""Native NESI data loaders (Track B).

Provides a working JSON loader for toy/test snapshots alongside the stub for
parsing real NISO DisCo Nomination/Allocation/Actual (NHR) Excel workbooks.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path

from nassem.models.market import MarketSnapshot


class MarketDataLoader(ABC):
    """Interface for loading one or more NESI market intervals."""

    @abstractmethod
    def load(self) -> list[MarketSnapshot]:
        """Return ordered market snapshots ready for simulation."""


class JsonSnapshotLoader(MarketDataLoader):
    """Loads a single snapshot or list of snapshots from a JSON file."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load(self) -> list[MarketSnapshot]:
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [MarketSnapshot.model_validate(item) for item in raw]
        return [MarketSnapshot.model_validate(raw)]


class NisoNhrExcelLoader(MarketDataLoader):
    """Parser for daily NISO DisCo NHR workbooks, GenCo logs, and MYTO tariffs.

    TODO(Track B - Phase 1):
      - Read NISO DisCo Nomination / Allocation / Actual sheets using Polars / openpyxl.
      - Merge GenCo hourly availability, gas/FX pricing, and MYTO/SERC Band A-E sheets.
      - Separate cross-border exports (Sakete/CEB, Niamey, Maradi) from domestic DisCo loads.
    """

    def __init__(self, nhr_workbook_path: str | Path) -> None:
        self.nhr_workbook_path = Path(nhr_workbook_path)

    def load(self) -> list[MarketSnapshot]:
        raise NotImplementedError(
            "NisoNhrExcelLoader is a Phase 1 stub (Track B). "
            "Use JsonSnapshotLoader with data/sample/mini_nesi.json for now."
        )
