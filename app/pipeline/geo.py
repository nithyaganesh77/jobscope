"""Country, region and city matching shared by the filters and eligibility checks."""

from __future__ import annotations

import re
from typing import Iterable, Optional

_COUNTRY_ALIASES: dict[str, tuple[str, ...]] = {
    "india": ("in", "ind", "bharat"),
    "united states": ("us", "usa", "u.s", "u.s.", "u.s.a", "u.s.a.", "united states of america", "america"),
    "united kingdom": ("uk", "u.k", "u.k.", "gb", "gbr", "great britain", "britain", "england", "scotland", "wales"),
    "germany": ("de", "deu", "deutschland"),
    "france": ("fr", "fra"),
    "netherlands": ("nl", "nld", "the netherlands", "holland"),
    "canada": ("ca", "can"),
    "australia": ("au", "aus"),
    "singapore": ("sg", "sgp"),
    "ireland": ("ie", "irl"),
    "sweden": ("se", "swe", "sverige"),
    "norway": ("no", "nor", "norge"),
    "denmark": ("dk", "dnk"),
    "finland": ("fi", "fin"),
    "switzerland": ("ch", "che"),
    "austria": ("at", "aut"),
    "spain": ("es", "esp"),
    "portugal": ("pt", "prt"),
    "italy": ("it", "ita"),
    "poland": ("pl", "pol"),
    "belgium": ("be", "bel"),
    "japan": ("jp", "jpn"),
    "united arab emirates": ("ae", "are", "uae", "u.a.e"),
    "new zealand": ("nz", "nzl"),
    "brazil": ("br", "bra"),
    "mexico": ("mx", "mex"),
    "philippines": ("ph", "phl", "the philippines"),
    "indonesia": ("id", "idn"),
    "malaysia": ("my", "mys"),
    "south africa": ("za", "zaf"),
    "south korea": ("korea", "republic of korea"),
    "czech republic": ("czechia",),
    "turkey": ("türkiye", "turkiye"),
    # Known by name only. Georgia is left out because it is also a US state
    **{
        name: ()
        for name in (
            "albania", "algeria", "argentina", "armenia", "azerbaijan", "bahrain", "bangladesh", "belarus", "bolivia",
            "bosnia and herzegovina", "bulgaria", "cambodia", "chile", "china", "colombia", "costa rica", "croatia", "cuba",
            "cyprus", "ecuador", "egypt", "el salvador", "estonia", "ethiopia", "ghana", "greece", "guatemala", "honduras",
            "hong kong", "hungary", "iceland", "iran", "iraq", "israel", "jordan", "kazakhstan", "kenya", "kuwait", "latvia",
            "lithuania", "luxembourg", "malta", "moldova", "morocco", "nepal", "nicaragua", "nigeria", "oman", "pakistan",
            "paraguay", "peru", "qatar", "romania", "russia", "saudi arabia", "serbia", "slovakia", "slovenia", "sri lanka",
            "taiwan", "thailand", "tunisia", "uganda", "ukraine", "uruguay", "uzbekistan", "venezuela", "vietnam",
        )
    },
}
_TO_COUNTRY = {alias: name for name, aliases in _COUNTRY_ALIASES.items() for alias in (name, *aliases)}

_EUROPE = {
    "united kingdom", "germany", "france", "netherlands", "ireland", "sweden", "norway", "denmark", "finland",
    "switzerland", "austria", "spain", "portugal", "italy", "poland", "belgium",
}
_ASIA = {"india", "singapore", "japan", "philippines", "indonesia", "malaysia", "united arab emirates"}
_REGIONS: dict[str, set[str]] = {
    "south asia": {"india"},
    "southeast asia": {"singapore", "philippines", "indonesia", "malaysia"},
    "asia pacific": _ASIA | {"australia", "new zealand"},
    "asia-pacific": _ASIA | {"australia", "new zealand"},
    "apac": _ASIA | {"australia", "new zealand"},
    "asia": _ASIA,
    "european union": _EUROPE - {"united kingdom", "norway", "switzerland"},
    "eu": _EUROPE - {"united kingdom", "norway", "switzerland"},
    "eea": _EUROPE - {"united kingdom", "switzerland"},
    "europe": _EUROPE,
    "emea": _EUROPE | {"united arab emirates", "south africa"},
    "middle east": {"united arab emirates"},
    "africa": {"south africa"},
    "north america": {"united states", "canada", "mexico"},
    "latin america": {"brazil", "mexico"},
    "latam": {"brazil", "mexico"},
    "south america": {"brazil"},
    "americas": {"united states", "canada", "mexico", "brazil"},
    "oceania": {"australia", "new zealand"},
}
_WORLDWIDE = re.compile(r"\b(?:world\s?wide|anywhere|global(?:ly)?|any country|all countries|international)\b")

_CITY_ALIASES = {
    "bangalore": "bengaluru",
    "bombay": "mumbai",
    "madras": "chennai",
    "gurgaon": "gurugram",
    "new delhi": "delhi",
    "trivandrum": "thiruvananthapuram",
    "cochin": "kochi",
    "poona": "pune",
    "calcutta": "kolkata",
}


