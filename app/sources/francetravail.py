"""France Travail Offres d'emploi v2 OAuth2 API adapter (site_id=62)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


class FranceTravailSource(BaseSource):
    site_id = 62
    site_name = "France Travail"
    docs_url = "https://francetravail.io/"
    required_env = ("FRANCETRAVAIL_CLIENT_ID", "FRANCETRAVAIL_CLIENT_SECRET")

    @staticmethod
    def parse_payload(payload: dict) -> list[JobListing]:
        listings: list[JobListing] = []
        for item in payload.get("resultats", []) or []:
            jid = item.get("id") or ""
            orig = item.get("origineOffre") or {}
            url = orig.get("urlOrigine") or f"https://candidat.francetravail.fr/offres/recherche/detail/{jid}"
            comp = (item.get("entreprise") or {}).get("nom") or ""
            loc = (item.get("lieuTravail") or {}).get("libelle") or "France"
            desc = item.get("description") or ""
            listings.append(
                JobListing(
                    title=item.get("intitule") or "",
                    company=comp,
                    location=loc,
                    country="France",
                    url=url,
                    apply_url=url,
                    source_site="France Travail",
                    source_site_id=62,
                    source_url=url,
                    job_id=jid or None,
                    posted_date=item.get("dateCreation"),
                    snippet=desc[:300],
                    raw_description=desc,
                    language="fr",
                )
            )
        return listings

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
        token_url = "https://entreprise.francetravail.fr/connexion/oauth2/access_token?realm=/partenaire"
        async with gate.global_sem:
            await gate.wait_turn(token_url)
            tok_resp = await client.post(
                token_url,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                data={
                    "grant_type": "client_credentials",
                    "client_id": settings.FRANCETRAVAIL_CLIENT_ID,
                    "client_secret": settings.FRANCETRAVAIL_CLIENT_SECRET,
                    "scope": "api_offresdemploiv2 o2dsoffre",
                },
            )
            tok_resp.raise_for_status()
            token = tok_resp.json()["access_token"]

        body = await self._cached_get(
            "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search",
            client,
            gate,
            cache,
            params={"motsCles": query, "range": f"0-{max(0, min(max_results, 25) - 1)}"},
            headers={"Authorization": f"Bearer {token}"},
        )
        return self.parse_payload(json.loads(body))
