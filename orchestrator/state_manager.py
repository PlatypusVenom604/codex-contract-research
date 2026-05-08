"""DuckDB-backed state manager for pipeline checkpoint/resume."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from loguru import logger

try:
    import duckdb
    DUCKDB_AVAILABLE = True
except ImportError:
    DUCKDB_AVAILABLE = False
    logger.warning("duckdb not installed; state persistence disabled")


class StateManager:
    """Manages pipeline state and checkpoints using DuckDB.

    Provides:
    - Award record persistence
    - Pipeline run logging
    - Stage checkpoint storage for resume
    - Validation issue persistence

    Args:
        db_path: Path to DuckDB database file.
    """

    def __init__(self, db_path: str = "db/research.duckdb") -> None:
        self.db_path = db_path
        self._conn: Any = None
        if DUCKDB_AVAILABLE:
            self._init_db()

    def _init_db(self) -> None:
        """Initialize DuckDB connection and create schema."""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        try:
            # DuckDB supports one writer; use read_only=True for concurrent readers
            self._conn = duckdb.connect(self.db_path)
            schema_path = Path(__file__).parent.parent / "db" / "schema.sql"
            if schema_path.exists():
                self._conn.execute(schema_path.read_text())
                logger.info(f"StateManager: initialized DuckDB at {self.db_path}")
        except Exception as exc:
            logger.error(f"StateManager: DB init failed: {exc}")
            self._conn = None

    def save_awards(self, awards: list[dict[str, Any]]) -> int:
        """Persist award records to DuckDB.

        Args:
            awards: List of award record dicts.

        Returns:
            Number of records successfully saved.
        """
        if not self._conn:
            return 0

        saved = 0
        for award in awards:
            try:
                award_id = award.get("Award ID") or award.get("award_id", "")
                if not award_id:
                    continue
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO awards (
                        award_id, recipient_name, recipient_uei, award_amount,
                        description, awarding_agency, awarding_sub_agency,
                        start_date, end_date, naics_code, naics_description,
                        psc_code, recipient_id, raw_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        award_id,
                        award.get("Recipient Name") or award.get("recipient_name"),
                        award.get("Recipient UEI") or award.get("recipient_uei"),
                        float(award.get("Award Amount") or 0),
                        award.get("Description") or award.get("description"),
                        award.get("Awarding Agency") or award.get("awarding_agency"),
                        award.get("Awarding Sub Agency") or award.get("awarding_sub_agency"),
                        award.get("Start Date") or award.get("start_date"),
                        award.get("End Date") or award.get("end_date"),
                        str(award.get("NAICS Code") or award.get("naics_code") or ""),
                        award.get("naics_description"),
                        award.get("PSC Code") or award.get("psc_code"),
                        award.get("recipient_id"),
                        json.dumps(award),
                    ],
                )
                saved += 1
            except Exception as exc:
                logger.debug(f"StateManager: could not save award {award.get('Award ID')}: {exc}")

        logger.info(f"StateManager: saved {saved}/{len(awards)} awards to DB")
        return saved

    def log_pipeline_run(
        self,
        run_id: str,
        stage: str,
        agent_name: str,
        status: str,
        input_size: int,
        output_size: int,
        duration_ms: int,
        error_message: str | None = None,
    ) -> None:
        """Log a pipeline stage execution to the DB.

        Args:
            run_id: Pipeline run identifier.
            stage: Stage name (ingest, resolve, etc.).
            agent_name: Agent that ran.
            status: 'success', 'error', 'skipped'.
            input_size: Input record count.
            output_size: Output record count.
            duration_ms: Wall-clock duration.
            error_message: Error string if failed.
        """
        if not self._conn:
            return

        try:
            now = datetime.utcnow().isoformat()
            self._conn.execute(
                """
                INSERT OR REPLACE INTO pipeline_runs
                (run_id, stage, agent_name, status, error_message,
                 input_size, output_size, duration_ms, started_at, completed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    f"{run_id}_{agent_name}",
                    stage,
                    agent_name,
                    status,
                    error_message,
                    input_size,
                    output_size,
                    duration_ms,
                    now,
                    now,
                ],
            )
        except Exception as exc:
            logger.debug(f"StateManager: could not log run: {exc}")

    def save_validations(self, validations: list[dict[str, Any]]) -> None:
        """Persist validation issues to DB.

        Args:
            validations: Validation issue dicts.
        """
        if not self._conn:
            return

        for val in validations:
            try:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO validations
                    (validation_id, run_id, award_id, validation_type,
                     status, message, severity)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        val.get("validation_id", ""),
                        val.get("run_id", ""),
                        val.get("award_id", ""),
                        val.get("validation_type", ""),
                        val.get("status", ""),
                        val.get("message", ""),
                        val.get("severity", "INFO"),
                    ],
                )
            except Exception:
                pass

    def save_checkpoint(self, run_id: str, stage: str, context_summary: dict[str, Any]) -> None:
        """Save a stage checkpoint for resume capability.

        Args:
            run_id: Pipeline run ID.
            stage: Completed stage name.
            context_summary: Serializable summary of context at this point.
        """
        if not self._conn:
            return

        try:
            checkpoint_key = f"checkpoint_{run_id}_{stage}"
            self._conn.execute(
                """
                INSERT OR REPLACE INTO llm_cache
                (cache_key, prompt_hash, response, model, tokens_used)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    checkpoint_key,
                    checkpoint_key,
                    json.dumps(context_summary),
                    "checkpoint",
                    0,
                ],
            )
            logger.debug(f"StateManager: checkpoint saved for run={run_id} stage={stage}")
        except Exception as exc:
            logger.debug(f"StateManager: checkpoint save failed: {exc}")

    def load_checkpoint(self, run_id: str, stage: str) -> dict[str, Any] | None:
        """Load a stage checkpoint.

        Args:
            run_id: Pipeline run ID.
            stage: Stage name to load.

        Returns:
            Context summary dict or None if no checkpoint found.
        """
        if not self._conn:
            return None

        try:
            result = self._conn.execute(
                "SELECT response FROM llm_cache WHERE cache_key = ?",
                [f"checkpoint_{run_id}_{stage}"],
            ).fetchone()
            if result:
                return json.loads(result[0])
        except Exception:
            pass
        return None

    def close(self) -> None:
        """Close the database connection."""
        if self._conn:
            self._conn.close()
            self._conn = None
