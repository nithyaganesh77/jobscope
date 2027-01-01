"""SQLite persistence for runs, jobs, site health, site search profiles, and caches."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.models.job import JobRecord
from app.models.search import RunSummary, SiteHealth


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Thread-safe SQLite storage manager for JobScope."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def init_schema(self) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS http_cache (
                        url_hash TEXT PRIMARY KEY,
                        url TEXT NOT NULL,
                        final_url TEXT,
                        status_code INTEGER NOT NULL,
                        content_type TEXT,
                        body TEXT NOT NULL,
                        fetched_at TEXT NOT NULL,
                        ttl_hours INTEGER NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS runs (
                        run_id TEXT PRIMARY KEY,
                        created_at TEXT NOT NULL,
                        status TEXT NOT NULL,
                        summary_json TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS run_jobs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        run_id TEXT NOT NULL,
                        fingerprint TEXT NOT NULL,
                        verdict TEXT NOT NULL,
                        skills_match_percent REAL NOT NULL,
                        record_json TEXT NOT NULL,
                        FOREIGN KEY (run_id) REFERENCES runs(run_id)
                    );

                    CREATE INDEX IF NOT EXISTS idx_run_jobs_run_id ON run_jobs(run_id);

                    CREATE TABLE IF NOT EXISTS seen_jobs (
                        fingerprint TEXT PRIMARY KEY,
                        first_seen_at TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL,
                        company TEXT,
                        job_title TEXT
                    );

                    CREATE TABLE IF NOT EXISTS site_health (
                        site_id INTEGER PRIMARY KEY,
                        site_name TEXT NOT NULL,
                        last_status TEXT NOT NULL,
                        last_run_at TEXT NOT NULL,
                        last_jobs_found INTEGER NOT NULL DEFAULT 0,
                        last_error TEXT
                    );

                    CREATE TABLE IF NOT EXISTS site_profiles (
                        domain TEXT PRIMARY KEY,
                        search_url_template TEXT,
                        detected_lang TEXT,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS translations (
                        cache_key TEXT PRIMARY KEY,
                        lang TEXT NOT NULL,
                        source_terms_json TEXT NOT NULL,
                        translated_terms_json TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    """
                )
                cols = {r["name"] for r in conn.execute("PRAGMA table_info(http_cache)")}
                if "final_url" not in cols:
                    conn.execute("ALTER TABLE http_cache ADD COLUMN final_url TEXT")

    def fail_interrupted_runs(self) -> int:
        """Close runs left as 'running' by a previous process that stopped."""
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute("SELECT summary_json FROM runs WHERE status = 'running'").fetchall()
        for row in rows:
            summary = RunSummary.model_validate_json(row["summary_json"])
            self.save_run(
                summary.model_copy(update={"status": "failed", "error": "JobScope was closed before this search finished."})
            )
        return len(rows)

    def save_run(self, summary: RunSummary) -> None:
        payload = summary.model_dump_json()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO runs (run_id, created_at, status, summary_json)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        status=excluded.status,
                        summary_json=excluded.summary_json
                    """,
                    (summary.run_id, summary.created_at.isoformat(), summary.status, payload),
                )

    def get_run(self, run_id: str) -> Optional[RunSummary]:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute("SELECT summary_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if not row:
            return None
        return RunSummary.model_validate_json(row["summary_json"])

    def list_runs(self, limit: int = 50) -> list[RunSummary]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT summary_json FROM runs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [RunSummary.model_validate_json(r["summary_json"]) for r in rows]

    def save_run_jobs(self, run_id: str, records: list[JobRecord]) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.execute("DELETE FROM run_jobs WHERE run_id = ?", (run_id,))
                for rec in records:
                    conn.execute(
                        """
                        INSERT INTO run_jobs (run_id, fingerprint, verdict, skills_match_percent, record_json)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            rec.fingerprint,
                            rec.eligibility.verdict.value,
                            rec.eligibility.skills_match_percent or 0.0,
                            rec.model_dump_json(),
                        ),
                    )

    def get_run_jobs(self, run_id: str) -> list[JobRecord]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT record_json FROM run_jobs WHERE run_id = ? ORDER BY id ASC",
                    (run_id,),
                ).fetchall()
        return [JobRecord.model_validate_json(r["record_json"]) for r in rows]

    def get_seen_fingerprints(self) -> set[str]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute("SELECT fingerprint FROM seen_jobs").fetchall()
        return {r["fingerprint"] for r in rows}

    def mark_jobs_seen(self, records: list[JobRecord]) -> None:
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                for rec in records:
                    conn.execute(
                        """
                        INSERT INTO seen_jobs (fingerprint, first_seen_at, last_seen_at, company, job_title)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(fingerprint) DO UPDATE SET
                            last_seen_at=excluded.last_seen_at
                        """,
                        (
                            rec.fingerprint,
                            now,
                            now,
                            rec.requirements.company,
                            rec.requirements.job_title,
                        ),
                    )

    def update_site_health(self, health: SiteHealth) -> None:
        if health.site_id is None:
            return
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO site_health (site_id, site_name, last_status, last_run_at, last_jobs_found, last_error)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(site_id) DO UPDATE SET
                        site_name=excluded.site_name,
                        last_status=excluded.last_status,
                        last_run_at=excluded.last_run_at,
                        last_jobs_found=excluded.last_jobs_found,
                        last_error=excluded.last_error
                    """,
                    (health.site_id, health.site_name, health.status, now, health.found, health.error),
                )

    def get_all_site_health(self) -> dict[int, dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute("SELECT * FROM site_health").fetchall()
        return {int(r["site_id"]): dict(r) for r in rows}

    def get_site_profile(self, domain: str) -> Optional[dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute("SELECT * FROM site_profiles WHERE domain = ?", (domain,)).fetchone()
        return dict(row) if row else None

    def upsert_site_profile(
        self,
        domain: str,
        search_url_template: Optional[str] = None,
        detected_lang: Optional[str] = None,
    ) -> None:
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                existing = conn.execute("SELECT * FROM site_profiles WHERE domain = ?", (domain,)).fetchone()
                tpl = search_url_template if search_url_template is not None else (existing["search_url_template"] if existing else None)
                lang = detected_lang if detected_lang is not None else (existing["detected_lang"] if existing else None)
                conn.execute(
                    """
                    INSERT INTO site_profiles (domain, search_url_template, detected_lang, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(domain) DO UPDATE SET
                        search_url_template=excluded.search_url_template,
                        detected_lang=excluded.detected_lang,
                        updated_at=excluded.updated_at
                    """,
                    (domain, tpl, lang, now),
                )

    def get_translation(self, cache_key: str) -> Optional[list[str]]:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT translated_terms_json FROM translations WHERE cache_key = ?",
                    (cache_key,),
                ).fetchone()
        if not row:
            return None
        return json.loads(row["translated_terms_json"])

    def set_translation(self, cache_key: str, lang: str, source_terms: list[str], translated_terms: list[str]) -> None:
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO translations (cache_key, lang, source_terms_json, translated_terms_json, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        translated_terms_json=excluded.translated_terms_json,
                        created_at=excluded.created_at
                    """,
                    (cache_key, lang, json.dumps(source_terms), json.dumps(translated_terms), now),
                )
