"""Base adapter interface and registry for official API and RSS job sources."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

import httpx

from app.config import Settings, get_settings
from app.crawler.permission import DomainPolitenessGate, detect_block
from app.models.job import JobListing
from app.storage.cache import HttpCache


@dataclass
class SourceFetchResult:
    listings: list[JobListing] = field(default_factory=list)
    status: str = "ok"
    error: Optional[str] = None
    docs_url: Optional[str] = None


class BaseSource(ABC):
    """Abstract base class for official API / RSS site adapters."""

    site_id: int
    site_name: str
    docs_url: str = ""
    required_env: tuple[str, ...] = ()
    cache_ttl_hours: int = 6

    def missing_env_vars(self, settings: Optional[Settings] = None) -> list[str]:
        cfg = settings or get_settings()
        missing: list[str] = []
        for env_name in self.required_env:
            val = getattr(cfg, env_name, "")
            if not str(val or "").strip():
                missing.append(env_name)
        return missing

    async def fetch(
        self,
        query: str,
        location: str = "",
        countries: Optional[list[str]] = None,
        client: Optional[httpx.AsyncClient] = None,
        gate: Optional[DomainPolitenessGate] = None,
        cache: Optional[HttpCache] = None,
        settings: Optional[Settings] = None,
        max_results: int = 20,
    ) -> SourceFetchResult:
        """Check API keys, run adapter search, and return normalized SourceFetchResult."""
        cfg = settings or get_settings()
        missing = self.missing_env_vars(cfg)
        if missing:
            key_str = ", ".join(missing)
            msg = f"needs API key ({key_str})"
            if self.docs_url:
                msg += f" — signup/docs: {self.docs_url}"
            return SourceFetchResult(
                listings=[],
                status=f"needs API key ({key_str})",
                error=msg,
                docs_url=self.docs_url,
            )

        owns_client = client is None
        http_client = client or httpx.AsyncClient(timeout=cfg.HTTP_TIMEOUT_SECONDS)
        politeness = gate or DomainPolitenessGate(
            global_concurrency=cfg.GLOBAL_CONCURRENCY,
            domain_delay_seconds=cfg.DOMAIN_DELAY_SECONDS,
        )
        try:
            listings = await self._search(
                query=query,
                location=location,
                countries=countries or [],
                client=http_client,
                gate=politeness,
                cache=cache,
                settings=cfg,
                max_results=max_results,
            )
            return SourceFetchResult(listings=listings[:max_results], status="ok", docs_url=self.docs_url)
        except httpx.HTTPStatusError as exc:
            blk = detect_block(exc.response.status_code, exc.response.text, str(exc.request.url))
            return SourceFetchResult(
                listings=[],
                status=blk.status if blk.blocked else f"HTTP {exc.response.status_code}",
                error=str(exc),
                docs_url=self.docs_url,
            )
        except Exception as exc:
            return SourceFetchResult(
                listings=[],
                status="error",
                error=str(exc) or type(exc).__name__,  # timeouts carry no text
                docs_url=self.docs_url,
            )
        finally:
            if owns_client:
                await http_client.aclose()

    @abstractmethod
    async def _search(
        self,
        query: str,
        location: str,
        countries: list[str],
        client: httpx.AsyncClient,
        gate: DomainPolitenessGate,
        cache: Optional[HttpCache],
        settings: Settings,
        max_results: int,
    ) -> list[JobListing]:
        """Execute site-specific API/RSS query and parse into JobListing objects."""

    async def _cached_get(
        self,
        url: str,
        client: httpx.AsyncClient,
        gate: DomainPolitenessGate,
        cache: Optional[HttpCache],
        params: Optional[dict] = None,
        headers: Optional[dict[str, str]] = None,
        auth: Optional[tuple[str, str]] = None,
    ) -> str:
        """Perform a GET with SQLite caching and per-domain politeness."""
        req_url = str(httpx.URL(url, params=params or {}))
        if cache is not None:
            cached = cache.get(req_url, ttl_hours=self.cache_ttl_hours)
            if cached is not None and cached.status_code == 200:
                return cached.body

        req_headers = {"User-Agent": gate.user_agent, **(headers or {})}
        for attempt in range(3):
            try:
                async with gate.global_sem:
                    await gate.wait_turn(req_url)
                    resp = await client.get(req_url, headers=req_headers, auth=auth, follow_redirects=True)
                break
            except httpx.TransportError:  # a dropped connection or timeout: one blip must not lose the whole site
                if attempt == 2:
                    raise
        resp.raise_for_status()
        body = resp.text

        if cache is not None:
            cache.set(
                req_url,
                200,
                body,
                content_type=resp.headers.get("content-type", "application/json"),
                ttl_hours=self.cache_ttl_hours,
            )
        return body
