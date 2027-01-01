"""FastAPI application serving JobScope REST API, SSE streams, and single-page UI."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from app.config import Settings, ensure_profile_file, get_settings, load_profile, save_profile
from app.export import export_csv, export_json, export_markdown, export_txt
from app.llm.base import LLMConfigurationError, LLMProvider
from app.models.profile import UserProfile
from app.models.search import SearchRequest
from app.models.site import SiteOverride
from app.pipeline.runner import RunManager, extract_single_jd
from app.registry import list_presets, load_sites, save_override
from app.storage.cache import HttpCache
from app.storage.db import Database

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ExtractRequest(BaseModel):
    text: Optional[str] = None
    url: Optional[str] = None


def create_app(
    settings: Optional[Settings] = None,
    llm_override: Optional[LLMProvider] = None,
) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        ensure_profile_file(cfg)
        db.fail_interrupted_runs()
        yield
        await manager.shutdown()

    application = FastAPI(title="JobScope v2", version="2.0.0", lifespan=lifespan)
    db = Database(cfg.DB_PATH)
    cache = HttpCache(db, default_ttl_hours=cfg.CACHE_TTL_HOURS)
    manager = RunManager(db=db, cache=cache, settings=cfg)

    application.state.db = db
    application.state.cache = cache
    application.state.manager = manager
    application.state.settings = cfg
    application.state.llm_override = llm_override

    if STATIC_DIR.exists():
        application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @application.get("/", include_in_schema=False)
    async def serve_ui():
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            return PlainTextResponse("JobScope UI not built yet.")
        return FileResponse(str(index_file))

    @application.get("/api/sites")
    async def api_list_sites(
        region: Optional[str] = None,
        country: Optional[str] = None,
        category: Optional[str] = None,
        access: Optional[str] = None,
        q: Optional[str] = None,
    ):
        sites = load_sites(sites_path=cfg.SITES_YAML_PATH, overrides_path=cfg.SITES_OVERRIDES_PATH, db=db)
        if region:
            sites = [s for s in sites if s.region.lower() == region.lower()]
        if country:
            sites = [s for s in sites if (s.country or "").lower() == country.lower()]
        if category:
            sites = [s for s in sites if s.category.lower() == category.lower()]
        if access:
            sites = [s for s in sites if s.access.value.lower() == access.lower()]
        if q:
            ql = q.lower()
            sites = [s for s in sites if ql in s.name.lower() or ql in s.url.lower() or ql in s.notes.lower()]
        return {"sites": [s.model_dump(mode="json") for s in sites], "presets": list_presets()}

    @application.put("/api/sites/{site_id}/override")
    async def api_override_site(site_id: int, override: SiteOverride):
        sites = load_sites(sites_path=cfg.SITES_YAML_PATH, overrides_path=cfg.SITES_OVERRIDES_PATH, db=db)
        if not any(s.id == site_id for s in sites):
            raise HTTPException(status_code=404, detail=f"Site {site_id} not found")
        save_override(site_id, override, overrides_path=cfg.SITES_OVERRIDES_PATH)
        updated = next(
            s for s in load_sites(sites_path=cfg.SITES_YAML_PATH, overrides_path=cfg.SITES_OVERRIDES_PATH, db=db) if s.id == site_id
        )
        return updated.model_dump(mode="json")

    @application.get("/api/profile")
    async def api_get_profile():
        return load_profile(cfg).model_dump(mode="json")

    @application.put("/api/profile")
    async def api_put_profile(profile: UserProfile):
        saved = save_profile(profile, cfg)
        return saved.model_dump(mode="json")

    @application.post("/api/extract")
    async def api_extract(payload: ExtractRequest):
        if not (payload.text and payload.text.strip()) and not (payload.url and payload.url.strip()):
            raise HTTPException(status_code=400, detail="Provide 'text' or 'url'")
        try:
            req, elig = await extract_single_jd(
                text=payload.text,
                url=payload.url,
                settings=cfg,
                llm=application.state.llm_override,
                db=db,
                cache=cache,
            )
            return {
                "requirements": req.model_dump(mode="json"),
                "eligibility": elig.model_dump(mode="json"),
            }
        except LLMConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post("/api/search")
    async def api_start_search(request: SearchRequest):
        if not request.sites and not request.preset and not request.custom_urls:
            raise HTTPException(status_code=400, detail="Select at least one site, preset, or custom URL.")
        run_id = manager.start_run(request, llm=application.state.llm_override)
        return {"run_id": run_id}

    @application.get("/api/runs/{run_id}/events")
    async def api_run_events(run_id: str):
        async def event_gen():
            async for chunk in manager.subscribe(run_id):
                yield {"event": "progress", "data": chunk}

        return EventSourceResponse(event_gen())

    @application.post("/api/runs/{run_id}/cancel")
    async def api_cancel_run(run_id: str):
        return {"cancelled": await manager.cancel_run(run_id)}

    @application.post("/api/runs/{run_id}/retry")
    async def api_retry_failed(run_id: str):
        try:
            summary, jobs = await manager.retry_failed(run_id, llm=application.state.llm_override)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Run not found") from exc
        except LLMConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"summary": summary.model_dump(mode="json"), "jobs": [j.model_dump(mode="json") for j in jobs]}

    @application.get("/api/status")
    async def api_status():
        models = []
        if cfg.GEMINI_API_KEY.strip():
            models.append({"provider": "Gemini", "model": cfg.LLM_MODEL})
        if cfg.GROQ_API_KEY.strip():
            models.append({"provider": "Groq", "model": cfg.GROQ_MODEL})
        if cfg.LLM_PROVIDER.strip().lower() == "groq":
            models.reverse()
        return {"llm_ready": bool(models) or application.state.llm_override is not None, "models": models}

    @application.get("/api/runs")
    async def api_list_runs():
        runs = db.list_runs()
        return {"runs": [r.model_dump(mode="json") for r in runs]}

    @application.get("/api/runs/{run_id}")
    async def api_get_run(run_id: str):
        summary = db.get_run(run_id)
        if not summary:
            raise HTTPException(status_code=404, detail="Run not found")
        jobs = db.get_run_jobs(run_id)
        return {
            "summary": summary.model_dump(mode="json"),
            "jobs": [j.model_dump(mode="json") for j in jobs],
        }

    @application.get("/api/runs/{run_id}/export")
    async def api_export_run(
        run_id: str,
        format: str = Query("csv", pattern="^(csv|json|txt|md)$"),
    ):
        summary = db.get_run(run_id)
        if not summary:
            raise HTTPException(status_code=404, detail="Run not found")
        jobs = db.get_run_jobs(run_id)
        if format == "csv":
            return Response(
                content=export_csv(jobs),
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="{run_id}.csv"'},
            )
        if format == "json":
            return Response(
                content=export_json(jobs, summary=summary),
                media_type="application/json",
                headers={"Content-Disposition": f'attachment; filename="{run_id}.json"'},
            )
        if format == "txt":
            return Response(
                content=export_txt(jobs),
                media_type="text/plain; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="{run_id}.txt"'},
            )
        return Response(
            content=export_markdown(jobs),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{run_id}.md"'},
        )

    return application


app = create_app()
