"""Site registry models."""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class AccessMode(str, Enum):
    API = "api"
    RSS = "rss"
    AUTO = "auto"
    MANUAL = "manual"
    DIRECTORY = "directory"


class ApiConfig(BaseModel):
    docs: Optional[str] = None
    auth_env: list[str] = Field(default_factory=list)


class SiteEntry(BaseModel):
    id: int
    name: str
    url: str
    region: str
    country: Optional[str] = None
    category: str
    lang: str = "en"
    access: AccessMode
    notes: str = ""
    api: Optional[ApiConfig] = None
    deep_link: Optional[str] = None


class SiteOverride(BaseModel):
    access: Optional[AccessMode] = None
    notes: Optional[str] = None


class SiteView(SiteEntry):
    """SiteEntry merged with overrides and runtime health metadata."""

    overridden: bool = False
    last_status: Optional[str] = None
    last_run_at: Optional[str] = None
    last_jobs_found: int = 0
