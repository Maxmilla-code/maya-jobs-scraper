"""Command-line entry point and orchestration for the job pipeline.

One run does this, per enabled source in config/sources.yaml:

    fetch (network) -> parse (pure) -> title filter -> fit score -> drop rules -> merge into data/jobs.json

A failing source is logged and skipped; the others still run. The same file also holds the
maintenance commands: --rescore, --verify-open, --check-tokens and --check-careers.

This module only wires things together. The rules live elsewhere:
    normalize.py   job schema, title filter, fit scoring, freshness (is a job recent and open?)
    storage.py     reading, merging and atomically writing data/jobs.json
    http_client.py polite HTTP (clear User-Agent, at least 1 second between requests to a host)
    sources/       one module per job source: fetch() does I/O, parse() is a pure function

Usage:
    python scraper/scraper.py                  # run all enabled sources
    python scraper/scraper.py --only lever     # run selected sources
    python scraper/scraper.py --report         # also print what was kept and dropped per source
    python scraper/scraper.py --keep-all       # keep jobs that are senior or not open to Kenya (debugging)
    python scraper/scraper.py --rescore        # recompute fit fields of stored jobs, nothing else changes
    python scraper/scraper.py --verify-open    # GET recent apply links; 404/410 marks a job closed
    python scraper/scraper.py --check-tokens   # verify Greenhouse and Lever tokens
    python scraper/scraper.py --check-careers  # verify the Kenyan career-page links, write data/kenya_careers.json
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

SCRAPER_DIR = Path(__file__).resolve().parent
ROOT = SCRAPER_DIR.parent
if str(SCRAPER_DIR) not in sys.path:
    sys.path.insert(0, str(SCRAPER_DIR))

import yaml  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

import storage  # noqa: E402
from http_client import DEFAULT_USER_AGENT, HttpClient  # noqa: E402
from normalize import (  # noqa: E402
    build_profile,
    enrich_job,
    filter_jobs,
    has_fit_config,
    is_active,
    is_expired,
    is_recent,
    job_age_days,
    match_title,
    now_iso,
)
from sources import REGISTRY, greenhouse, lever  # noqa: E402

log = logging.getLogger("scraper")
STRONG_SCORE = 60  # same threshold as the viewer's "Strong matches only" chip
# Sites that refuse automated requests still have the page; only 404s and errors mean a stale link.
BOT_BLOCK_STATUSES = {401, 403, 429}


def load_yaml(path: Path) -> dict:
    """Read a YAML config file. An empty file gives an empty dict instead of None."""
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def build_client(settings: dict) -> HttpClient:
    """Create the shared HTTP client from the `settings` block of sources.yaml.

    If the SCRAPER_CONTACT environment variable is set (the scheduled workflow sets it to the repo
    URL), it is appended to the User-Agent so a site owner can tell who is calling. The delay
    between requests to one host can be raised in the config but never lowered below 1 second.
    """
    user_agent = settings.get("user_agent", DEFAULT_USER_AGENT)
    contact = os.environ.get("SCRAPER_CONTACT")
    if contact:
        user_agent = f"{user_agent} (+{contact})"
    return HttpClient(
        user_agent=user_agent,
        min_interval=max(1.0, float(settings.get("min_interval_seconds", 1.0))),
        timeout=float(settings.get("timeout_seconds", 15)),
    )


def select_jobs(
    parsed: list[dict],
    profile,
    keep_all: bool = False,
    max_age_days: float | None = None,
    now: datetime | None = None,
) -> tuple[list[dict], dict]:
    """Decide which parsed jobs of one source are worth storing.

    Steps, in order: keep jobs whose title matches a target title, add the fit fields to them,
    drop jobs that are senior (`entry_level == "no"`), then drop jobs closed to Kenya
    (`kenya_eligible == "no"`), then, only when `max_age_days` is given, drop jobs past their
    expiry date and jobs posted longer ago than that. "Unknown" is never a reason to drop.

    Args:
        parsed: jobs from a source's `parse()`.
        profile: the compiled keyword profile (see normalize.build_profile).
        keep_all: keep every title match anyway (debugging); the counts are unchanged.
        max_age_days: freshness window; None turns the age and expiry drops off.
        now: the current time, passed in so tests are deterministic.

    Returns:
        (kept jobs, counts). `counts` always has matched, dropped_senior, dropped_location and
        kept, plus dropped_old and dropped_expired when `max_age_days` is given. A job is counted
        in only one dropped_* bucket.
    """
    matched = [enrich_job(job, profile) for job in parsed if match_title(job, profile)]
    senior = [job for job in matched if job["entry_level"] == "no"]
    blocked = [job for job in matched if job["entry_level"] != "no" and job["kenya_eligible"] == "no"]
    fit = [job for job in matched if job["entry_level"] != "no" and job["kenya_eligible"] != "no"]
    counts = {"matched": len(matched), "dropped_senior": len(senior), "dropped_location": len(blocked)}
    if max_age_days is not None:
        now = now or datetime.now(timezone.utc)
        expired = [job for job in fit if is_expired(job, now)]
        old = [job for job in fit if not is_expired(job, now) and not is_recent(job, max_age_days, now)]
        fit = [job for job in fit if is_active(job, now, max_age_days)]
        counts.update(dropped_old=len(old), dropped_expired=len(expired))
    kept = matched if keep_all else fit
    counts["kept"] = len(kept)
    return kept, counts


def _board_names(cfg: dict) -> dict[str, str]:
    """Company display name -> board token, for stored jobs saved before the `board` field existed."""
    entries = (cfg or {}).get("boards") or (cfg or {}).get("companies") or []
    return {e.get("company") or e["token"]: e["token"] for e in entries}


def scrape(
    sources_cfg: dict,
    keywords_cfg: dict,
    data_path: Path,
    http,
    only: list[str] | None = None,
    keep_all: bool = False,
    max_age_days: float | None = None,
    now: datetime | None = None,
) -> dict:
    """Run the whole pipeline once and write data/jobs.json.

    Flat `keywords` configs keep the original keyword filter; grouped `title_keywords` configs
    use fit scoring. With max_age_days, only jobs posted within that many days (and not expired)
    are added.

    The order matters:
      1. Every enabled source is fetched and filtered. One that raises is recorded as an error
         and skipped.
      2. Board sources (Greenhouse, Lever) list only open jobs, so a stored job that a board
         which answered no longer lists is marked closed. The check uses every parsed job id
         (before the title filter), and a board that failed is never treated as empty.
      3. New jobs are merged in and the file is saved atomically.

    Args:
        sources_cfg / keywords_cfg: parsed sources.yaml and keywords.yaml.
        data_path: the jobs.json to read and rewrite.
        http: an HttpClient (a fake in tests).
        only: run just these source names.
        keep_all: see select_jobs.
        max_age_days: freshness window, written into jobs.json for the viewer.
        now: the current time, passed in so tests are deterministic.

    Returns:
        {"sources": per-source summary, "added": new job count, "total": jobs now stored}.
    """
    keywords = keywords_cfg.get("keywords") or []
    default_fields = keywords_cfg.get("match_fields") or ["title", "description"]
    profile = build_profile(keywords_cfg) if has_fit_config(keywords_cfg) else None
    now = now or datetime.now(timezone.utc)
    now_text = now.replace(microsecond=0).isoformat()
    existing = storage.load(data_path)
    found: list[dict] = []
    summary: dict[str, dict] = {}
    board_checks: list[tuple[str, set[str], set[str], dict[str, str]]] = []

    for name, cfg in (sources_cfg.get("sources") or {}).items():
        if only and name not in only:
            continue
        if not (cfg or {}).get("enabled", False):
            continue
        module = REGISTRY.get(name)
        if module is None:
            log.error("Unknown source %r in config, skipping", name)
            continue
        started = time.monotonic()
        try:
            if hasattr(module, "fetch_with_status"):
                raw, ok_boards = module.fetch_with_status(cfg, http)
            else:
                raw, ok_boards = module.fetch(cfg, http), None
            parsed = module.parse(raw)
            # Stamp every job with this run's time so first_seen_at and last_seen_at agree with `now`.
            for job in parsed:
                job["first_seen_at"] = job["last_seen_at"] = now_text
            if profile is None:
                kept = filter_jobs(parsed, keywords, cfg.get("match_fields") or default_fields)
                counts = {"matched": len(kept)}
            else:
                kept, counts = select_jobs(parsed, profile, keep_all, max_age_days, now)
        except Exception as exc:  # one failing source must not stop the rest
            log.error("Source %s failed: %s", name, exc, exc_info=log.isEnabledFor(logging.DEBUG))
            summary[name] = {"error": str(exc)}
            continue
        if ok_boards is not None:
            board_checks.append((name, ok_boards, {job["id"] for job in parsed}, _board_names(cfg)))
        found.extend(kept)
        summary[name] = {"fetched": len(raw), **counts, "seconds": round(time.monotonic() - started, 1)}

    for name, ok_boards, seen_ids, board_by_company in board_checks:
        existing, closed, reopened = storage.mark_closed(existing, name, ok_boards, seen_ids, now_text, board_by_company)
        summary[name].update(closed=closed, reopened=reopened)

    merged, added = storage.merge(existing, found)
    storage.save(data_path, merged, now_text, max_age_days)
    for job in added:
        summary.setdefault(job["source"], {}).setdefault("added", 0)
        summary[job["source"]]["added"] += 1
    return {"sources": summary, "added": len(added), "total": len(merged)}


def rescore_file(keywords_cfg: dict, data_path: Path) -> dict:
    """Recompute the fit fields of every stored job and save; the file's updated_at stays the last scrape time.

    Use this after editing keywords.yaml. No network access, and no job is deleted: jobs that now
    score 0 stay in the file and the viewer hides them. Returns counts: total, dropped (score 0),
    strong (at or above STRONG_SCORE) and weak.
    """
    jobs = storage.load(data_path)
    meta = storage.load_meta(data_path)
    rescored = storage.rescore(jobs, build_profile(keywords_cfg))
    storage.save(data_path, rescored, meta.get("updated_at"), meta.get("max_age_days"))
    levels = {}
    for job in rescored:
        key = "dropped" if job["fit_score"] == 0 else ("strong" if job["fit_score"] >= STRONG_SCORE else "weak")
        levels[key] = levels.get(key, 0) + 1
    return {"total": len(rescored), **levels}


def check_careers(careers_cfg: dict, http, out_path: Path) -> list[dict]:
    """GET each career page once (no parsing) and record whether it answers. Writes the list for the viewer.

    Career pages are only link-checked, never scraped: most of these employers use applicant
    tracking systems with no public API, and some terms of service forbid scraping. A 401, 403 or
    429 counts as `ok` because the site is refusing a bot, not missing the page.
    """
    results = []
    for entry in careers_cfg.get("employers") or []:
        try:
            resp = http.get(entry["url"], headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})
            status = resp.status_code
            ok = status < 400 or status in BOT_BLOCK_STATUSES
        except Exception as exc:
            status, ok = f"error: {exc.__class__.__name__}", False
        results.append({
            "name": entry["name"],
            "url": entry["url"],
            "category": entry.get("category", "other"),
            "ok": ok,
            "status": status,
        })
        print(f"{'OK ' if ok else 'BAD'}  {entry['name']:<14} status={status}  {entry['url']}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"checked_at": now_iso(), "employers": results}
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return results


# --verify-open settings. Only the two search sources are checked: the board sources already
# report closed jobs (they stop listing them). The cap keeps one run to about a minute.
VERIFY_SOURCES = ("himalayas", "remotejobs")
VERIFY_LIMIT = 60
CLOSED_STATUSES = {404, 410}  # "gone". Anything else, 403 included, still counts as open.


def verify_open(
    jobs: list[dict],
    http,
    now: datetime,
    max_age_days: float,
    limit: int = VERIFY_LIMIT,
) -> tuple[list[dict], dict]:
    """GET the apply link of recent, open, scored search-API jobs (newest first, at most `limit`).
    404 or 410 marks the job closed; anything else, including bot blocks and errors, changes nothing.
    The page content is never read.

    Returns a new list (the input is not modified) and counts: checked, closed, open, errors.
    """
    now_text = now.replace(microsecond=0).isoformat()
    candidates = [
        i for i, job in enumerate(jobs)
        if job.get("source") in VERIFY_SOURCES
        and job.get("apply_url")
        and job.get("fit_score", 1) > 0
        and is_active(job, now, max_age_days)
    ]
    candidates.sort(key=lambda i: job_age_days(jobs[i], now) or 0)  # newest first
    jobs = list(jobs)
    counts = {"checked": 0, "closed": 0, "open": 0, "errors": 0}
    for i in candidates[:limit]:
        counts["checked"] += 1
        try:
            resp = http.get(jobs[i]["apply_url"], headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})
        except Exception as exc:
            log.warning("Could not check %s: %s", jobs[i]["apply_url"], exc)
            counts["errors"] += 1
            continue
        if resp.status_code in CLOSED_STATUSES:
            jobs[i] = {**jobs[i], "closed_at": now_text}
            counts["closed"] += 1
        else:
            counts["open"] += 1
    return jobs, counts


def verify_file(data_path: Path, http, max_age_days: float, now: datetime | None = None) -> dict:
    """Run verify_open on data/jobs.json and save the result, keeping updated_at and max_age_days."""
    jobs = storage.load(data_path)
    meta = storage.load_meta(data_path)
    checked, counts = verify_open(jobs, http, now or datetime.now(timezone.utc), max_age_days)
    storage.save(data_path, checked, meta.get("updated_at"), meta.get("max_age_days", max_age_days))
    return counts


# Columns of the --report table, in order. A source that did not report a column shows 0.
REPORT_COLUMNS = (
    "fetched", "matched", "dropped_senior", "dropped_location", "dropped_old", "dropped_expired",
    "kept", "added", "closed",
)


def format_report(sources: dict) -> str:
    """Render the per-source summary from scrape() as a text table with one column per REPORT_COLUMNS entry.

    A source that failed shows its error message instead of numbers.
    """
    header = f"{'source':<11}" + "".join(f"{col:>17}" for col in REPORT_COLUMNS)
    lines = [header]
    for name, info in sources.items():
        if "error" in info:
            lines.append(f"{name:<11} error: {info['error']}")
            continue
        lines.append(f"{name:<11}" + "".join(f"{info.get(col, 0):>17}" for col in REPORT_COLUMNS))
    return "\n".join(lines)


def check_tokens(sources_cfg: dict, http) -> bool:
    """Report whether each configured Greenhouse board and Lever company answers with jobs."""
    sources = sources_cfg.get("sources") or {}
    checks = [("greenhouse", b, greenhouse.board_url(b["token"])) for b in (sources.get("greenhouse") or {}).get("boards", [])]
    checks += [("lever", c, lever.postings_url(c) + "?mode=json") for c in (sources.get("lever") or {}).get("companies", [])]
    all_ok = True
    for kind, entry, url in checks:
        try:
            resp = http.get(url)
            count = ""
            if resp.ok:
                data = resp.json()
                count = len(data.get("jobs", [])) if isinstance(data, dict) else len(data)
            status = resp.status_code
        except Exception as exc:
            status, count = f"error: {exc}", ""
        ok = status == 200
        all_ok &= ok or not entry.get("enabled", True)
        flag = "enabled" if entry.get("enabled", True) else "disabled"
        print(f"{'OK ' if ok else 'BAD'}  {kind:<10} {entry['token']:<20} {flag:<9} status={status} jobs={count}")
    return all_ok


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and run one command. Returns the process exit code."""
    parser = argparse.ArgumentParser(description="Collect QA jobs into data/jobs.json")
    parser.add_argument("--config-dir", type=Path, default=ROOT / "config")
    parser.add_argument("--data", type=Path, default=ROOT / "data" / "jobs.json")
    parser.add_argument("--only", nargs="+", choices=sorted(REGISTRY), help="run only these sources")
    parser.add_argument("--check-tokens", action="store_true", help="verify Greenhouse and Lever tokens, then exit")
    parser.add_argument("--check-careers", action="store_true", help="verify config/kenya_careers.yaml links, write data/kenya_careers.json, then exit")
    parser.add_argument("--rescore", action="store_true", help="recompute fit fields of stored jobs without fetching, then exit")
    parser.add_argument("--verify-open", action="store_true", help=f"GET up to {VERIFY_LIMIT} recent apply links; 404/410 marks the job closed, then exit")
    parser.add_argument("--keep-all", action="store_true", help="keep jobs that are senior, not open to Kenya, old or expired")
    parser.add_argument("--report", action="store_true", help="print kept and dropped counts per source")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    load_dotenv(ROOT / ".env")

    sources_cfg = load_yaml(args.config_dir / "sources.yaml")
    keywords_cfg = load_yaml(args.config_dir / "keywords.yaml")
    settings = sources_cfg.get("settings") or {}
    http = build_client(settings)
    max_age_days = settings.get("max_age_days")
    max_age_days = float(max_age_days) if max_age_days is not None else None
    if max_age_days is not None and max_age_days.is_integer():
        max_age_days = int(max_age_days)  # write 7, not 7.0, into jobs.json

    # The maintenance commands each do their one job and exit; only a bare run scrapes.
    if args.check_tokens:
        return 0 if check_tokens(sources_cfg, http) else 1
    if args.check_careers:
        careers = check_careers(load_yaml(args.config_dir / "kenya_careers.yaml"), http, args.data.parent / "kenya_careers.json")
        print(f"{sum(e['ok'] for e in careers)} of {len(careers)} career pages answered")
        return 0
    if args.rescore:
        if not has_fit_config(keywords_cfg):
            print("keywords.yaml has no title_keywords group, nothing to score", file=sys.stderr)
            return 1
        print(f"Rescored {args.data}: {rescore_file(keywords_cfg, args.data)}")
        return 0
    if args.verify_open:
        print(f"Checked apply links in {args.data}: {verify_file(args.data, http, max_age_days or 7)}")
        return 0

    started = time.monotonic()
    result = scrape(
        sources_cfg, keywords_cfg, args.data, http,
        only=args.only, keep_all=args.keep_all, max_age_days=max_age_days,
    )
    if args.report:
        print(format_report(result["sources"]))
    else:
        for name, info in result["sources"].items():
            print(f"{name:<11} {info}")
    print(f"Added {result['added']} new jobs, {result['total']} total, in {time.monotonic() - started:.1f}s -> {args.data}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
