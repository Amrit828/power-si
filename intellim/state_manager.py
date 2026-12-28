from datetime import UTC, datetime

import sqlite3
from pathlib import Path
from typing import Any


from intellim.config import settings


class StateManager:
    def __init__(self, db_path: Path | None = None):
        settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.db_path = str(db_path or settings.DB_PATH)
        self._ensure_tables()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15, check_same_thread=False)
        conn.execute("PRAGMA busy_timeout=15000;")
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_tables(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS saas_metrics (
                    day TEXT, tier TEXT, payload TEXT NOT NULL,
                    PRIMARY KEY(day, tier)
                );
                CREATE TABLE IF NOT EXISTS saas_events (
                    id INTEGER PRIMARY KEY, day TEXT, tier TEXT, kind TEXT,
                    source TEXT, evidence TEXT, UNIQUE(day,tier,kind,source,evidence)
                );
                CREATE TABLE IF NOT EXISTS radar_pages (
                    url TEXT PRIMARY KEY, checked TEXT, digest TEXT, payload TEXT
                );
                CREATE TABLE IF NOT EXISTS feedback (
                    company TEXT, source TEXT, external_id TEXT, published TEXT,
                    url TEXT, snippet TEXT, score REAL, label TEXT,
                    PRIMARY KEY(company,source,external_id)
                );
                CREATE INDEX IF NOT EXISTS feedback_time ON feedback(company,published);
                CREATE TABLE IF NOT EXISTS decision_reviews (
                    id INTEGER PRIMARY KEY, workspace TEXT NOT NULL, day TEXT NOT NULL,
                    stars INTEGER NOT NULL, body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS saas_models (
                    version TEXT PRIMARY KEY, trained_to TEXT, metadata TEXT, artifacts BLOB
                );
                CREATE TABLE IF NOT EXISTS saas_predictions (
                    day TEXT, version TEXT, p10 REAL, p50 REAL, p90 REAL,
                    PRIMARY KEY(day,version)
                );

                CREATE TABLE IF NOT EXISTS runtime_state (
                    state_key TEXT PRIMARY KEY,
                    state_value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                """
            )

    def get_state(self, key: str, default: Any = None) -> Any:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT state_value FROM runtime_state WHERE state_key = ?",
                (key,),
            ).fetchone()
        return row["state_value"] if row else default

    def set_state(self, key: str, value: Any) -> None:
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO runtime_state (state_key, state_value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(state_key) DO UPDATE SET
                    state_value = excluded.state_value,
                    updated_at = excluded.updated_at
                """,
                (key, str(value), now),
            )
            conn.commit()
