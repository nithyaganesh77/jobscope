"""Registry mapping site_id to official API/RSS adapter instances."""

from __future__ import annotations

from typing import Optional

from app.sources.adzuna import AdzunaSource
from app.sources.arbeitsagentur import ArbeitsagenturSource
from app.sources.base import BaseSource, SourceFetchResult
from app.sources.careerjet import CareerjetSource
from app.sources.francetravail import FranceTravailSource
from app.sources.himalayas import HimalayasSource
from app.sources.jobtech_se import JobTechSESource
from app.sources.jooble import JoobleSource
from app.sources.nav_no import NavNoSource
from app.sources.reed import ReedSource
from app.sources.reliefweb import ReliefWebSource
from app.sources.remoteok import RemoteOKSource
from app.sources.remotive import RemotiveSource
from app.sources.usajobs import USAJobsSource
from app.sources.weworkremotely_rss import WeWorkRemotelyRSSSource
from app.sources.workingnomads import WorkingNomadsSource

_ADAPTERS: list[BaseSource] = [
    CareerjetSource(),
    JoobleSource(),
    AdzunaSource(),
    USAJobsSource(),
    ReedSource(),
    ArbeitsagenturSource(),
    FranceTravailSource(),
    JobTechSESource(),
    NavNoSource(),
    RemoteOKSource(),
    WeWorkRemotelyRSSSource(),
    RemotiveSource(),
    WorkingNomadsSource(),
    HimalayasSource(),
    ReliefWebSource(),
]

SOURCE_REGISTRY: dict[int, BaseSource] = {adapter.site_id: adapter for adapter in _ADAPTERS}


def get_source_adapter(site_id: int) -> Optional[BaseSource]:
    """Return the official API/RSS adapter for a site ID, if one exists."""
    return SOURCE_REGISTRY.get(site_id)


__all__ = [
    "BaseSource",
    "SOURCE_REGISTRY",
    "SourceFetchResult",
    "get_source_adapter",
]
