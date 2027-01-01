"""Typer + Rich CLI entrypoint for JobScope (`python -m jobscope`)."""

from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from app.config import ensure_profile_file, get_settings
from app.export import export_csv, export_json, export_markdown, export_txt
from app.export.csv_export import format_skills
from app.models.search import ExperienceLevel, JobType, SearchRequest, WorkMode
from app.pipeline.runner import RunManager, extract_single_jd
from app.registry import load_sites
from app.storage.cache import HttpCache
from app.storage.db import Database

cli = typer.Typer(name="jobscope", help="JobScope v2 — Worldwide Job Finder & Eligibility Extractor")
console = Console()


@cli.callback()
def _main() -> None:
    """Runs before every command."""
    # Output sent to a file on Windows uses an old encoding that cannot hold every job title
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")


@cli.command("sites")
def cmd_sites(
    region: Optional[str] = typer.Option(None, help="Filter by region (e.g. India, Global, Europe)"),
    country: Optional[str] = typer.Option(None, help="Filter by country"),
    category: Optional[str] = typer.Option(None, help="Filter by category"),
    access: Optional[str] = typer.Option(None, help="Comma-separated access modes (e.g. api,rss,auto)"),
):
    """List sites from config/sites.yaml (with overrides)."""
    cfg = get_settings()
    db = Database(cfg.DB_PATH)
    sites = load_sites(db=db)
    access_set = {a.strip().lower() for a in access.split(",")} if access else set()

    filtered = [
        s
        for s in sites
        if (not region or s.region.lower() == region.lower())
        and (not country or (s.country or "").lower() == country.lower())
        and (not category or s.category.lower() == category.lower())
        and (not access_set or s.access.value.lower() in access_set)
    ]

    table = Table(title=f"JobScope Sites ({len(filtered)} matching)")
    table.add_column("ID", style="cyan", justify="right")
    table.add_column("Name", style="bold")
    table.add_column("Region / Country")
    table.add_column("Category")
    table.add_column("Access", style="green")
    table.add_column("Last Status")

    for s in filtered:
        loc = f"{s.region}" + (f" / {s.country}" if s.country else "")
        table.add_row(str(s.id), s.name, loc, s.category, s.access.value, s.last_status or "—")

    console.print(table)


