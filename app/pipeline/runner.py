"""Multi-site pipeline runner, Paste JD extractor, and SSE progress manager."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import AsyncGenerator, Optional

import httpx

from app.ats.detect import detect_ats, fetch_ats_jobs
from app.config import Settings, get_settings, load_profile
from app.crawler.generic import crawl_generic_site
from app.crawler.permission import DomainPolitenessGate
from app.llm.base import LLMProvider, get_llm_provider
from app.models.eligibility import EligibilityResult, Verdict
from app.models.job import JobListing, JobRecord, JobRequirements
from app.models.search import ProgressEvent, RunSummary, SearchRequest, SiteHealth
from app.models.site import AccessMode, SiteView
from app.pipeline.dedupe import compute_fingerprint, dedupe_records
from app.pipeline.eligibility import evaluate_eligibility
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
        is_ats = detect_ats(fres.final_url, raw_content) is not None
        listing = JobListing(
            title="",
            company="",
            url=fres.final_url,
            apply_url=fres.final_url,
            official_url=fres.final_url if is_ats else None,
            verified_on_employer_site=is_ats,
            source_site="Direct URL",
            source_url=fres.final_url,
        )

    if not raw_content:
        raise ValueError("Provide either 'text' or 'url' to extract.")

    req = await extract_requirements(raw_content, llm=provider, listing=listing, source_url=source_url)
    caution = await detect_scam_flags(req, raw_content, llm=provider)
    elig = await evaluate_eligibility(req, profile, caution_flags=caution, llm=provider)
    return req, elig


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

    async def execute_run(
        self,
        run_id: str,
        request: SearchRequest,
        llm: Optional[LLMProvider] = None,
    ) -> tuple[RunSummary, list[JobRecord]]:
        """Execute full search -> filter -> follow -> extract -> eligibility -> dedupe pipeline."""
        cfg = self.settings
        profile = load_profile(cfg)
        provider = llm
        if provider is None:
            try:
                provider = get_llm_provider(cfg)
            except Exception as exc:
                # Defer failure only if extraction is actually needed, or emit error immediately if automated sites selected
                provider = None
                self._llm_init_error = str(exc)
        else:
            self._llm_init_error = ""

        gate = DomainPolitenessGate(
            user_agent=cfg.USER_AGENT,
            global_concurrency=cfg.GLOBAL_CONCURRENCY,
            domain_delay_seconds=cfg.DOMAIN_DELAY_SECONDS,
        )

        all_sites = load_sites(db=self.db)
        site_map = {s.id: s for s in all_sites}

        selected_ids: list[int] = list(request.sites)
        if request.preset:
            for pid in get_preset_site_ids(request.preset, all_sites, countries=request.countries):
                if pid not in selected_ids:
                    selected_ids.append(pid)

        selected_sites: list[SiteView] = [site_map[sid] for sid in selected_ids if sid in site_map]
        primary_query = request.roles[0]
        primary_loc = (request.locations[0] if request.locations else (request.countries[0] if request.countries else ""))
        role_terms = expand_role_synonyms(request.roles, include_similar=request.include_similar_titles)

        self._emit(
            ProgressEvent(
                run_id=run_id,
                stage="init",
                message=f"Starting search across {len(selected_sites)} sites and {len(request.custom_urls)} custom URLs",
                total=len(selected_sites) + len(request.custom_urls),
            )
        )

        site_health_list: list[SiteHealth] = []
        manual_links: list[dict[str, str]] = []
        candidate_listings: list[JobListing] = []
        total_found = 0

        async with httpx.AsyncClient(timeout=cfg.HTTP_TIMEOUT_SECONDS) as client:
            step = 0
            total_sources = len(selected_sites) + len(request.custom_urls)

            # 1. Process selected registry sites
            for site in selected_sites:
                step += 1
                if site.access == AccessMode.DIRECTORY:
                    sh = SiteHealth(
                        site_id=site.id,
                        site_name=site.name,
                        url=site.url,
                        access=site.access.value,
                        status="directory (reference only)",
                    )
                    site_health_list.append(sh)
                    continue

                if site.access == AccessMode.MANUAL:
                    dlink = build_deep_link(site, primary_query, primary_loc)
                    sh = SiteHealth(
                        site_id=site.id,
                        site_name=site.name,
                        url=site.url,
                        access=site.access.value,
                        status="manual",
                        deep_link=dlink,
                    )
                    site_health_list.append(sh)
                    manual_links.append({"site_id": str(site.id), "site_name": site.name, "deep_link": dlink, "reason": "manual site"})
                    self.db.update_site_health(sh)
                    self._emit(
                        ProgressEvent(
                            run_id=run_id,
                            stage="site",
                            message=f"{site.name}: manual -> deep link ready",
                            current=step,
                            total=total_sources,
                            site_health=sh,
                        )
                    )
                    continue

                site_roles = list(role_terms)
                if request.translate_keywords and site.lang and site.lang.lower() != "en":
                    site_roles = await get_translated_keywords(role_terms, site.lang, llm=provider, db=self.db)

                if site.access in (AccessMode.API, AccessMode.RSS):
                    adapter = get_source_adapter(site.id)
                    if adapter is None:
                        sh = SiteHealth(site_id=site.id, site_name=site.name, url=site.url, access=site.access.value, status="no adapter")
                        site_health_list.append(sh)
                        continue
                    sres = await adapter.fetch(
                        query=primary_query,
                        location=primary_loc,
                        countries=request.countries,
                        client=client,
                        gate=gate,
                        cache=self.cache,
                        settings=cfg,
                        max_results=max(request.max_jobs_per_site * 3, 25),
                    )
                    total_found += len(sres.listings)
                    filtered = await filter_listings(
                        sres.listings,
                        site_roles,
                        request,
                        home_country=profile.home_country,
                        llm=provider,
                        max_keep=request.max_jobs_per_site,
                    )
                    candidate_listings.extend(filtered)
                    sh = SiteHealth(
                        site_id=site.id,
                        site_name=site.name,
                        url=site.url,
                        access=site.access.value,
                        status=sres.status,
                        found=len(sres.listings),
                        matched=len(filtered),
                        error=sres.error,
                    )
                    site_health_list.append(sh)
                    self.db.update_site_health(sh)
                    msg = (
                        f"{site.name}: {sres.status}"
                        if sres.status != "ok"
                        else f"{site.name}: {len(sres.listings)} found, {len(filtered)} match"
                    )
                    self._emit(
                        ProgressEvent(
                            run_id=run_id,
                            stage="site",
                            message=msg,
                            current=step,
                            total=total_sources,
                            site_health=sh,
                        )
                    )
                    continue

                if site.access == AccessMode.AUTO:
                    cres = await crawl_generic_site(
                        url=site.url,
                        site_name=site.name,
                        query=primary_query,
                        location=primary_loc,
                        site_id=site.id,
                        max_pages=request.max_pages_per_site,
                        client=client,
                        gate=gate,
                        cache=self.cache,
                        db=self.db,
                        llm=provider,
                    )
                    if cres.status != "ok":
                        dlink = build_deep_link(site, primary_query, primary_loc)
                        sh = SiteHealth(
                            site_id=site.id,
                            site_name=site.name,
                            url=site.url,
                            access=site.access.value,
                            status=cres.status,
                            error=cres.error,
                            deep_link=dlink,
                        )
                        site_health_list.append(sh)
                        manual_links.append(
                            {"site_id": str(site.id), "site_name": site.name, "deep_link": dlink, "reason": cres.status}
                        )
                        self.db.update_site_health(sh)
                        self._emit(
                            ProgressEvent(
                                run_id=run_id,
                                stage="site",
                                message=f"{site.name}: {cres.status} -> manual",
                                current=step,
                                total=total_sources,
                                site_health=sh,
                            )
                        )
                        continue

                    total_found += len(cres.listings)
                    filtered = await filter_listings(
                        cres.listings,
                        site_roles,
                        request,
                        home_country=profile.home_country,
                        llm=provider,
                        max_keep=request.max_jobs_per_site,
                    )
                    candidate_listings.extend(filtered)
                    sh = SiteHealth(
                        site_id=site.id,
                        site_name=site.name,
                        url=site.url,
                        access=site.access.value,
                        status="ok",
                        found=len(cres.listings),
                        matched=len(filtered),
                    )
                    site_health_list.append(sh)
                    self.db.update_site_health(sh)
                    self._emit(
                        ProgressEvent(
                            run_id=run_id,
                            stage="site",
                            message=f"{site.name}: {len(cres.listings)} found, {len(filtered)} match",
                            current=step,
                            total=total_sources,
                            site_health=sh,
                        )
                    )

            # 2. Process Custom URLs (ATS or generic careers page)
            for curl in request.custom_urls:
                step += 1
                u = curl.strip()
                if not u:
                    continue
                ats_match = detect_ats(u)
                if ats_match is not None:
                    raw_jobs = await fetch_ats_jobs(ats_match, client, gate, cache=self.cache, query=primary_query)
                    status = "ok"
                    err = None
                    sname = f"{ats_match.ats.title()} ({ats_match.identifier})"
                else:
                    cres = await crawl_generic_site(
                        url=u,
                        site_name=u,
                        query=primary_query,
                        location=primary_loc,
                        max_pages=request.max_pages_per_site,
                        client=client,
                        gate=gate,
                        cache=self.cache,
                        db=self.db,
                        llm=provider,
                        is_employer_site=True,
                    )
                    raw_jobs = cres.listings
                    status = cres.status
                    err = cres.error
                    sname = u

                total_found += len(raw_jobs)
                filtered = await filter_listings(
                    raw_jobs,
                    role_terms,
                    request,
                    home_country=profile.home_country,
                    llm=provider,
                    max_keep=request.max_jobs_per_site,
                )
                candidate_listings.extend(filtered)
                sh = SiteHealth(
                    site_name=sname,
                    url=u,
                    access="custom",
                    status=status,
                    found=len(raw_jobs),
                    matched=len(filtered),
                    error=err,
                )
                site_health_list.append(sh)
                self._emit(
                    ProgressEvent(
                        run_id=run_id,
                        stage="site",
                        message=f"{sname}: {len(raw_jobs)} found, {len(filtered)} match",
                        current=step,
                        total=total_sources,
                        site_health=sh,
                    )
                )

            # 3. Cap total jobs to extract
            to_process = candidate_listings[: request.max_jobs_total]
            records: list[JobRecord] = []

            if to_process and provider is None:
                err_msg = getattr(self, "_llm_init_error", "No LLM API key configured.")
                self._emit(ProgressEvent(run_id=run_id, stage="error", message=err_msg))
                self._close_stream(run_id)
                fail_summary = RunSummary(
                    run_id=run_id,
                    created_at=datetime.now(timezone.utc),
                    status="failed",
                    roles=request.roles,
                    preset=request.preset,
                    total_found=total_found,
                    site_health=site_health_list,
                    manual_links=manual_links,
                    request=request,
                )
                self.db.save_run(fail_summary)
                return fail_summary, []

            for idx, listing in enumerate(to_process, 1):
                self._emit(
                    ProgressEvent(
                        run_id=run_id,
                        stage="extract",
                        message=f"Extracting {idx}/{len(to_process)}: {listing.title} ({listing.source_site})",
                        current=idx,
                        total=len(to_process),
                    )
                )
                updated_listing, raw_body = await follow_to_official_posting(
                    listing,
                    client,
                    gate,
                    cache=self.cache,
                )
                req = await extract_requirements(
                    raw_body or updated_listing.snippet or updated_listing.title,
                    llm=provider,
                    listing=updated_listing,
                    source_url=updated_listing.url,
                )
                if not passes_post_extraction_filters(req, request, home_country=profile.home_country):
                    continue

                caution = await detect_scam_flags(req, raw_body, llm=provider)
                if request.use_profile:
                    elig = await evaluate_eligibility(req, profile, caution_flags=caution, llm=provider)
                else:
                    elig = EligibilityResult(verdict=Verdict.UNKNOWN, caution_flags=caution)

                loc_first = req.location[0] if req.location else (req.country or "")
                fp = compute_fingerprint(req.company, req.job_title, loc_first, req.job_id)
                records.append(
                    JobRecord(
                        fingerprint=fp,
                        is_new=True,
                        sites_found_on=[req.source_site],
                        requirements=req,
                        eligibility=elig,
                    )
                )

        # 4. Deduplicate + NEW tag
        self._emit(
            ProgressEvent(
                run_id=run_id,
                stage="dedupe",
                message=f"Deduplicating {len(records)} extracted postings…",
            )
        )
        seen_fps = self.db.get_seen_fingerprints()
        deduped = dedupe_records(records, seen_fingerprints=seen_fps)
        deduped.sort(key=lambda r: (_VERDICT_ORDER.get(r.eligibility.verdict, 9), -r.eligibility.skills_match_percent))

        new_count = sum(1 for r in deduped if r.is_new)
        summary = RunSummary(
            run_id=run_id,
            created_at=datetime.now(timezone.utc),
            status="completed",
            roles=request.roles,
            preset=request.preset,
            total_found=total_found,
            total_matched=len(to_process),
            total_deduped=len(deduped),
            new_jobs_count=new_count,
            site_health=site_health_list,
            manual_links=manual_links,
            request=request,
        )
        self.db.save_run(summary)
        self.db.save_run_jobs(run_id, deduped)
        self.db.mark_jobs_seen(deduped)

        self._emit(
            ProgressEvent(
                run_id=run_id,
                stage="done",
                message=f"Completed: {len(deduped)} unique jobs ({new_count} NEW).",
                current=len(deduped),
                total=len(deduped),
                payload={"total_deduped": len(deduped), "new_jobs_count": new_count},
            )
        )
        self._close_stream(run_id)
        return summary, deduped
