"""Himalayas Remote Jobs API. Docs: https://himalayas.app/docs/remote-jobs-api

Terms: apply links must use `applicationLink`, and the viewer must credit Himalayas visibly.
"""

from __future__ import annotations

import logging
import os

from normalize import make_job

log = logging.getLogger(__name__)

NAME = "himalayas"
SEARCH_URL = "https://himalayas.app/jobs/api/search"


def fetch(cfg: dict, http) -> list[dict]:
    """Search the API once per configured query, paging until the results run out or `max_pages` is hit.

    Config: `queries` (search words), `max_pages` (20 results per page), `country` (optional).
    An API key in the HIMALAYAS_API_KEY environment variable is sent when present (higher limits).
    Returns the raw job records; a failed request raises and is handled by the pipeline.
    This is a search source: it returns one slice of the market, so it cannot tell us a job closed.
    """
    key = os.environ.get("HIMALAYAS_API_KEY")
    headers = {"Authorization": f"Bearer {key}"} if key else None
    max_pages = int(cfg.get("max_pages", 1))
    # `country` limits results to jobs a resident of that country may apply for (worldwide jobs included).
    country = {"country": cfg["country"]} if cfg.get("country") else {}
    raw: list[dict] = []
    for query in cfg.get("queries", ["QA"]):
        for page in range(1, max_pages + 1):
            data = http.get_json(SEARCH_URL, params={"q": query, "page": page, **country}, headers=headers)
            jobs = data.get("jobs") or []
            raw.extend(jobs)
            log.debug("himalayas q=%r page=%d -> %d jobs", query, page, len(jobs))
            total = data.get("totalCount") or 0
            if not jobs or page * len(jobs) >= total:
                break
    return raw


def parse(raw: list[dict]) -> list[dict]:
    """Map Himalayas records to the shared schema; records without a title or id are skipped.

    `locationRestrictions` (the countries a worker must live in) becomes both the `location` text
    and the structured `location_restrictions`, which the Kenya classifier trusts. `seniority` is
    kept for the entry-level classifier. `expiryDate` is Unix seconds, so a Himalayas job can say
    exactly when it stops accepting applications.
    """
    jobs = []
    for item in raw:
        source_id = item.get("guid") or item.get("applicationLink")
        if not source_id or not item.get("title"):
            continue
        restrictions = item.get("locationRestrictions") or []
        jobs.append(
            make_job(
                source=NAME,
                source_job_id=source_id,
                company=item.get("companyName", ""),
                title=item["title"],
                description=item.get("description") or item.get("excerpt"),
                location=", ".join(restrictions) if restrictions else "Worldwide",
                remote=True,
                apply_url=item.get("applicationLink") or item.get("guid", ""),
                posted_at=item.get("pubDate"),
                seniority=item.get("seniority"),
                location_restrictions=restrictions,
                expires_at=item.get("expiryDate"),  # Unix seconds
            )
        )
    return jobs