def _has(term: str, text: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text) is not None


def normalize_country(value: Optional[str]) -> str:
    """Map codes, aliases and 'City, Country' strings to one lowercase country name."""
    low = re.sub(r"\s+", " ", (value or "").strip().lower())
    if not low:
        return ""
    if low in _TO_COUNTRY:
        return _TO_COUNTRY[low]
    last = low.rsplit(",", 1)[-1].strip()
    return _TO_COUNTRY.get(last, last)


def normalize_city_text(value: str) -> str:
    low = re.sub(r"\s+", " ", (value or "").lower())
    for old, new in _CITY_ALIASES.items():
        low = re.sub(rf"\b{old}\b", new, low)
    return low


def countries_in(text: str) -> set[str]:
    """Countries named in free text. Two-letter codes only count as a whole comma-separated part."""
    low = (text or "").lower()
    found = {
        name
        for name, aliases in _COUNTRY_ALIASES.items()
        if any(_has(a, low) for a in (name, *aliases) if len(a) > 3 or a in ("usa", "uae", "u.s", "u.k"))
    }
    parts = [p for p in re.split(r"[,;/|()]", text or "") if p.strip()]
    for part in parts:
        token = part.strip()
        # "San Francisco, CA" and "Gary, IN" are US states, so these codes only count on their own
        if len(parts) > 1 and token.lower() in ("ca", "in", "id", "de", "co", "ar", "pa"):
            continue
        if token.lower() in _TO_COUNTRY:
            found.add(_TO_COUNTRY[token.lower()])
        # "US only" / "remote - UK": upper-case codes are safe to read as countries
        for code in re.findall(r"\b(?:US|UK|UAE|EU)\b", token):
            if code.lower() in _TO_COUNTRY:
                found.add(_TO_COUNTRY[code.lower()])
    return found


def open_to_country(restrictions: Iterable[str], country: str) -> Optional[bool]:
    """Is a list of allowed places open to `country`? None when nothing in it is recognised as a place."""
    home = normalize_country(country)
    items = [str(r).strip() for r in restrictions if r and str(r).strip()]
    if not items or not home:
        return None
    recognised = False
    for item in items:
        low = item.lower()
        if _WORLDWIDE.search(low) or _has(home, low) or home in countries_in(item):
            return True
        for region, members in _REGIONS.items():
            if _has(region, low):
                recognised = True
                if home in members:
                    return True
        if countries_in(item):
            recognised = True
    return False if recognised else None


_ONLY = re.compile(
    r"\b(?:([a-z][a-z .&/,-]{1,60}?)[\s-]+only\b|only\s+(?:open\s+to|for|in|from)\s+([a-z][a-z .&/,-]{1,60}))"
)


def explicitly_closed_to(text: str, country: str) -> bool:
    """True for wording such as 'US only' or 'Oceania Only' that leaves `country` out."""
    low = re.sub(r"\s+", " ", (text or "").lower())
    for match in _ONLY.finditer(low):
        place = " ".join((match.group(1) or match.group(2) or "").split()[-4:])
        # Upper-case short codes so "us" the country isn't confused with "us" the pronoun elsewhere
        place = re.sub(r"\b(us|uk|eu|uae)\b", lambda m: m.group(1).upper(), place)
        if open_to_country([place], country) is False:
            return True
    return False


def matches_location(
    location_text: str,
    country: Optional[str],
    wanted_places: list[str],
    wanted_countries: list[str],
    is_remote: bool = False,
) -> bool:
    """Apply the user's city and country filters. Unknown locations pass, so nothing is hidden by missing data."""
    cities = [normalize_city_text(p).strip() for p in wanted_places if p and p.strip()]
    wants_remote = "remote" in cities
    cities = [c for c in cities if c != "remote"]
    countries = {normalize_country(c) for c in wanted_countries if c and c.strip()}
    # A country typed into the city box still works as a country
    for c in list(cities):
        if c in _COUNTRY_ALIASES:
            countries.add(c)
            cities.remove(c)
    if not cities and not countries:
        return is_remote or not wants_remote or not location_text.strip() or "remote" in location_text.lower()

    text = normalize_city_text(location_text)
    found = countries_in(location_text)
    if country and country.strip():
        found.add(normalize_country(country))

    if is_remote or "remote" in text:
        if wants_remote or not found or _WORLDWIDE.search(text):
            return True
        if not countries:
            return True  # only cities given: a remote job can be done from them unless another rule rejects it
        return any(open_to_country([text, country or ""], c) for c in countries)

    if any(_has(c, text) for c in cities):
        return True
    if cities:
        # Only a country is known: keep it if it is a wanted country, or none was named
        bare = re.sub(r"[^a-z]+", " ", text).strip()
        only_country = not bare or bare in _TO_COUNTRY
        return only_country and (not found or not countries or bool(found & countries))
    return not found or bool(found & countries)
