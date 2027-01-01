"""Multi-site pipeline runner, Paste JD extractor, and SSE progress manager."""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import zip_longest
from typing import Any, AsyncGenerator, Coroutine, Iterable, Optional

import httpx

from app.ats.detect import detect_ats, fetch_ats_jobs
from app.config import Settings, get_settings, load_profile
from app.crawler.generic import crawl_generic_site
from app.crawler.permission import DomainPolitenessGate
from app.llm.base import LLMConfigurationError, LLMProvider, get_llm_provider
from app.models.eligibility import EligibilityResult, Verdict
from app.models.job import JobListing, JobRecord, JobRequirements
from app.models.profile import UserProfile
from app.models.search import ProgressEvent, RunSummary, SearchRequest, SiteHealth
from app.models.site import AccessMode, SiteView
from app.pipeline.clean import clean_html_to_text
from app.pipeline.dedupe import compute_fingerprint, dedupe_records
from app.pipeline.eligibility import evaluate_eligibility
from app.pipeline.employer import is_employer_url
from app.pipeline.extract import extract_requirements
from app.pipeline.fetch import polite_fetch
from app.pipeline.filter import filter_listings, passes_post_extraction_filters
from app.pipeline.follow import follow_to_official_posting
from app.pipeline.scam import detect_scam_flags
from app.pipeline.translate import expand_role_synonyms, get_translated_keywords
from app.registry import build_deep_link, get_preset_site_ids, load_sites
from app.sources import get_source_adapter
from app.storage.cache import HttpCache
from app.storage.db import Database

logger = logging.getLogger("jobscope.runner")

MAX_QUERY_ROLES = 5
MAX_CRAWL_ROLES = 2
MAX_QUERY_PLACES = 3

_VERDICT_ORDER = {
    Verdict.ELIGIBLE: 0,
    Verdict.PARTIALLY_ELIGIBLE: 1,
    Verdict.UNKNOWN: 2,
    Verdict.NOT_ELIGIBLE: 3,
}


async def extract_single_jd(
    text: Optional[str] = None,
    url: Optional[str] = None,
    settings: Optional[Settings] = None,
    llm: Optional[LLMProvider] = None,
    db: Optional[Database] = None,
    cache: Optional[HttpCache] = None,
) -> tuple[JobRequirements, EligibilityResult]:
    """Extract JobRequirements and EligibilityResult from pasted JD text or a single URL."""
    cfg = settings or get_settings()
    provider = llm or get_llm_provider(cfg)
    profile = load_profile(cfg)
    raw_content = (text or "").strip()
    listing: Optional[JobListing] = None
    source_url = (url or "").strip()

    if source_url and not raw_content:
        gate = DomainPolitenessGate(
            user_agent=cfg.USER_AGENT,
            global_concurrency=cfg.GLOBAL_CONCURRENCY,
            domain_delay_seconds=cfg.DOMAIN_DELAY_SECONDS,
        )
        async with httpx.AsyncClient(timeout=cfg.HTTP_TIMEOUT_SECONDS) as client:
            fres = await polite_fetch(
                source_url,
                client,
                gate,
                cache=cache,
                allow_playwright_fallback=True,
            )
        if fres.blocked:
            raise RuntimeError(f"Cannot fetch URL ({fres.blocked.status}): {fres.blocked.reason}. Copy and paste the JD text instead.")
        if fres.error and not fres.body:
            raise RuntimeError(f"Failed to fetch URL: {fres.error}")
        raw_content = fres.body
        on_employer_site = is_employer_url(fres.final_url)
        listing = JobListing(
            title="",
            company="",
            url=fres.final_url,
            apply_url=fres.final_url,
            official_url=fres.final_url if on_employer_site else None,
            verified_on_employer_site=on_employer_site,
            source_site="Direct URL",
            source_url=fres.final_url,
        )

    if not raw_content:
        raise ValueError("Provide either 'text' or 'url' to extract.")

    req = await extract_requirements(raw_content, llm=provider, listing=listing, source_url=source_url)
    caution = detect_scam_flags(req, raw_content)
    elig = await evaluate_eligibility(req, profile, caution_flags=caution, llm=provider)
    return req, elig


