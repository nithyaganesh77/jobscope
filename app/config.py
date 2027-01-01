"""Application configuration and filesystem paths."""

from __future__ import annotations

import shutil
from functools import lru_cache
from pathlib import Path
from typing import Optional

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.models.profile import UserProfile

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Runtime settings loaded from .env and environment variables."""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM settings
    GEMINI_API_KEY: str = ""
    GROQ_API_KEY: str = ""
    LLM_PROVIDER: str = "gemini"
    LLM_MODEL: str = "gemini-2.5-flash"
    GROQ_MODEL: str = "openai/gpt-oss-120b"
    LLM_CONCURRENCY: int = 2
    LLM_TIMEOUT_SECONDS: float = 90.0

    # Job site API credentials
    ADZUNA_APP_ID: str = ""
    ADZUNA_APP_KEY: str = ""
    JOOBLE_API_KEY: str = ""
    CAREERJET_AFFID: str = ""
    USAJOBS_API_KEY: str = ""
    USAJOBS_EMAIL: str = ""
    REED_API_KEY: str = ""
    FRANCETRAVAIL_CLIENT_ID: str = ""
    FRANCETRAVAIL_CLIENT_SECRET: str = ""
    RELIEFWEB_APPNAME: str = ""

    # Politeness & runtime
    GLOBAL_CONCURRENCY: int = 6
    DOMAIN_DELAY_SECONDS: float = 2.0
    CACHE_TTL_HOURS: int = 24
    HOST: str = "127.0.0.1"
    PORT: int = 8000

    # Paths
    BASE_PATH: Path = BASE_DIR
    CONFIG_DIR: Path = BASE_DIR / "config"
    SITES_YAML_PATH: Path = BASE_DIR / "config" / "sites.yaml"
    SITES_OVERRIDES_PATH: Path = BASE_DIR / "config" / "sites.overrides.yaml"
    ROLE_SYNONYMS_PATH: Path = BASE_DIR / "config" / "role_synonyms.yaml"
    SKILL_SYNONYMS_PATH: Path = BASE_DIR / "config" / "skill_synonyms.yaml"
    PROFILE_EXAMPLE_PATH: Path = BASE_DIR / "profile.example.yaml"
    PROFILE_PATH: Path = BASE_DIR / "profile.yaml"
    DB_PATH: Path = BASE_DIR / "jobscope.db"
    RESULTS_DIR: Path = BASE_DIR / "results"

    USER_AGENT: str = "JobScope/1.0 (personal job research tool)"
    HTTP_TIMEOUT_SECONDS: float = 20.0


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()


def ensure_profile_file(settings: Optional[Settings] = None) -> Path:
    """Copy profile.example.yaml to profile.yaml on first run if missing."""
    cfg = settings or get_settings()
    if not cfg.PROFILE_PATH.exists() and cfg.PROFILE_EXAMPLE_PATH.exists():
        shutil.copyfile(cfg.PROFILE_EXAMPLE_PATH, cfg.PROFILE_PATH)
    return cfg.PROFILE_PATH


def load_profile(settings: Optional[Settings] = None) -> UserProfile:
    """Load and validate user profile from profile.yaml (or example fallback)."""
    cfg = settings or get_settings()
    path = ensure_profile_file(cfg)
    if not path.exists():
        return UserProfile(name="Candidate", home_country="India", location="India")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return UserProfile.model_validate(raw)


def save_profile(profile: UserProfile, settings: Optional[Settings] = None) -> UserProfile:
    """Persist validated UserProfile to profile.yaml."""
    cfg = settings or get_settings()
    data = profile.model_dump(mode="json")
    cfg.PROFILE_PATH.write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return profile
