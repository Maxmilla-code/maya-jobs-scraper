# Architecture

This page explains how the code is organised and why. For setup, commands and the job schema, see the [README](../README.md).

## The two halves

```mermaid
flowchart TB
    subgraph config["config/"]
        S["sources.yaml"]
        K["keywords.yaml"]
        C["kenya_careers.yaml"]
    end
    subgraph py["scraper/ (Python)"]
        CLI["scraper.py<br/>CLI + pipeline"]
        SRC["sources/<br/>himalayas, remotejobs,<br/>greenhouse, lever"]
        NORM["normalize.py<br/>schema, filter, fit scoring"]
        STORE["storage.py<br/>merge, close, atomic save"]
        HTTP["http_client.py<br/>polite HTTP"]
    end
    subgraph data["data/"]
        J[("jobs.json")]
        KC[("kenya_careers.json")]
    end
    subgraph web["web/ (React + Vite)"]
        APP["App.jsx<br/>deck + filters"]
        CARD["JobCard.jsx<br/>swipe + page turn"]
        LIB["lib/<br/>filters, format, storage"]
    end
    config --> CLI
    CLI --> SRC --> HTTP
    CLI --> NORM
    CLI --> STORE --> J
    CLI --> KC
    J --> APP
    KC --> APP
    APP --> CARD
    APP --> LIB
```

The scraper and the viewer never import each other. They agree on the shape of `data/jobs.json` (described in the README) and nothing else. That is why the viewer can be built and hosted as a static site.

## One scrape, step by step

`scrape()` in `scraper/scraper.py` runs these steps in order:

1. **Fetch.** For each enabled source, `source.fetch(cfg, http)` returns raw API data. A source that raises is logged and skipped, and the others still run.
2. **Parse.** `source.parse(raw)` is a pure function that turns the raw data into jobs with the common schema (`normalize.make_job`).
3. **Filter by title.** `normalize.match_title` keeps a job only if its title contains a target phrase from `keywords.yaml`.
4. **Score.** `normalize.enrich_job` adds `entry_level`, `kenya_eligible`, `kenya_based`, `fit_score` and `fit_reasons`.
5. **Drop.** `select_jobs` removes jobs that are senior, closed to Kenya, posted before the `max_age_days` window or past their expiry. `--keep-all` skips this for debugging.
6. **Close.** For Greenhouse and Lever, `storage.mark_closed` marks stored jobs that their board no longer lists. Only boards that answered this run are considered.
7. **Merge and save.** `storage.merge` adds new jobs and updates only the liveness fields of known ones. `storage.save` writes through a temporary file and renames it, so a crash cannot leave a half-written `jobs.json`.

## Modules

### `scraper/`

| File | Responsibility |
|---|---|
| `scraper.py` | The command-line entry point and the pipeline above. Also `--report`, `--rescore`, `--verify-open`, `--check-tokens` and `--check-careers`. |
| `http_client.py` | The only place that makes requests. Sets the `User-Agent`, enforces at least 1 second between requests to one host, retries once on 429 or 5xx. |
| `normalize.py` | The job schema, text clean-up, the title filter, freshness helpers (`is_recent`, `is_expired`, `is_active`) and the two classifiers that produce the fit score. All word lists come from `keywords.yaml`. |
| `storage.py` | Reading, merging and writing `jobs.json`. Its rule: never delete or overwrite a stored job. |
| `sources/*.py` | One file per source. Each exposes `NAME`, `fetch(cfg, http)` and `parse(raw)`; board sources also expose `fetch_with_status`. See `sources/__init__.py` for how to add one. |

### `web/src/`

| File | Responsibility |
|---|---|
| `App.jsx` | Loads the data, builds the deck (filter, sort by fit, snapshot), handles keyboard shortcuts and the Jobs, Saved and Kenyan employers tabs. |
| `components/JobCard.jsx` | One notebook page. Swipe, double-tap page turn, expand description, and the animation variants. |
| `components/SavedList.jsx` | The Saved view, with closed and possibly-closed notes and the export button. |
| `components/KenyaEmployers.jsx` | Career links grouped by category, with the link-check result. |
| `lib/filters.js` | The four filter chips as pure functions, plus `isRecent` and `isClosed`. |
| `lib/format.js` | Dates, badges, the location line and the sort orders. |
| `lib/storage.js` | Everything stored in `localStorage`: statuses, filter choices and the cached job list. |
| `styles/notebook.css` | The ruled paper. `styles/app.css` is the page layout. |
| `public/sw.js` | A small network-first service worker so the last loaded list works offline. |

## Fit scoring in short

Two classifiers answer one question each, with an ordered list of rules. The first rule that matches decides, and its reason is recorded.

- `classify_entry_level` returns `yes`, `likely`, `unknown` or `no`. A senior title or a requirement of 2 or more years always wins; a junior word in the title is the strongest positive.
- `classify_kenya_eligibility` returns the same four values. A Kenyan location is a clear `yes`; blocking phrases such as "US only" give `no` unless the posting also mentions Kenya, Africa or EMEA.
- `score_job` adds points for the title, the entry-level answer, the Kenya answer and fintech words, capped at 100. A `no` from either classifier gives 0. 60 or more counts as a strong match.

The full rule lists are in the README under **Fit scoring**.

## Freshness: what "active" means

A job is active when it has no `closed_at`, its `expires_at` is not in the past, and its posted date is within `max_age_days` of today. The scraper stores `max_age_days` in `jobs.json`, so the viewer applies the same window without a second setting.

Three fields change after a job is first stored, and only those three: `last_seen_at`, `expires_at` and `closed_at`. Everything the user has done lives elsewhere (browser storage), so a new scrape can never overwrite it.

## Automation

| Workflow | Trigger | What it does |
|---|---|---|
| `ci.yml` | every push and pull request | Runs the tests and builds the web app. |
| `scrape.yml` | daily at 05:00 UTC, or by hand | Runs the tests, runs the scraper, commits `data/jobs.json` if it changed, then calls `deploy.yml`. |
| `deploy.yml` | changes under `web/` or `data/jobs.json`, or called | Builds `web/` and publishes it to GitHub Pages. |

## Testing

All tests are offline. Source parsers are tested against saved API responses in `tests/fixtures/`, the HTTP client with a fake clock, and the pipeline with fake sources. `tests/fixtures/fit_examples.json` holds realistic job postings with the expected classification, which is the best place to add a case when a real job is scored wrongly.

```bash
python -m pytest -q
```