@cli.command("search")
def cmd_search(
    roles: str = typer.Option(..., help="Comma-separated target roles"),
    preset: Optional[str] = typer.Option(None, help="Preset name (e.g. india, remote_worldwide, api_only)"),
    sites: Optional[str] = typer.Option(None, help="Comma-separated site IDs"),
    url: Optional[list[str]] = typer.Option(None, "--url", help="Custom ATS or company careers URL (repeatable)"),
    locations: Optional[str] = typer.Option(None, help="Comma-separated locations"),
    countries: Optional[str] = typer.Option(None, help="Comma-separated countries"),
    remote: bool = typer.Option(False, "--remote", help="Filter to remote work mode"),
    visa: bool = typer.Option(False, "--visa", help="Require visa sponsorship for abroad roles"),
    exp: str = typer.Option("any", "--exp", help="Experience level: fresher | 1-3 | 3-5 | any"),
    job_type: str = typer.Option("any", "--job-type", help="Job type (e.g. full-time, internship, any)"),
    max_jobs: int = typer.Option(60, "--max-jobs", help="Maximum total jobs to extract"),
    max_per_site: int = typer.Option(10, "--max-per-site", help="Maximum jobs per site"),
    out: Path = typer.Option(Path("results"), "--out", help="Output directory for JSON/CSV/TXT/MD exports"),
):
    """Run a multi-site job search and eligibility check."""
    cfg = get_settings()
    ensure_profile_file(cfg)
    db = Database(cfg.DB_PATH)
    cache = HttpCache(db, default_ttl_hours=cfg.CACHE_TTL_HOURS)
    manager = RunManager(db=db, cache=cache, settings=cfg)

    try:
        site_ids = [int(x.strip()) for x in sites.split(",") if x.strip()] if sites else []
    except ValueError as exc:
        raise typer.BadParameter("Use site numbers, for example 169,173. See 'python -m jobscope sites'.", param_hint="--sites") from exc
    role_list = [r.strip() for r in roles.split(",") if r.strip()]
    loc_list = [l.strip() for l in locations.split(",") if l.strip()] if locations else []
    country_list = [c.strip() for c in countries.split(",") if c.strip()] if countries else []

    try:
        job_types = [JobType(t.strip().lower()) for t in job_type.split(",") if t.strip()]
    except ValueError as exc:
        raise typer.BadParameter(f"{exc}. Choose from: {', '.join(t.value for t in JobType)}", param_hint="--job-type") from exc
    try:
        exp_enum = ExperienceLevel(exp.strip().lower())
    except ValueError as exc:
        raise typer.BadParameter(f"{exc}. Choose from: {', '.join(e.value for e in ExperienceLevel)}", param_hint="--exp") from exc

    req = SearchRequest(
        sites=site_ids,
        preset=preset,
        custom_urls=list(url or []),
        roles=role_list,
        locations=loc_list,
        countries=country_list,
        work_mode=WorkMode.REMOTE if remote else WorkMode.ANY,
        visa_sponsorship_required=visa,
        job_types=job_types,
        experience_level=exp_enum,
        max_jobs_total=max_jobs,
        max_jobs_per_site=max_per_site,
    )

    if not req.sites and not req.preset and not req.custom_urls:
        console.print("[red]Provide --preset, --sites, or --url.[/red]")
        raise typer.Exit(code=1)

    run_id = datetime.now(timezone.utc).strftime("run_%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    summary, records = asyncio.run(manager.execute_run(run_id, req))

    if summary.status != "completed":
        console.print(f"[red]{summary.error}[/red]")
        raise typer.Exit(code=1)
    if summary.extraction_failures:
        reasons = {r.requirements.extraction_error for r in records if r.eligibility.analysis_failed}
        console.print(f"[yellow]{summary.extraction_failures} jobs could not be analysed: {'; '.join(filter(None, reasons))}[/yellow]")

    out.mkdir(parents=True, exist_ok=True)
    (out / f"{run_id}.json").write_text(export_json(records, summary), encoding="utf-8")
    # The CSV already ends its lines with \r\n; Windows would turn that into a blank row after every job
    (out / f"{run_id}.csv").write_text(export_csv(records), encoding="utf-8", newline="")
    (out / f"{run_id}.txt").write_text(export_txt(records), encoding="utf-8")
    (out / f"{run_id}.md").write_text(export_markdown(records), encoding="utf-8")

    table = Table(title=f"JobScope Run {run_id} ({len(records)} unique jobs, {summary.new_jobs_count} NEW)")
    table.add_column("Company", style="bold")
    table.add_column("Role")
    table.add_column("Location")
    table.add_column("Visa")
    table.add_column("Skills %", justify="right")
    table.add_column("Verdict")
    table.add_column("NEW")
    table.add_column("Sites")

    for rec in records:
        r = rec.requirements
        e = rec.eligibility
        table.add_row(
            r.company,
            r.job_title,
            ", ".join(r.location) or r.country or "—",
            r.work_authorization.visa_sponsorship,
            f"{format_skills(e.skills_match_percent)}%",
            "Not analysed" if e.analysis_failed else e.verdict.value,
            "NEW" if rec.is_new else "",
            ", ".join(rec.sites_found_on),
        )

    console.print(table)
    console.print(f"[green]Saved exports to {out / run_id}.{{json,csv,txt,md}}[/green]")
    if summary.manual_links:
        console.print(f"[yellow]Manual / deep-link sites ({len(summary.manual_links)}):[/yellow]")
        for ml in summary.manual_links[:10]:
            console.print(f"  - {ml['site_name']}: {ml['deep_link']}")


@cli.command("extract")
def cmd_extract(
    url: Optional[str] = typer.Option(None, "--url", help="Single job posting URL"),
    file: Optional[Path] = typer.Option(None, "--file", help="Path to text file containing a job description"),
):
    """Extract requirements and check eligibility for a single job URL or JD text file."""
    cfg = get_settings()
    ensure_profile_file(cfg)
    db = Database(cfg.DB_PATH)
    cache = HttpCache(db, default_ttl_hours=cfg.CACHE_TTL_HOURS)

    text = file.read_text(encoding="utf-8") if file else None
    if not text and not url:
        console.print("[red]Provide --url or --file.[/red]")
        raise typer.Exit(code=1)

    req, elig = asyncio.run(extract_single_jd(text=text, url=url, settings=cfg, db=db, cache=cache))
    console.print(f"[bold]{req.company} — {req.job_title}[/bold]")
    console.print(f"Verdict: [cyan]{elig.verdict.value}[/cyan] | Skills Match: {format_skills(elig.skills_match_percent)}%")
    console.print(f"Visa: {req.work_authorization.visa_sponsorship} | Mode: {req.work_mode or 'N/A'}")
    console.print(f"Resume keywords to add: {', '.join(elig.resume_keywords_to_add) or 'None'}")
    console.print(f"Missing required skills: {', '.join(elig.missing_required_skills) or 'None'}")
    if elig.caution_flags:
        console.print(f"[yellow]Caution: {'; '.join(elig.caution_flags)}[/yellow]")


@cli.command("serve")
def cmd_serve(open_browser: bool = typer.Option(True, "--open/--no-open", help="Open JobScope in your browser")):
    """Start the web app on the HOST and PORT from .env."""
    import threading
    import webbrowser

    import uvicorn

    cfg = get_settings()
    url = f"http://{'127.0.0.1' if cfg.HOST == '0.0.0.0' else cfg.HOST}:{cfg.PORT}"
    console.print(f"JobScope is running at [bold]{url}[/bold]. Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(1.5, webbrowser.open, args=[url]).start()
    # No reload: on Windows it switches to an event loop that cannot start the crawler's browser
    uvicorn.run("app.main:app", host=cfg.HOST, port=cfg.PORT)


if __name__ == "__main__":
    cli()
