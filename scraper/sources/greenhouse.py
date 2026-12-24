"""Greenhouse Job Board API (public, per company). Docs: https://developers.greenhouse.io/job-board.html

A board source: each company has its own board (identified by a token) that lists only its open
jobs. That makes it possible to detect closed jobs: one that disappears from a board that answered
has closed. Board jobs are matched on the title only, because a company board lists every role and
nearly every engineering description mentions "testing".
"""

from __future__ import annotations

import logging

from normalize import make_job

log = logging.getLogger(__name__)

NAME = "greenhouse"
BOARD_URL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"


def board_url(token: str) -> str:
    """The jobs endpoint of one company's board."""
    return BOARD_URL.format(token=token)


def enabled_boards(cfg: dict) -> list[dict]:
    """The configured boards, minus any marked `enabled: false`."""
    return [b for b in cfg.get("boards", []) if b.get("enabled", True)]


def fetch_with_status(cfg: dict, http) -> tuple[list[dict], set[str]]:
    """Raw jobs plus the tokens of boards that answered. A board lists only open jobs, so a stored
    job missing from a board that answered has closed."""
    raw: list[dict] = []
    ok_tokens: set[str] = set()
    for board in enabled_boards(cfg):
        token = board["token"]
        try:
            data = http.get_json(board_url(token), params={"content": "true"})
        except Exception as exc:  # one bad token must not stop the other boards
            log.error("greenhouse board %r failed: %s", token, exc)
            continue
        ok_tokens.add(token)
        jobs = data.get("jobs") or []
        for job in jobs:
            job["_company"] = board.get("company") or job.get("company_name") or token
            job["_board"] = token
        raw.extend(jobs)
        log.debug("greenhouse %s -> %d jobs", token, len(jobs))
    return raw, ok_tokens


def fetch(cfg: dict, http) -> list[dict]:
    """Raw jobs only, for callers that do not need to know which boards answered."""
    return fetch_with_status(cfg, http)[0]


def _location(item: dict) -> str:
    """`location.name` plus any office names it does not already mention (offices come with content=true)."""
    location = ((item.get("location") or {}).get("name") or "").strip()
    extra = []
    for office in item.get("offices") or []:
        name = (office.get("name") or "").strip()
        if name and name.lower() not in location.lower() and name not in extra:
            extra.append(name)
    return "; ".join([location, *extra]) if location else "; ".join(extra)


def parse(raw: list[dict]) -> list[dict]:
    """Map Greenhouse records to the shared schema; records without a title or id are skipped.

    Greenhouse has no remote flag, so a job counts as remote when "remote" appears in its location
    or title. `first_published` is the posted date: `updated_at` changes whenever anyone edits an
    old posting, which would make stale jobs look new.
    """
    jobs = []
    for item in raw:
        if not item.get("id") or not item.get("title"):
            continue
        location = _location(item)
        jobs.append(
            make_job(
                source=NAME,
                source_job_id=item["id"],
                company=item.get("_company") or item.get("company_name", ""),
                title=item["title"],
                description=item.get("content"),
                location=location,
                remote="remote" in f"{location} {item['title']}".lower(),
                apply_url=item.get("absolute_url", ""),
                # Not `updated_at`: any edit to an old posting would make it look new.
                posted_at=item.get("first_published"),
                board=item.get("_board"),
            )
        )
    return jobs
