"""RemoteJobs.org public API. Docs: https://remotejobs.org/developers/api

Terms: keep the job's apply link intact and show a visible link back to RemoteJobs.org.
Limit: about 200 requests per hour per IP.
Jobs carry no expiry or open/closed field (checked 2026-12-24), so freshness relies on `posted_at`
and the optional `--verify-open` link check.
"""

from __future__ import annotations

import logging

from normalize import make_job

log = logging.getLogger(__name__)

NAME = "remotejobs"
JOBS_URL = "https://remotejobs.org/api/v1/jobs"
PAGE_SIZE = 50


def _searches(cfg: dict) -> list[dict]:
    """The list of query-parameter sets to run: one per configured category, then one per search word."""
    searches = [{"category": c} for c in cfg.get("categories", [])]
    searches += [{"q": q} for q in cfg.get("queries", [])]
    return searches or [{"category": "quality-assurance"}]


def fetch(cfg: dict, http) -> list[dict]:
    """Run each configured category and query, paging with limit/offset while `has_more` is true.

    Config: `categories`, `queries`, `max_pages`, `page_size` (the API allows at most 50).
    A search source: it cannot tell us that a job closed.
    """
    max_pages = int(cfg.get("max_pages", 1))
    page_size = min(int(cfg.get("page_size", PAGE_SIZE)), PAGE_SIZE)
    raw: list[dict] = []
    for search in _searches(cfg):
        for page in range(max_pages):
            params = {**search, "limit": page_size, "offset": page * page_size}
            data = http.get_json(JOBS_URL, params=params)
            jobs = data.get("data") or []
            raw.extend(jobs)
            log.debug("remotejobs %s page=%d -> %d jobs", search, page, len(jobs))
            if not jobs or not (data.get("pagination") or {}).get("has_more"):
                break
    return raw


def parse(raw: list[dict]) -> list[dict]:
    """Map RemoteJobs.org records to the shared schema; records without a title or id are skipped.

    The API's normalized `scope` ("worldwide", "africa", ...) is appended to the location text so
    the Kenya classifier can see it. A job counts as remote unless its work arrangement is
    on-site or hybrid.
    """
    jobs = []
    for item in raw:
        if not item.get("id") or not item.get("title"):
            continue
        company = item.get("company") or {}
        normalization = item.get("location_normalization") or {}
        arrangement = normalization.get("work_arrangement")
        location = item.get("location") or ""
        scope = (normalization.get("scope") or "").strip()
        if scope and scope.lower() not in location.lower():
            location = f"{location} ({scope})" if location else scope.capitalize()
        jobs.append(
            make_job(
                source=NAME,
                source_job_id=item["id"],
                company=company.get("name", "") if isinstance(company, dict) else str(company),
                title=item["title"],
                description=item.get("description"),
                location=location,
                remote=arrangement not in ("onsite", "hybrid"),
                apply_url=item.get("apply_url") or item.get("url", ""),
                posted_at=item.get("posted_at"),
            )
        )
    return jobs
