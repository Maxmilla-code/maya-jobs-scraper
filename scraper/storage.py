"""Read, merge and write data/jobs.json, the only file the scraper and the viewer share.

The central rule: **a stored job is never overwritten and never deleted.** Its `id`, `status`,
`first_seen_at` and fit fields are written once, when the job is added. A later scrape may touch
only the three liveness fields (LIVENESS_FIELDS), and nothing but the fit fields changes on
--rescore. That is what lets your saved and skipped choices survive every run.

The file is a JSON object: {"updated_at", "count", "max_age_days", "jobs": [...]}. Older files
that were a bare list are still read.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Iterable

from normalize import FitProfile, canonical_url, enrich_job, now_iso

# The only fields a later scrape may change on a stored job. Everything else, including
# status, id, first_seen_at and the fit fields, is written once when the job is added.
LIVENESS_FIELDS = ("last_seen_at", "expires_at", "closed_at")


def load(path: Path) -> list[dict]:
    """The stored jobs, or an empty list when the file does not exist yet."""
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, list):
        return data
    return list(data.get("jobs", []))


def load_meta(path: Path) -> dict:
    """Top-level fields of jobs.json other than the job list (updated_at, max_age_days)."""
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if k not in ("jobs", "count")}


def _refresh(stored: dict, seen: dict) -> dict:
    """Copy of `stored` updated from a fresh sighting of the same job: liveness fields only."""
    refreshed = dict(stored)
    refreshed["last_seen_at"] = seen.get("last_seen_at") or now_iso()
    if seen.get("expires_at"):
        refreshed["expires_at"] = seen["expires_at"]
    refreshed["closed_at"] = None
    return refreshed


def merge(existing: list[dict], incoming: Iterable[dict]) -> tuple[list[dict], list[dict]]:
    """Append jobs not already stored (by id or canonical apply URL). A job that is already stored only
    gets its liveness fields refreshed: last_seen_at, expires_at, and closed_at cleared.

    Duplicates are caught two ways: the same source id, or the same apply link once tracking
    parameters are removed (the same job can arrive from two sources). Duplicates inside the
    incoming batch are caught too.

    Returns (all jobs in order, only the newly added ones). The inputs are not modified.
    """
    merged = list(existing)
    index_by_id = {job["id"]: i for i, job in enumerate(merged)}
    index_by_url = {canonical_url(job.get("apply_url")): i for i, job in enumerate(merged)}
    index_by_url.pop("", None)
    added: list[dict] = []
    for job in incoming:
        url = canonical_url(job.get("apply_url"))
        index = index_by_id.get(job["id"])
        if index is None and url:
            index = index_by_url.get(url)
        if index is not None:
            merged[index] = _refresh(merged[index], job)
            continue
        merged.append(job)
        added.append(job)
        index_by_id[job["id"]] = len(merged) - 1
        if url:
            index_by_url[url] = len(merged) - 1
    return merged, added


def mark_closed(
    existing: list[dict],
    source: str,
    ok_boards: set[str],
    seen_ids: set[str],
    now: str,
    board_by_company: dict[str, str] | None = None,
) -> tuple[list[dict], int, int]:
    """For a board source (Greenhouse, Lever): a stored job from a board that answered this run but no
    longer lists it gets closed_at; one that is listed again has closed_at cleared.
    Returns (jobs, closed count, reopened count). Jobs from boards that failed are left alone.

    Args:
        existing: the stored jobs.
        source: "greenhouse" or "lever"; jobs of other sources are never touched.
        ok_boards: tokens of the boards that returned a valid answer this run.
        seen_ids: ids of every job those boards listed (before any title filtering).
        now: timestamp written to `closed_at`.
        board_by_company: company name -> token, for jobs stored before the `board` field existed.

    Why `ok_boards` matters: a board that timed out must not look like a board with no jobs, or one
    network blip would mark every job on it closed.
    """
    board_by_company = board_by_company or {}
    jobs, closed, reopened = [], 0, 0
    for job in existing:
        board = job.get("board") or board_by_company.get(job.get("company", ""))
        if job.get("source") != source or board not in ok_boards:
            jobs.append(job)
            continue
        listed = job["id"] in seen_ids
        if not listed and not job.get("closed_at"):
            job = {**job, "closed_at": now}
            closed += 1
        elif listed and job.get("closed_at"):
            job = {**job, "closed_at": None}
            reopened += 1
        jobs.append(job)
    return jobs, closed, reopened


def rescore(jobs: Iterable[dict], profile: FitProfile | None = None) -> list[dict]:
    """Recompute only the fit fields of stored jobs. Order, id, status and first_seen_at stay as they were."""
    return [enrich_job(job, profile) for job in jobs]


def save(path: Path, jobs: list[dict], updated_at: str | None = None, max_age_days: float | None = None) -> None:
    """Write atomically so a crash mid-write never leaves a broken jobs.json."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"updated_at": updated_at or now_iso(), "count": len(jobs)}
    if max_age_days is not None:
        payload["max_age_days"] = max_age_days
    payload["jobs"] = jobs
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".jobs-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