@dataclass
class _RunState:
    """What a run has gathered so far, kept so that a stopped run still reports it."""

    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    health: list[SiteHealth] = field(default_factory=list)
    manual_links: list[dict[str, Any]] = field(default_factory=list)
    total_found: int = 0


@dataclass
class _RunContext:
    request: SearchRequest
    profile: UserProfile
    llm: Optional[LLMProvider]
    client: httpx.AsyncClient
    gate: DomainPolitenessGate
    role_terms: list[str]
    places: list[str]


@dataclass
class _SourceResult:
    health: SiteHealth
    listings: list[JobListing] = field(default_factory=list)
    manual_reason: Optional[str] = None


async def _gather(coros: Iterable[Coroutine[Any, Any, None]]) -> None:
    """Run together, and stop the rest if one raises or the run is cancelled."""
    async with asyncio.TaskGroup() as group:
        for coro in coros:
            group.create_task(coro)


def _interleave(groups: list[list[JobListing]]) -> list[JobListing]:
    """Take jobs from each site in turn, so the total limit does not favour the first sites. Drops repeated URLs."""
    out: dict[str, JobListing] = {}
    for row in zip_longest(*groups):
        for job in row:
            if job is not None:
                out.setdefault(job.url, job)
    return list(out.values())


class RunManager:
    """Coordinates async search runs and streams SSE progress events."""

    def __init__(self, db: Database, cache: HttpCache, settings: Optional[Settings] = None):
        self.db = db
        self.cache = cache
        self.settings = settings or get_settings()
        self._events: dict[str, list[ProgressEvent]] = {}
        self._queues: dict[str, list[asyncio.Queue[Optional[ProgressEvent]]]] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    def _emit(self, event: ProgressEvent) -> None:
        self._events.setdefault(event.run_id, []).append(event)
        for q in self._queues.get(event.run_id, []):
            q.put_nowait(event)

    def _close_stream(self, run_id: str) -> None:
        for q in self._queues.get(run_id, []):
            q.put_nowait(None)

    async def subscribe(self, run_id: str) -> AsyncGenerator[str, None]:
        """Yield buffered and live ProgressEvent JSON strings for SSE."""
        if run_id not in self._events:
            return  # finished before this process started, so there is nothing left to stream
        q: asyncio.Queue[Optional[ProgressEvent]] = asyncio.Queue()
        self._queues.setdefault(run_id, []).append(q)
        try:
            for past in list(self._events.get(run_id, [])):
                yield past.model_dump_json()
                if past.stage in ("done", "error"):
                    return
            while True:
                ev = await q.get()
                if ev is None:
                    break
                yield ev.model_dump_json()
                if ev.stage in ("done", "error"):
                    break
        finally:
            if run_id in self._queues and q in self._queues[run_id]:
                self._queues[run_id].remove(q)

    def start_run(self, request: SearchRequest, llm: Optional[LLMProvider] = None) -> str:
        run_id = datetime.now(timezone.utc).strftime("run_%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
        summary = RunSummary(
            run_id=run_id,
            created_at=datetime.now(timezone.utc),
            status="running",
            roles=request.roles,
            preset=request.preset,
            request=request,
        )
        self.db.save_run(summary)
        self._events[run_id] = []
        task = asyncio.create_task(self.execute_run(run_id, request, llm=llm))
        self._tasks[run_id] = task
        return run_id

    async def cancel_run(self, run_id: str) -> bool:
        """Stop a running search. Returns False when it is not running."""
        task = self._tasks.get(run_id)
        if task is None or task.done():
            return False
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return True

    async def shutdown(self) -> None:
        for run_id in list(self._tasks):
            await self.cancel_run(run_id)

    def _finish_early(self, run_id: str, request: SearchRequest, state: _RunState, status: str, message: str) -> RunSummary:
        """Record a run that stopped before the end, and always release anyone watching it."""
        summary = self._summary(run_id, request, state, status=status, error=message)
        try:
            self.db.save_run(summary)
        finally:
            self._emit(ProgressEvent(run_id=run_id, stage="error", message=message))
            self._close_stream(run_id)
        return summary

    @staticmethod
    def _summary(run_id: str, request: SearchRequest, state: _RunState, **extra: Any) -> RunSummary:
        return RunSummary(
            run_id=run_id,
            created_at=state.started_at,
            roles=request.roles,
            preset=request.preset,
            total_found=state.total_found,
            site_health=state.health,
            manual_links=state.manual_links,
            request=request,
            **extra,
        )

    async def execute_run(
        self,
        run_id: str,
        request: SearchRequest,
        llm: Optional[LLMProvider] = None,
    ) -> tuple[RunSummary, list[JobRecord]]:
        """Run a search. Any failure ends the run with a saved status and a final event, never a silent hang."""
        state = _RunState()
        try:
            return await self._execute(run_id, request, state, llm)
        except asyncio.CancelledError:
            return self._finish_early(run_id, request, state, "cancelled", "Search stopped."), []
        except LLMConfigurationError as exc:
            return self._finish_early(run_id, request, state, "failed", str(exc)), []
        except Exception as exc:
            logger.exception("Run %s failed", run_id)
            return self._finish_early(run_id, request, state, "failed", f"Search failed: {exc or type(exc).__name__}"), []

    async def _search_source(self, ctx: _RunContext, source: SiteView | str) -> _SourceResult:
        if isinstance(source, str):
            return await self._search_custom_url(ctx, source)
        return await self._search_site(ctx, source)

    async def _search_site(self, ctx: _RunContext, site: SiteView) -> _SourceResult:
        request, cfg = ctx.request, self.settings
        query, place = request.roles[0], ctx.places[0]

        def health(status: str, **extra: Any) -> SiteHealth:
            return SiteHealth(
                site_id=site.id, site_name=site.name, url=site.url, access=site.access.value, status=status, **extra
            )

        if site.access == AccessMode.DIRECTORY:
            return _SourceResult(health("directory (reference only)"))
        if site.access == AccessMode.MANUAL:
            link = build_deep_link(site, query, place)
            return _SourceResult(health("manual", deep_link=link), manual_reason="manual site")

        roles = list(ctx.role_terms)
        if request.translate_keywords and site.lang and site.lang.lower() != "en":
            roles = await get_translated_keywords(ctx.role_terms, site.lang, llm=ctx.llm, db=self.db)

        found: dict[str, JobListing] = {}
        status, error = "ok", None
        if site.access in (AccessMode.API, AccessMode.RSS):
            adapter = get_source_adapter(site.id)
            if adapter is None:
                return _SourceResult(health("no adapter"))
            succeeded = False
            for role in request.roles[:MAX_QUERY_ROLES]:
                for where in ctx.places:
                    res = await adapter.fetch(
                        query=role,
                        location=where,
                        countries=request.countries,
                        client=ctx.client,
                        gate=ctx.gate,
                        cache=self.cache,
                        settings=cfg,
                        max_results=max(request.max_jobs_per_site * 3, 25),
                    )
                    if res.status != "ok":
                        status, error = res.status, res.error
                        break
                    succeeded = True
                    found.update((j.url, j) for j in res.listings if j.url not in found)
                if status != "ok":
                    break
            if succeeded and status != "ok":
                error = f"Some searches failed: {error or status}"
                status = "ok"
        else:
            # Rendering pages is slow, so crawled sites get the first two roles
            for role in request.roles[:MAX_CRAWL_ROLES]:
                crawl = await crawl_generic_site(
                    url=site.url,
                    site_name=site.name,
                    query=role,
                    location=place,
                    site_id=site.id,
                    max_pages=request.max_pages_per_site,
                    client=ctx.client,
                    gate=ctx.gate,
                    cache=self.cache,
                    db=self.db,
                    llm=ctx.llm,
                )
                if crawl.status != "ok":
                    if not found:
                        link = build_deep_link(site, query, place)
                        return _SourceResult(
                            health(crawl.status, error=crawl.error, deep_link=link), manual_reason=crawl.status
                        )
                    error = crawl.error
                    break
                error = crawl.error or error
                found.update((j.url, j) for j in crawl.listings if j.url not in found)

        listings = list(found.values())
        matched = await self._filter(ctx, listings, roles)
        return _SourceResult(health(status, found=len(listings), matched=len(matched), error=error), matched)

    async def _search_custom_url(self, ctx: _RunContext, url: str) -> _SourceResult:
        request = ctx.request
        ats = detect_ats(url)
        name = f"{ats.ats.title()} ({ats.identifier})" if ats else url
        found: dict[str, JobListing] = {}
        status, error = "ok", None
        # Only Workday searches by keyword; the other platforms return every opening in one call
        roles = request.roles[:MAX_QUERY_ROLES] if ats and ats.ats == "workday" else request.roles[:1]
        for role in roles:
            if ats is not None:
                jobs = await fetch_ats_jobs(ats, ctx.client, ctx.gate, cache=self.cache, query=role)
            else:
                crawl = await crawl_generic_site(
                    url=url,
                    site_name=url,
                    query=role,
                    location=ctx.places[0],
                    max_pages=request.max_pages_per_site,
                    client=ctx.client,
                    gate=ctx.gate,
                    cache=self.cache,
                    db=self.db,
                    llm=ctx.llm,
                    is_employer_site=True,
                )
                jobs, status, error = crawl.listings, crawl.status, crawl.error
            found.update((j.url, j) for j in jobs if j.url not in found)
        listings = list(found.values())
        if status == "ok" and not listings and error is None:
            error = "No openings were returned. Check that the address is right."
        matched = await self._filter(ctx, listings, ctx.role_terms)
        health = SiteHealth(
            site_name=name, url=url, access="custom", status=status, found=len(listings), matched=len(matched), error=error
        )
        return _SourceResult(health, matched)

    async def _filter(self, ctx: _RunContext, listings: list[JobListing], roles: list[str]) -> list[JobListing]:
        return await filter_listings(
            listings,
            roles,
            ctx.request,
            home_country=ctx.profile.home_country,
            llm=ctx.llm,
            max_keep=ctx.request.max_jobs_per_site,
        )

    async def _analyse(self, ctx: _RunContext, listing: JobListing) -> Optional[JobRecord]:
        """Open one posting, extract it and compare it with the profile. None when the filters reject it."""
        request, home = ctx.request, ctx.profile.home_country
        listing, body = await follow_to_official_posting(listing, ctx.client, ctx.gate, cache=self.cache)
        req = await extract_requirements(
            body or listing.snippet or listing.title, llm=ctx.llm, listing=listing, source_url=listing.url
        )
        if not req.posted_date:
            req.posted_date = listing.posted_date
        if not passes_post_extraction_filters(req, request, home_country=home, raw_text=clean_html_to_text(body, 60000)):
            return None
        return await self._to_record(ctx, req, body)

    async def _to_record(self, ctx: _RunContext, req: JobRequirements, body: str) -> JobRecord:
        caution = detect_scam_flags(req, body)
        if ctx.request.use_profile:
            elig = await evaluate_eligibility(req, ctx.profile, caution_flags=caution, llm=ctx.llm)
        else:
            elig = EligibilityResult(
                verdict=Verdict.UNKNOWN, caution_flags=caution, analysis_failed=req.extraction_failed
            )
        where = req.location[0] if req.location else (req.country or "")
        return JobRecord(
            fingerprint=compute_fingerprint(req.company, req.job_title, where, req.job_id),
            is_new=True,
            sites_found_on=[req.source_site],
            requirements=req,
            eligibility=elig,
        )

    async def _execute(
        self, run_id: str, request: SearchRequest, state: _RunState, llm: Optional[LLMProvider]
    ) -> tuple[RunSummary, list[JobRecord]]:
        cfg = self.settings
        all_sites = load_sites(sites_path=cfg.SITES_YAML_PATH, overrides_path=cfg.SITES_OVERRIDES_PATH, db=self.db)
        site_map = {s.id: s for s in all_sites}
        selected = list(dict.fromkeys(request.sites))
        if request.preset:
            selected = list(dict.fromkeys(selected + get_preset_site_ids(request.preset, all_sites, countries=request.countries)))
        sources: list[SiteView | str] = [site_map[i] for i in selected if i in site_map]
        sources += list(dict.fromkeys(u.strip() for u in request.custom_urls if u.strip()))

        provider = llm
        llm_problem: Optional[LLMConfigurationError] = None
        if provider is None:
            try:
                provider = get_llm_provider(cfg)
            except LLMConfigurationError as exc:
                llm_problem = exc  # only matters if there turns out to be something to read

        total = len(sources)
        self._emit(ProgressEvent(run_id=run_id, stage="init", message=f"Searching {total} sites", total=total))
        places = [p for p in request.locations if p.strip().lower() != "remote"][:MAX_QUERY_PLACES]
        results: list[Optional[_SourceResult]] = [None] * total
        done = 0
        slots = asyncio.Semaphore(max(1, cfg.GLOBAL_CONCURRENCY))

        async with httpx.AsyncClient(timeout=cfg.HTTP_TIMEOUT_SECONDS) as client:
            ctx = _RunContext(
                request=request,
                profile=load_profile(cfg),
                llm=provider,
                client=client,
                gate=DomainPolitenessGate(
                    user_agent=cfg.USER_AGENT,
                    global_concurrency=cfg.GLOBAL_CONCURRENCY,
                    domain_delay_seconds=cfg.DOMAIN_DELAY_SECONDS,
                ),
                role_terms=expand_role_synonyms(request.roles, include_similar=request.include_similar_titles),
                places=places or [request.countries[0] if request.countries else ""],
            )

            async def search(idx: int, source: SiteView | str) -> None:
                nonlocal done
                async with slots:
                    try:
                        res = await self._search_source(ctx, source)
                    except Exception as exc:
                        # One broken site must not end the whole search
                        logger.warning("Source failed: %s", source if isinstance(source, str) else source.name, exc_info=True)
                        named = isinstance(source, str)
                        res = _SourceResult(
                            SiteHealth(
                                site_id=None if named else source.id,
                                site_name=source if named else source.name,
                                url=source if named else source.url,
                                access="custom" if named else source.access.value,
                                status="error",
                                error=str(exc) or type(exc).__name__,
                            )
                        )
                results[idx] = res
                sh = res.health
                done += 1
                state.health.append(sh)
                state.total_found += sh.found
                if res.manual_reason and sh.deep_link:
                    state.manual_links.append(
                        {"site_id": str(sh.site_id), "site_name": sh.site_name, "deep_link": sh.deep_link, "reason": res.manual_reason}
                    )
                self.db.update_site_health(sh)
                detail = f"{sh.found} found, {sh.matched} match" if sh.status == "ok" else sh.status
                self._emit(
                    ProgressEvent(
                        run_id=run_id, stage="site", message=f"{sh.site_name}: {detail}", current=done, total=total, site_health=sh
                    )
                )

            await _gather(search(i, src) for i, src in enumerate(sources))

            to_read = _interleave([r.listings for r in results if r is not None])[: request.max_jobs_total]
            if to_read and ctx.llm is None:
                raise llm_problem or LLMConfigurationError("No LLM API key configured.")

            records: list[Optional[JobRecord]] = [None] * len(to_read)
            readers = asyncio.Semaphore(max(1, cfg.LLM_CONCURRENCY))
            read = failures = 0

            async def analyse(idx: int, listing: JobListing) -> None:
                nonlocal read, failures
                problem = ""
                async with readers:
                    try:
                        records[idx] = await self._analyse(ctx, listing)
                    except Exception as exc:
                        logger.warning("Could not analyse %s", listing.url, exc_info=True)
                        problem = str(exc) or type(exc).__name__
                rec = records[idx]
                if rec is not None and rec.eligibility.analysis_failed:
                    problem = rec.requirements.extraction_error or "AI analysis failed"
                read += 1
                failures += bool(problem)
                self._emit(
                    ProgressEvent(
                        run_id=run_id,
                        stage="extract",
                        message=f"{listing.title}: {'could not be analysed (' + problem + ')' if problem else 'analysed'}",
                        current=read,
                        total=len(to_read),
                        payload={"failures": failures, "problem": problem},
                    )
                )

            if to_read:
                self._emit(
                    ProgressEvent(run_id=run_id, stage="extract", message=f"Reading {len(to_read)} postings", total=len(to_read))
                )
            await _gather(analyse(i, listing) for i, listing in enumerate(to_read))

        deduped = dedupe_records([r for r in records if r is not None], seen_fingerprints=self.db.get_seen_fingerprints())
        summary = self._save_results(run_id, request, state, deduped, len(to_read))
        self._emit(
            ProgressEvent(
                run_id=run_id,
                stage="done",
                message=f"Found {summary.total_deduped} jobs, {summary.new_jobs_count} new.",
                current=len(deduped),
                total=len(deduped),
                payload={
                    "total_deduped": len(deduped),
                    "new_jobs_count": summary.new_jobs_count,
                    "extraction_failures": summary.extraction_failures,
                },
            )
        )
        self._close_stream(run_id)
        return summary, deduped

    def _save_results(
        self, run_id: str, request: SearchRequest, state: _RunState, records: list[JobRecord], matched: int
    ) -> RunSummary:
        records.sort(key=lambda r: (_VERDICT_ORDER.get(r.eligibility.verdict, 9), -(r.eligibility.skills_match_percent or 0)))
        summary = self._summary(
            run_id,
            request,
            state,
            status="completed",
            total_matched=matched,
            total_deduped=len(records),
            new_jobs_count=sum(1 for r in records if r.is_new),
            extraction_failures=sum(1 for r in records if r.eligibility.analysis_failed),
        )
        self.db.save_run(summary)
        self.db.save_run_jobs(run_id, records)
        # A job that could not be read stays NEW until it has been
        self.db.mark_jobs_seen([r for r in records if not r.eligibility.analysis_failed])
        return summary

    async def retry_failed(self, run_id: str, llm: Optional[LLMProvider] = None) -> tuple[RunSummary, list[JobRecord]]:
        """Analyse again the postings in a finished run that the AI could not read."""
        summary = self.db.get_run(run_id)
        if summary is None or summary.request is None:
            raise KeyError(run_id)
        records = self.db.get_run_jobs(run_id)
        cfg = self.settings
        async with httpx.AsyncClient(timeout=cfg.HTTP_TIMEOUT_SECONDS) as client:
            ctx = _RunContext(
                request=summary.request,
                profile=load_profile(cfg),
                llm=llm or get_llm_provider(cfg),
                client=client,
                gate=DomainPolitenessGate(user_agent=cfg.USER_AGENT),
                role_terms=[],
                places=[""],
            )
            readers = asyncio.Semaphore(max(1, cfg.LLM_CONCURRENCY))

            async def again(idx: int, rec: JobRecord) -> None:
                old = rec.requirements
                text = old.raw_text_fallback or ""
                async with readers:
                    req = await extract_requirements(
                        text,
                        llm=ctx.llm,
                        listing=JobListing(
                            title=old.job_title,
                            company=old.company,
                            location=", ".join(old.location),
                            country=old.country,
                            url=old.source_url,
                            apply_url=old.apply_url,
                            source_site=old.source_site,
                            source_url=old.source_url,
                            official_url=old.official_url,
                            verified_on_employer_site=old.verified_on_employer_site,
                            job_id=old.job_id,
                            posted_date=old.posted_date,
                            work_mode=old.work_mode,
                            language=old.posting_language,
                            remote_allowed_countries=old.work_authorization.remote_allowed_countries,
                        ),
                        source_url=old.source_url,
                    )
                    fresh = await self._to_record(ctx, req, text)
                records[idx] = fresh.model_copy(
                    update={"is_new": rec.is_new, "sites_found_on": rec.sites_found_on, "fingerprint": rec.fingerprint}
                )

            # Runs saved by older versions only carry the flag on the requirements
            await _gather(
                again(i, r) for i, r in enumerate(list(records)) if r.requirements.extraction_failed and r.requirements.raw_text_fallback
            )
        state = _RunState(
            started_at=summary.created_at,
            health=summary.site_health,
            manual_links=summary.manual_links,
            total_found=summary.total_found,
        )
        return self._save_results(run_id, summary.request, state, records, summary.total_matched), records
