"""Result persistence adapters: JSON, offline DuckDB/Parquet, and cloud Supabase (Track B)."""

from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from nassem.engine import StepResult
from nassem.storage.serializer import NormalizedRunTables, serialize_steps


class ResultStore(ABC):
    """Interface for exporting NASSEM simulation runs."""

    @abstractmethod
    def save_run(self, run_id: str, payload: dict[str, Any]) -> Path | str:
        """Persist a generic JSON-serializable run payload."""

    @abstractmethod
    def save_steps(
        self,
        run_id: str,
        steps: list[StepResult],
        *,
        workspace_id: str | None = None,
        owner_id: str | None = None,
        scenario_name: str = "",
        pricing_regime: str = "uniform",
        metadata: dict[str, Any] | None = None,
    ) -> Path | str:
        """Persist structured `StepResult` outputs from `NassemEngine.run()`."""


class JsonResultStore(ResultStore):
    """Simple zero-dependency JSON file store for local smoke runs."""

    def __init__(self, output_dir: str | Path = "outputs") -> None:
        self.output_dir = Path(output_dir)

    def save_run(self, run_id: str, payload: dict[str, Any]) -> Path:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.output_dir / f"{run_id}.json"
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return out_path

    def save_steps(
        self,
        run_id: str,
        steps: list[StepResult],
        *,
        workspace_id: str | None = None,
        owner_id: str | None = None,
        scenario_name: str = "",
        pricing_regime: str = "uniform",
        metadata: dict[str, Any] | None = None,
    ) -> Path:
        tables = serialize_steps(
            run_id,
            steps,
            workspace_id=workspace_id,
            owner_id=owner_id,
            scenario_name=scenario_name,
            pricing_regime=pricing_regime,
            metadata=metadata,
        )
        return self.save_run(
            run_id,
            {
                "run_summary": tables.run_summary,
                "dispatches": tables.dispatches,
                "disco_settlements": tables.disco_settlements,
                "genco_settlements": tables.genco_settlements,
            },
        )


_DUCKDB_DDL = """
CREATE TABLE IF NOT EXISTS nassem_runs (
    run_id VARCHAR PRIMARY KEY,
    workspace_id VARCHAR,
    owner_id VARCHAR,
    scenario_name VARCHAR,
    pricing_regime VARCHAR,
    intervals_count INTEGER,
    total_demand_mwh DOUBLE,
    total_dispatched_mwh DOUBLE,
    total_unserved_mwh DOUBLE,
    total_invoiced_ngn DOUBLE,
    total_collected_ngn DOUBLE,
    total_remitted_ngn DOUBLE,
    total_shortfall_ngn DOUBLE,
    total_mo_fees_ngn DOUBLE,
    total_tariff_subsidy_ngn DOUBLE,
    metadata_json VARCHAR,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS nassem_dispatches (
    run_id VARCHAR,
    timestep VARCHAR,
    unit_id VARCHAR,
    tier VARCHAR,
    buyer_id VARCHAR,
    dispatched_mw DOUBLE,
    price_ngn_per_mwh DOUBLE
);

CREATE TABLE IF NOT EXISTS nassem_disco_settlements (
    run_id VARCHAR,
    timestep VARCHAR,
    disco_id VARCHAR,
    energy_delivered_mwh DOUBLE,
    billed_revenue_ngn DOUBLE,
    collected_revenue_ngn DOUBLE,
    effective_atcc_loss_rate DOUBLE,
    paid_bilateral_ngn DOUBLE,
    paid_nbet_ngn DOUBLE,
    paid_market_fees_ngn DOUBLE,
    paid_spot_pool_ngn DOUBLE,
    disco_retained_margin_ngn DOUBLE,
    market_shortfall_ngn DOUBLE,
    tariff_subsidy_ngn DOUBLE
);

CREATE TABLE IF NOT EXISTS nassem_genco_settlements (
    run_id VARCHAR,
    timestep VARCHAR,
    unit_id VARCHAR,
    energy_sold_mwh DOUBLE,
    invoiced_ngn DOUBLE,
    realized_cash_ngn DOUBLE,
    remittance_ratio DOUBLE
);
"""


