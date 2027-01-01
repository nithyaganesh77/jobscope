"""SQLite HTTP response cache with TTL support."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.storage.db import Database


@dataclass
class CachedResponse:
    url: str
    status_code: int
    content_type: str
    body: str
    fetched_at: datetime


def url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


class HttpCache:
    """URL-hashed response cache backed by SQLite."""

    def __init__(self, db: Database, default_ttl_hours: int = 24):
        self.db = db
        self.default_ttl_hours = default_ttl_hours

    def get(self, key_url: str, ttl_hours: Optional[int] = None) -> Optional[CachedResponse]:
        h = url_hash(key_url)
        with self.db._lock:
            with self.db._connect() as conn:
                row = conn.execute(
                    "SELECT url, final_url, status_code, content_type, body, fetched_at, ttl_hours FROM http_cache WHERE url_hash = ?",
                    (h,),
                ).fetchone()
        if not row:
            return None
        fetched_at = datetime.fromisoformat(row["fetched_at"])
        effective_ttl = ttl_hours if ttl_hours is not None else int(row["ttl_hours"])
        if datetime.now(timezone.utc) - fetched_at > timedelta(hours=effective_ttl):
            return None
        return CachedResponse(
            url=row["final_url"] or row["url"],
            status_code=int(row["status_code"]),
            content_type=row["content_type"] or "",
            body=row["body"],
            fetched_at=fetched_at,
        )

    def set(
        self,
        key_url: str,
        status_code: int,
        body: str,
        content_type: str = "text/html",
        ttl_hours: Optional[int] = None,
        final_url: Optional[str] = None,
    ) -> None:
        h = url_hash(key_url)
        now = datetime.now(timezone.utc).isoformat()
        ttl = ttl_hours if ttl_hours is not None else self.default_ttl_hours
        with self.db._lock:
            with self.db._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO http_cache (url_hash, url, final_url, status_code, content_type, body, fetched_at, ttl_hours)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(url_hash) DO UPDATE SET
                        final_url=excluded.final_url,
                        status_code=excluded.status_code,
                        content_type=excluded.content_type,
                        body=excluded.body,
                        fetched_at=excluded.fetched_at,
                        ttl_hours=excluded.ttl_hours
                    """,
                    (h, key_url, final_url, status_code, content_type, body, now, ttl),
                )
