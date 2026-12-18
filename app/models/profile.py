"""Candidate profile models."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator


class LanguageProficiency(BaseModel):
    language: str
    level: str = "fluent"


class EducationProfile(BaseModel):
    degree: str = "B.E."
    branch: str = ""
    college: str = ""
    graduation_year: Optional[int] = None
    cgpa: Optional[float] = None
    tenth_percent: Optional[float] = None
    twelfth_percent: Optional[float] = None
    active_backlogs: int = 0


class UserProfile(BaseModel):
    name: str
    home_country: str = "India"
    location: str = ""
    open_to_relocate: list[str] = Field(default_factory=list)
    open_to_abroad: bool = True
    needs_visa_sponsorship_abroad: bool = True
    work_authorization: list[str] = Field(default_factory=lambda: ["India"])
    languages: list[LanguageProficiency] = Field(default_factory=list)
    education: EducationProfile = Field(default_factory=EducationProfile)
    experience_years: float = 0.0
    target_roles: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)

    @field_validator("skills", mode="before")
    @classmethod
    def flatten_skills(cls, value: Any) -> list[str]:
        """Flatten comma-separated skill strings into a deduplicated list."""
        if not value:
            return []
        if isinstance(value, str):
            items = [value]
        else:
            items = list(value)
        flat: list[str] = []
        seen: set[str] = set()
        for entry in items:
            for part in str(entry).split(","):
                cleaned = part.strip()
                if cleaned and cleaned.lower() not in seen:
                    seen.add(cleaned.lower())
                    flat.append(cleaned)
        return flat
