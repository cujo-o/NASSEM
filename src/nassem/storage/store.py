"""Result persistence adapters (Track B)."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any


class ResultStore(ABC):
    """Interface for exporting simulation outputs."""

    @abstractmethod
    def save_run(self, run_id: str, payload: dict[str, Any]) -> Path | str:
        """Persist a simulation run and return its location or identifier."""


class JsonResultStore(ResultStore):
    """Simple zero-dependency JSON file store for local smoke tests."""

    def __init__(self, output_dir: str | Path = "outputs") -> None:
        self.output_dir = Path(output_dir)

    def save_run(self, run_id: str, payload: dict[str, Any]) -> Path:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.output_dir / f"{run_id}.json"
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return out_path


class DuckDBResultStore(ResultStore):
    """Offline DuckDB / Parquet analytics store for multi-week NESI runs.

    TODO(Track B - Phase 1):
      - Persist dispatches, DisCo escrow statements, and GenCo remittance ratios
        into normalized DuckDB tables and Parquet exports.
      - Add a sibling `SupabaseResultStore` in Phase 3 for ML4PS cloud workspaces.
    """

    def __init__(self, db_path: str | Path = "outputs/nassem.duckdb") -> None:
        self.db_path = Path(db_path)

    def save_run(self, run_id: str, payload: dict[str, Any]) -> Path:
        raise NotImplementedError(
            "DuckDBResultStore is a Phase 1 stub (Track B). "
            "Use JsonResultStore until the DuckDB schema is implemented."
        )