class DuckDBResultStore(ResultStore):
    """Offline DuckDB + Parquet analytics store for local NESI simulations."""

    def __init__(self, db_path: str | Path = "outputs/nassem.duckdb") -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> Any:
        try:
            import duckdb
        except ImportError as exc:
            raise RuntimeError(
                "duckdb is required for DuckDBResultStore. "
                "Install it with `pip install duckdb` or `pip install -e '.[storage]'`."
            ) from exc

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = duckdb.connect(str(self.db_path))
        conn.execute(_DUCKDB_DDL)
        return conn

    def save_run(self, run_id: str, payload: dict[str, Any]) -> Path:
        conn = self._connect()
        try:
            conn.execute("BEGIN TRANSACTION")
            conn.execute("DELETE FROM nassem_runs WHERE run_id = ?", [run_id])
            conn.execute(
                """
                INSERT INTO nassem_runs (
                    run_id, scenario_name, pricing_regime, intervals_count,
                    total_demand_mwh, total_dispatched_mwh, total_unserved_mwh,
                    total_invoiced_ngn, total_collected_ngn, total_remitted_ngn,
                    total_shortfall_ngn, total_mo_fees_ngn, total_tariff_subsidy_ngn,
                    metadata_json
                ) VALUES (?, '', 'uniform', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, ?)
                """,
                [run_id, json.dumps(payload)],
            )
            conn.execute("COMMIT")
        finally:
            conn.close()
        return self.db_path

    def save_steps(
        self,
        run_id: str,
        steps: list[StepResult],
        *,
        workspace_id: str | None = None,
        owner_id: str | None = None,
        scenario_name: str = "",
        pricing_regime: str = "uniform",
        metadata: dict[str, Any] | None = None,
    ) -> Path:
        tables = serialize_steps(
            run_id,
            steps,
            workspace_id=workspace_id,
            owner_id=owner_id,
            scenario_name=scenario_name,
            pricing_regime=pricing_regime,
            metadata=metadata,
        )
        self._write_tables(tables)
        return self.db_path

    def _write_tables(self, tables: NormalizedRunTables) -> None:
        run_id = tables.run_summary["run_id"]
        s = tables.run_summary
        conn = self._connect()
        try:
            conn.execute("BEGIN TRANSACTION")
            for tbl in (
                "nassem_dispatches",
                "nassem_disco_settlements",
                "nassem_genco_settlements",
                "nassem_runs",
            ):
                conn.execute(f"DELETE FROM {tbl} WHERE run_id = ?", [run_id])

            conn.execute(
                """
                INSERT INTO nassem_runs (
                    run_id, workspace_id, owner_id, scenario_name, pricing_regime,
                    intervals_count, total_demand_mwh, total_dispatched_mwh, total_unserved_mwh,
                    total_invoiced_ngn, total_collected_ngn, total_remitted_ngn,
                    total_shortfall_ngn, total_mo_fees_ngn, total_tariff_subsidy_ngn,
                    metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    s["run_id"],
                    s["workspace_id"],
                    s["owner_id"],
                    s["scenario_name"],
                    s["pricing_regime"],
                    s["intervals_count"],
                    s["total_demand_mwh"],
                    s["total_dispatched_mwh"],
                    s["total_unserved_mwh"],
                    s["total_invoiced_ngn"],
                    s["total_collected_ngn"],
                    s["total_remitted_ngn"],
                    s["total_shortfall_ngn"],
                    s["total_mo_fees_ngn"],
                    s["total_tariff_subsidy_ngn"],
                    json.dumps(s["metadata"]),
                ],
            )

            if tables.dispatches:
                conn.executemany(
                    """
                    INSERT INTO nassem_dispatches (
                        run_id, timestep, unit_id, tier, buyer_id,
                        dispatched_mw, price_ngn_per_mwh
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            r["run_id"],
                            r["timestep"],
                            r["unit_id"],
                            r["tier"],
                            r["buyer_id"],
                            r["dispatched_mw"],
                            r["price_ngn_per_mwh"],
                        )
                        for r in tables.dispatches
                    ],
                )

            if tables.disco_settlements:
                conn.executemany(
                    """
                    INSERT INTO nassem_disco_settlements (
                        run_id, timestep, disco_id, energy_delivered_mwh,
                        billed_revenue_ngn, collected_revenue_ngn, effective_atcc_loss_rate,
                        paid_bilateral_ngn, paid_nbet_ngn, paid_market_fees_ngn,
                        paid_spot_pool_ngn, disco_retained_margin_ngn,
                        market_shortfall_ngn, tariff_subsidy_ngn
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            r["run_id"],
                            r["timestep"],
                            r["disco_id"],
                            r["energy_delivered_mwh"],
                            r["billed_revenue_ngn"],
                            r["collected_revenue_ngn"],
                            r["effective_atcc_loss_rate"],
                            r["paid_bilateral_ngn"],
                            r["paid_nbet_ngn"],
                            r["paid_market_fees_ngn"],
                            r["paid_spot_pool_ngn"],
                            r["disco_retained_margin_ngn"],
                            r["market_shortfall_ngn"],
                            r["tariff_subsidy_ngn"],
                        )
                        for r in tables.disco_settlements
                    ],
                )

            if tables.genco_settlements:
                conn.executemany(
                    """
                    INSERT INTO nassem_genco_settlements (
                        run_id, timestep, unit_id, energy_sold_mwh,
                        invoiced_ngn, realized_cash_ngn, remittance_ratio
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            r["run_id"],
                            r["timestep"],
                            r["unit_id"],
                            r["energy_sold_mwh"],
                            r["invoiced_ngn"],
                            r["realized_cash_ngn"],
                            r["remittance_ratio"],
                        )
                        for r in tables.genco_settlements
                    ],
                )

            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def export_parquet(self, run_id: str, output_dir: str | Path) -> dict[str, Path]:
        """Export one run's 4 normalized tables to Parquet files using DuckDB natively."""
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        exported: dict[str, Path] = {}
        try:
            for tbl in (
                "nassem_runs",
                "nassem_dispatches",
                "nassem_disco_settlements",
                "nassem_genco_settlements",
            ):
                dest = out_dir / f"{run_id}_{tbl}.parquet"
                # Escape single quotes in file path and run_id safely
                safe_run = run_id.replace("'", "''")
                safe_dest = str(dest.resolve()).replace("'", "''")
                conn.execute(
                    f"COPY (SELECT * FROM {tbl} WHERE run_id = '{safe_run}') "
                    f"TO '{safe_dest}' (FORMAT PARQUET)"
                )
                exported[tbl] = dest
        finally:
            conn.close()
        return exported

    def get_run_summary(self, run_id: str) -> dict[str, Any] | None:
        """Fetch the summary metrics for one stored `run_id`."""
        conn = self._connect()
        try:
            cur = conn.execute("SELECT * FROM nassem_runs WHERE run_id = ?", [run_id])
            row = cur.fetchone()
            if row is None:
                return None
            cols = [desc[0] for desc in cur.description]
            return dict(zip(cols, row, strict=True))
        finally:
            conn.close()

    def list_runs(
        self,
        *,
        workspace_id: str | None = None,
        owner_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List stored simulation runs ordered newest first."""
        conn = self._connect()
        try:
            clauses: list[str] = []
            params: list[Any] = []
            if workspace_id is not None:
                clauses.append("workspace_id = ?")
                params.append(workspace_id)
            if owner_id is not None:
                clauses.append("owner_id = ?")
                params.append(owner_id)
            where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
            params.append(max(1, limit))
            cur = conn.execute(
                "SELECT run_id, workspace_id, owner_id, scenario_name, intervals_count, "
                "total_demand_mwh, total_invoiced_ngn, total_remitted_ngn, "
                f"total_shortfall_ngn, created_at FROM nassem_runs {where}"
                "ORDER BY created_at DESC LIMIT ?",
                params,
            )
            cols = [desc[0] for desc in cur.description]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]
        finally:
            conn.close()


class SupabaseResultStore(ResultStore):
    """Cloud PostgreSQL adapter talking to Supabase PostgREST via lightweight `httpx`.

    Expects tables created by `supabase/migrations/20261218000001_nassem_core_schema.sql`.
    Reads `SUPABASE_URL` and `SUPABASE_KEY` from environment variables if not passed.
    """

    def __init__(
        self,
        url: str | None = None,
        api_key: str | None = None,
        *,
        batch_size: int = 500,
        timeout: float = 30.0,
        client: Any | None = None,
    ) -> None:
        self.url = (url or os.getenv("SUPABASE_URL", "")).rstrip("/")
        self.api_key = api_key or os.getenv("SUPABASE_KEY", "")
        if not self.url or not self.api_key:
            raise ValueError(
                "SupabaseResultStore requires `url` and `api_key` "
                "(or SUPABASE_URL and SUPABASE_KEY environment variables)."
            )
        self.batch_size = max(1, batch_size)
        self.timeout = timeout
        self._external_client = client

    def _headers(self, *, prefer: str | None = None) -> dict[str, str]:
        headers = {
            "apikey": self.api_key,
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if prefer:
            headers["Prefer"] = prefer
        return headers

    def _get_client(self) -> tuple[Any, bool]:
        if self._external_client is not None:
            return self._external_client, False
        try:
            import httpx
        except ImportError as exc:
            raise RuntimeError(
                "httpx is required for SupabaseResultStore. "
                "Install it with `pip install httpx` or `pip install -e '.[api]'`."
            ) from exc
        return httpx.Client(timeout=self.timeout), True

    def _post_chunks(self, client: Any, table: str, rows: list[dict[str, Any]]) -> None:
        endpoint = f"{self.url}/rest/v1/{table}"
        for start in range(0, len(rows), self.batch_size):
            chunk = rows[start : start + self.batch_size]
            resp = client.post(
                endpoint,
                headers=self._headers(prefer="return=minimal"),
                json=chunk,
            )
            resp.raise_for_status()

    def save_run(self, run_id: str, payload: dict[str, Any]) -> str:
        client, should_close = self._get_client()
        try:
            row = {
                "run_id": run_id,
                "metadata": payload,
            }
            resp = client.post(
                f"{self.url}/rest/v1/nassem_runs?on_conflict=run_id",
                headers=self._headers(prefer="resolution=merge-duplicates,return=minimal"),
                json=[row],
            )
            resp.raise_for_status()
        finally:
            if should_close:
                client.close()
        return run_id

    def save_steps(
        self,
        run_id: str,
        steps: list[StepResult],
        *,
        workspace_id: str | None = None,
        owner_id: str | None = None,
        scenario_name: str = "",
        pricing_regime: str = "uniform",
        metadata: dict[str, Any] | None = None,
    ) -> str:
        tables = serialize_steps(
            run_id,
            steps,
            workspace_id=workspace_id,
            owner_id=owner_id,
            scenario_name=scenario_name,
            pricing_regime=pricing_regime,
            metadata=metadata,
        )
        client, should_close = self._get_client()
        try:
            # Upsert parent run header, then clear & batch-insert child rows for idempotency
            resp = client.post(
                f"{self.url}/rest/v1/nassem_runs?on_conflict=run_id",
                headers=self._headers(prefer="resolution=merge-duplicates,return=minimal"),
                json=[tables.run_summary],
            )
            resp.raise_for_status()

            for child_table in (
                "nassem_dispatches",
                "nassem_disco_settlements",
                "nassem_genco_settlements",
            ):
                del_resp = client.delete(
                    f"{self.url}/rest/v1/{child_table}",
                    params={"run_id": f"eq.{run_id}"},
                    headers=self._headers(prefer="return=minimal"),
                )
                del_resp.raise_for_status()

            if tables.dispatches:
                self._post_chunks(client, "nassem_dispatches", tables.dispatches)
            if tables.disco_settlements:
                self._post_chunks(client, "nassem_disco_settlements", tables.disco_settlements)
            if tables.genco_settlements:
                self._post_chunks(client, "nassem_genco_settlements", tables.genco_settlements)
        finally:
            if should_close:
                client.close()
        return run_id

    def get_run_summary(self, run_id: str) -> dict[str, Any] | None:
        """Fetch one `nassem_runs` summary row from Supabase PostgREST."""
        client, should_close = self._get_client()
        try:
            resp = client.get(
                f"{self.url}/rest/v1/nassem_runs",
                params={"run_id": f"eq.{run_id}", "select": "*"},
                headers=self._headers(),
            )
            resp.raise_for_status()
            rows = resp.json()
            return rows[0] if rows else None
        finally:
            if should_close:
                client.close()

    def list_runs(
        self,
        *,
        workspace_id: str | None = None,
        owner_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List stored `nassem_runs` rows from Supabase PostgREST ordered newest first."""
        client, should_close = self._get_client()
        try:
            params: dict[str, str] = {
                "select": (
                    "run_id,workspace_id,owner_id,scenario_name,intervals_count,"
                    "total_demand_mwh,total_invoiced_ngn,total_remitted_ngn,"
                    "total_shortfall_ngn,created_at"
                ),
                "order": "created_at.desc",
                "limit": str(max(1, limit)),
            }
            if workspace_id is not None:
                params["workspace_id"] = f"eq.{workspace_id}"
            if owner_id is not None:
                params["owner_id"] = f"eq.{owner_id}"

            resp = client.get(
                f"{self.url}/rest/v1/nassem_runs",
                params=params,
                headers=self._headers(),
            )
            resp.raise_for_status()
            return list(resp.json())
        finally:
            if should_close:
                client.close()
