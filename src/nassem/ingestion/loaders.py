"""Core loader interface and JSON snapshot loader (Track B)."""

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
