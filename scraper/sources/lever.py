"""Lever Postings API (public, per company). Docs: https://github.com/lever/postings-api

A board source, like Greenhouse: each company lists only its open postings, so a posting that
vanishes from a company that answered has closed. Companies on Lever's EU region use a different
host (`region: eu` in the config). Matched on the title only.
"""

from __future__ import annotations

import logging

from normalize import make_job

log = logging.getLogger(__name__)

NAME = "lever"
HOSTS = {"global": "https://api.lever.co", "eu": "https://api.eu.lever.co"}
# Lever sends ISO country codes; spell out the ones the fit rules look for by name.
COUNTRY_NAMES = {"KE": "Kenya", "NG": "Nigeria", "ZA": "South Africa", "UG": "Uganda", "TZ": "Tanzania", "RW": "Rwanda", "GH": "Ghana"}


def postings_url(company: dict) -> str:
    """The postings endpoint of one company, on the global or EU host depending on its `region`."""
    host = HOSTS.get(company.get("region", "global"), HOSTS["global"])
    return f"{host}/v0/postings/{company['token']}"


def enabled_companies(cfg: dict) -> list[dict]:
    """The configured companies, minus any marked `enabled: false`."""
    return [c for c in cfg.get("companies", []) if c.get("enabled", True)]


def fetch_with_status(cfg: dict, http) -> tuple[list[dict], set[str]]:
    """Raw postings plus the tokens of companies that answered (see greenhouse.fetch_with_status)."""
    raw: list[dict] = []
    ok_tokens: set[str] = set()
    for company in enabled_companies(cfg):
        token = company["token"]
        try:
            data = http.get_json(postings_url(company), params={"mode": "json"})
        except Exception as exc:  # one bad token must not stop the other companies
            log.error("lever company %r failed: %s", token, exc)
            continue
        if not isinstance(data, list):
            log.error("lever company %r returned %s, not a list", token, type(data).__name__)
            continue
        ok_tokens.add(token)
        for posting in data:
            posting["_company"] = company.get("company") or token
            posting["_board"] = token
        raw.extend(data)
        log.debug("lever %s -> %d postings", token, len(data))
    return raw, ok_tokens


def fetch(cfg: dict, http) -> list[dict]:
    """Raw postings only, for callers that do not need to know which companies answered."""
    return fetch_with_status(cfg, http)[0]


def _description_html(item: dict) -> str:
    """Join the intro, the bulleted sections, and the closing text into one HTML string."""
    parts = [item.get("description") or ""]
    for section in item.get("lists") or []:
        parts.append(f"<h3>{section.get('text', '')}</h3><ul>{section.get('content', '')}</ul>")
    parts.append(item.get("additional") or "")
    html = "".join(parts).strip()
    return html or item.get("descriptionPlain", "")


def _location(item: dict) -> str:
    """Main location, then any other listed locations and the country code it does not already mention."""
    categories = item.get("categories") or {}
    parts: list[str] = []
    country = COUNTRY_NAMES.get(item.get("country") or "", item.get("country"))
    for name in [categories.get("location"), *(categories.get("allLocations") or []), country]:
        name = (name or "").strip()
        if name and not any(name.lower() in part.lower() for part in parts):
            parts.append(name)
    return "; ".join(parts)


def parse(raw: list[dict]) -> list[dict]:
    """Map Lever postings to the shared schema; postings without a title or id are skipped.

    A posting counts as remote when its workplace type is "remote" or its location says so.
    `createdAt` (Unix milliseconds) is the posted date.
    """
    jobs = []
    for item in raw:
        if not item.get("id") or not item.get("text"):
            continue
        location = _location(item)
        workplace = (item.get("workplaceType") or "").lower()
        jobs.append(
            make_job(
                source=NAME,
                source_job_id=item["id"],
                company=item.get("_company", ""),
                title=item["text"],
                description=_description_html(item),
                location=location,
                remote=workplace == "remote" or "remote" in location.lower(),
                apply_url=item.get("hostedUrl") or item.get("applyUrl", ""),
                posted_at=item.get("createdAt"),
                board=item.get("_board"),
            )
        )
    return jobs
