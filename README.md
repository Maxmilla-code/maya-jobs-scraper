# QA Job Scraper and Swipe Viewer

![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![React 19](https://img.shields.io/badge/react-19-61dafb)
![Tests: 177 passing](https://img.shields.io/badge/tests-177%20passing-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)

**A job search tool for one specific person: an entry-level QA tester or analyst living in Kenya.** Remote job boards are full of senior roles and "US only" postings. This project collects jobs from public APIs, works out which ones are junior-friendly and open to someone in Kenya, and shows the survivors as swipeable cards on a sheet of ruled notebook paper.

![A job card on ruled notebook paper, with the filter chips above it](docs/images/card-after.png)

## What it does

- **Collects** jobs from four official, public sources: Himalayas, RemoteJobs.org, and the Greenhouse and Lever company-board APIs.
- **Scores** every job from 0 to 100 on two questions the APIs do not answer: *is it entry-level?* and *can someone in Kenya apply?* Each score comes with short reasons, so you can see why.
- **Drops** jobs that are clearly senior, closed to Kenya, older than 7 days, expired or closed, and never deletes anything it has stored.
- **Shows** the rest as a swipe deck: swipe right to save, left to skip, double-click to turn the page. Your choices are saved in the browser.
- **Runs itself**: a GitHub Actions workflow scrapes every day and publishes the viewer to GitHub Pages.

## How it fits together

```mermaid
flowchart LR
    subgraph Scraper["Scraper (Python, runs daily)"]
        direction LR
        A["Sources<br/>Himalayas, RemoteJobs,<br/>Greenhouse, Lever"] --> B["Normalize<br/>one schema"]
        B --> C["Title filter"]
        C --> D["Fit score<br/>entry level + Kenya"]
        D --> E["Drop senior, closed,<br/>old, expired"]
        E --> F["Merge<br/>never delete"]
    end
    F --> G[("data/jobs.json")]
    G --> H["Viewer (React)<br/>swipe deck"]
    H --> I[("Your statuses<br/>browser localStorage")]
```

The two halves only share `data/jobs.json` and `data/kenya_careers.json`. For a walk through each module, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Design decisions

These are the choices that shaped the project, and the reasons behind them.

- **Official APIs only, and polite ones.** No HTML scraping of sites that forbid it, no LinkedIn or Indeed. Every request goes through one client that sends an honest `User-Agent`, waits at least 1 second between requests to the same host, and retries once on 429 or 5xx. Career pages of Kenyan employers are only link-checked, never read.
- **Eligibility is inferred, so it is explained.** No API has a "can a Kenyan apply" field. The classifiers are plain, ordered rules whose word lists live in `config/keywords.yaml`, every result carries `fit_reasons`, and a `no` is only issued on clear evidence. Unclear jobs are kept and labelled, not hidden by guesswork.
- **Stored jobs are never deleted or rewritten.** A re-scrape may touch only three liveness fields (`last_seen_at`, `expires_at`, `closed_at`). The job's `id`, `status` and `first_seen_at` never change, so an old save can never be lost to a new run.
- **"Closed" is only claimed when it can be known.** Greenhouse and Lever boards list only open jobs, so a job that disappears from a board that answered is marked closed. A board that failed to answer closes nothing.
- **Parsing is separated from fetching.** Each source has a network function and a pure `parse(raw)` function. All 177 tests run offline against saved API responses.
- **A static site with no backend.** GitHub Pages cannot store your clicks, so statuses live in `localStorage`, with an export button as a backup.
- **Careful rendering.** The notebook look is driven by one CSS variable, `--rule`. The rules are one tile each, not a repeating gradient, and the 3D page-turn is applied only while it animates, because always-on 3D layers blurred the 1px lines at 125% and 150% display scaling.

## Known limitations

- Eligibility and entry-level labels are best-effort guesses from free text. Always read the posting.
- Only Himalayas gives an expiry date. RemoteJobs.org jobs rely on the posted date and the optional `--verify-open` check.
- Statuses are per browser and per device.
- Many Kenyan and African employers use applicant tracking systems with no public API, so they appear only as links on the Kenyan employers page.

> **Eligibility is a best-effort guess.** The APIs have no "can a Kenyan apply" or "years of experience" field. The scraper infers both from the location text, the description and, for Himalayas, the listed seniority and country restrictions. Postings word these things in many ways, so the guess will sometimes be wrong. Always read the posting's location, time-zone and work-authorization requirements before you apply.

## Repository layout

```
qa-job-scraper/
  scraper/            scraper.py (CLI), normalize.py, storage.py, http_client.py, sources/
  config/             sources.yaml, keywords.yaml, kenya_careers.yaml
  data/               jobs.json (scraper output) and kenya_careers.json (link check), committed so the site can be built from them
  tests/              pytest suites and API fixtures
  web/                Vite + React viewer
  docs/               ARCHITECTURE.md and the images used in this README
  .github/workflows/  scrape.yml (daily), deploy.yml (GitHub Pages), ci.yml
```

## Setup

Requires Python 3.11+ and Node 20+.

```powershell
# Windows (PowerShell)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env      # optional: add HIMALAYAS_API_KEY
cd web; npm install
```

```bash
# macOS / Linux
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
cd web && npm install
```

## Running the scraper

```bash
python scraper/scraper.py                  # all enabled sources
python scraper/scraper.py --only lever     # selected sources only
python scraper/scraper.py --report         # per-source table of what was kept and dropped
python scraper/scraper.py --keep-all       # keep senior and closed-to-Kenya jobs too (debugging; they score 0)
python scraper/scraper.py --rescore        # recompute the fit fields of stored jobs after editing keywords.yaml
python scraper/scraper.py --verify-open    # GET up to 60 recent Himalayas/RemoteJobs apply links; 404/410 marks a job closed
python scraper/scraper.py --check-tokens   # check every Greenhouse/Lever token
python scraper/scraper.py --check-careers  # check the Kenyan career links, write data/kenya_careers.json
python scraper/scraper.py -v               # debug logging
```

`--rescore` makes no network requests. It rewrites only `entry_level`, `kenya_eligible`, `kenya_based`, `fit_score` and `fit_reasons`, so `id`, `status`, `first_seen_at` and the file's `updated_at` and `max_age_days` stay as they were. It never deletes jobs: those that score 0 stay in the file, and the viewer hides them.

`--verify-open` is a separate, optional step for the two search sources, which have no reliable "still open" signal. It sends one GET to the apply link of each recent, open, non-zero-score Himalayas or RemoteJobs job, newest first and at most 60 per run, through the same 1-second-per-host client. A 404 or 410 sets `closed_at`. A 401, 403 or 429 counts as still open (the site is refusing bots, not missing the page), and errors change nothing. The page content is never read.

Example run with `--report` (2026-12-24, before the 7-day window existed):

```
source       fetched  matched  dropped_senior  dropped_location  kept  added
himalayas        156       42              30                 0    12      7
remotejobs       450      132              95                37     0      0
greenhouse      2798       44              41                 3     0      0
lever            165       12              11                 1     0      0
Added 7 new jobs, 518 total, in 60.2s
```

The report now has three more columns: `dropped_old` (posted more than `max_age_days` ago), `dropped_expired` (past the Himalayas expiry date) and `closed` (stored board jobs that the board no longer lists).

Running it again right away adds 0 jobs. Expect small numbers: most remote QA jobs are senior, US- or EU-only, or on-site abroad. Himalayas has `country: KE` set in `sources.yaml`, so it returns only jobs open to applicants in Kenya, and those are where most of the good matches come from. For local roles, use the **Kenyan employers** page in the viewer.

### How it works

| Step | Where | Notes |
|---|---|---|
| Fetch | `scraper/sources/*.py` | Each source has `fetch(cfg, http)` (network) and `parse(raw)` (pure, tested). |
| Be polite | `scraper/http_client.py` | Clear `User-Agent`, at least 1 second between requests to the same host, one retry on 429/5xx. |
| Normalize | `scraper/normalize.py` | Shared schema, HTML to plain text, 600-character display description plus `description_full` (capped at 5,000 characters). |
| Filter | `normalize.match_title` | Whole-word, case-insensitive match of the title against `title_keywords` in `config/keywords.yaml`. |
| Score | `normalize.enrich_job` | Adds `entry_level`, `kenya_eligible`, `kenya_based`, `fit_score` and `fit_reasons` (see Fit scoring below). |
| Drop | `scraper.select_jobs` | Drops jobs whose `entry_level` or `kenya_eligible` is `no`, then jobs past `expires_at` or posted more than `max_age_days` ago, unless `--keep-all` is set. |
| Close | `storage.mark_closed` | Greenhouse and Lever boards list only open jobs. A stored job from a board that answered this run but no longer lists it gets `closed_at`; if it is listed again, `closed_at` is cleared. Boards that failed are left alone. |
| Merge | `scraper/storage.py` | Adds jobs whose `id` or canonical apply URL (without `utm_*` and similar parameters) is not stored yet. A job that is already stored only gets its three liveness fields updated: `last_seen_at`, `expires_at` (when the source sends one) and `closed_at` (cleared). Its `id`, `status`, `first_seen_at` and fit fields are never changed, and no job is ever deleted. Atomic write. |

If one source fails, the error is logged and the other sources still run.

### Active jobs and the 7-day window

`settings.max_age_days` in `config/sources.yaml` (default 7) sets the window. A job is **active** when it has no `closed_at`, its `expires_at` (if any) is in the future, and its `posted_at` is at most `max_age_days` old. When a source gives no posted date, the scraper uses `first_seen_at`. Greenhouse uses `first_published`, never `updated_at`, because any edit to an old posting would make it look new. The window is written into `jobs.json` as `max_age_days`, and the viewer uses it.

> **"Active" is an inference.** Only Himalayas sends an expiry date, and only the board sources tell us when a job is gone. RemoteJobs.org has neither, so its jobs rely on the posted date and the optional `--verify-open`. A job can fill or close between scrapes, so check the posting before you apply.

### Job schema

```json
{
  "id": "16-char sha1 of source + source_job_id",
  "company": "Stripe",
  "title": "Software Quality Assurance Engineer",
  "description": "Plain text, at most 600 characters...",
  "description_full": "Plain text with paragraph breaks",
  "location": "Nairobi, Kenya; Remote",
  "remote": true,
  "apply_url": "https://...",
  "source": "himalayas | remotejobs | greenhouse | lever",
  "source_job_id": "8127182",
  "posted_at": "2026-09-01T16:36:00+00:00",
  "first_seen_at": "2026-12-24T09:38:19+00:00",
  "status": "new | saved | skipped | applied",
  "seniority": ["Entry-level"],
  "location_restrictions": ["Kenya", "Nigeria"],
  "expires_at": "2026-12-31T00:00:00+00:00 or null",
  "board": "stripe (Greenhouse/Lever token) or null",
  "last_seen_at": "2026-12-24T09:38:19+00:00",
  "closed_at": "2026-12-25T05:00:00+00:00 or null",
  "entry_level": "yes | likely | unknown | no",
  "kenya_eligible": "yes | likely | unknown | no",
  "kenya_based": true,
  "fit_score": 95,
  "fit_reasons": ["title: Associate QA Engineer", "title says Associate", "location: Nairobi", "fintech: payments"]
}
```

`seniority`, `location_restrictions` and `expires_at` come from Himalayas (`expiryDate`) and are empty or null for the other sources. `board` is set for Greenhouse and Lever jobs. `last_seen_at` is the last scrape that listed the job, and `closed_at` is set when a board stops listing it or `--verify-open` gets a 404 or 410. Jobs stored before fit scoring existed have none of the five fit fields until you run `--rescore`. Jobs stored before these freshness fields existed simply lack them, which counts as not closed and not expired.

`data/jobs.json` wraps the list as `{"updated_at": ..., "count": ..., "max_age_days": 7, "jobs": [...]}`.

### Fit scoring

Each classifier returns a value and a few short reasons. The code is in `scraper/normalize.py`, and the word lists are in `config/keywords.yaml`.

**`classify_entry_level`** checks these rules in order:

1. A senior word in the title gives `no`. The words include senior, sr, lead, principal, staff, manager, head and director, plus II, III and IV matched case-sensitively.
2. A description that asks for at least 2 years of experience gives `no`. The parser understands phrasings like "3+ years", "2-4 years", "at least 2 years", "minimum of 3 years" and "two years of experience".
3. A junior word in the title gives `yes`. The words include junior, jr, associate, graduate, trainee and intern. Himalayas' "Entry-level" seniority also gives `yes`.
4. Himalayas seniority that is only Senior, Manager or Director gives `no`.
5. A junior phrase in the description, or a requirement of at most 1 year, gives `likely`. The phrases include "entry-level", "0-1 years" and "no experience required".
6. Anything else is `unknown`.

**`classify_kenya_eligibility`** also checks rules in order:

1. A location that names Kenya, Nairobi, Mombasa, Kisumu, Nakuru or Eldoret gives `yes`. This also sets `kenya_based`.
2. If Himalayas lists country restrictions, they decide: `yes` when they include an open signal such as Africa, otherwise `no`.
3. A blocking phrase gives `no`, unless the posting mentions Kenya, Africa or EMEA. Blocking phrases include "US only", "authorized to work in the US", "must reside in", "UK only" and "security clearance".
4. An on-site or hybrid job outside Kenya gives `no`.
5. A remote job restricted to non-African places gives `no`, for example "United States", "LATAM", "London" or a US state like ", CO".
6. Africa, EMEA, worldwide, anywhere or global in the location gives `yes`, as do explicit phrases like "work from anywhere" in the description.
7. A remote job with no location limits stated gives `likely`.
8. Anything else is `unknown`.

**`score_job`** adds up points and caps the total at 100:

| Part | Points |
|---|---|
| Title | strong target title 40, related title 25. SDET or QA Engineer: 40 with a junior title, 25 if likely junior, otherwise 10. |
| Entry level | yes 30, likely 20, unknown 5 |
| Kenya | based in Kenya 25, yes 20, likely 15, unknown 5 |
| Fintech words | 10 in the title, 5 in the description (payments, banking, M-Pesa, mobile money, wallet...) |

A `no` from either classifier, or a title outside `title_keywords`, sets the score to 0. The title rule matters for jobs stored before fit scoring existed. A score of 60 or more counts as a strong match.

## Configuration

### `config/keywords.yaml`

Every list is matched as whole words, case-insensitive:

```yaml
title_keywords:            # a job is kept only if its title matches one of these
  strong: [Junior QA Analyst, QA Tester, Test Analyst, Associate QA Engineer, Payments QA, Implementation Analyst, ...]
  broad: [QA, quality assurance, tester, business analyst, support analyst, ...]
junior_only_titles: [SDET, QA Engineer, ...]   # score well only with a junior signal
junior_signals:
  title: [junior, jr, associate, graduate, trainee, intern, ...]
  description: [entry-level, 0-1 years, no experience required, ...]
senior_exclusions:
  words: [senior, sr, lead, principal, staff, manager, head, director, architect, ...]
  case_sensitive: [II, III, IV]
experience: {min_years_not_entry: 2, ignore_above: 15}
kenya_places: [Kenya, Nairobi, Mombasa, Kisumu, ...]
kenya_ok_signals:
  location: [Africa, EMEA, worldwide, anywhere, global, ...]   # location only
  description: [work from anywhere, anywhere in the world, ...]
kenya_blocked_signals: [US only, authorized to work in the US, must reside in, UK only, security clearance, ...]
non_african_locations: [United States, Canada, UK, Europe, LATAM, India, London, ...]
fintech_terms: [payments, fintech, banking, M-Pesa, mobile money, remittance, wallet, ...]
```

Broad words like "global" and "anywhere" are matched only in the location, because descriptions use them for other reasons ("a global payments company"). After you edit the lists, run `--rescore` to update the jobs already stored.

The older flat format, `keywords: [...]` with `match_fields`, still works. With that format the scraper uses the old keyword filter and does no fit scoring.

### `config/sources.yaml`

- `settings`: `user_agent`, `min_interval_seconds`, `timeout_seconds`, and `max_age_days` (default 7), which sets both the scraper's age drop and the viewer's "Last 7 days" chip.
- `himalayas`: `queries`, `max_pages` (20 results per page) and an optional `country`. It is set to `KE`, so the API returns only jobs open to someone living in Kenya, worldwide jobs included.
- `remotejobs`: `categories` (for example `quality-assurance`), `queries`, `max_pages`, `page_size` (max 50).
- `greenhouse.boards` and `lever.companies`: a list of `{token, company, enabled}`. Lever also accepts `region: eu`.

Greenhouse and Lever are set to `match_fields: [title]`. Company boards list every role, and nearly every engineering description mentions "testing" or "automation". With description matching, Greenhouse returned 1,264 jobs instead of 21 real QA roles.

### Company tokens (checked 2026-12-24)

Run `python scraper/scraper.py --check-tokens` before enabling a new company.

- **Greenhouse, working:** Stripe, Wise, Adyen, GitLab, Moniepoint, Payoneer, GoCardless, Monzo, N26, Mercury, Chime, Affirm, Brex, Block, Coinbase, Robinhood, SoFi, Turing, plus Branch, pawaPay and Jumia, which hire in Kenya and across Africa.
- **Lever, working:** Tala, Nium, dLocal, Crypto.com, Binance, Copia Kenya.
- **No public board on either (404):** Wave, Kuda, Zepz, Onafriq, Chipper, Jumo, Kopo Kopo, Sun King, Twiga, Africa's Talking and others. They are listed in a comment in `sources.yaml`.
- **No public Greenhouse or Lever board (404):** Flutterwave, Paystack, Chipper Cash, M-KOPA, Interswitch, Cellulant, Checkout.com, Revolut, Andela, Deel, Zapier. These companies use other applicant tracking systems. They stay in the config, disabled, so they are easy to retry.

### `config/kenya_careers.yaml`

This file lists career pages for Kenyan banks, telcos and fintechs: Safaricom, Airtel, Equity, KCB, Co-op Bank, NCBA, Absa, Stanbic, Cellulant, Flutterwave, Paystack, Andela, Interswitch, M-KOPA, Tala, Wave, Pesapal, iPay, Kopo Kopo and Branch. They are **not scraped**. Most of these companies use applicant tracking systems with no public API, and some terms of service forbid scraping.

`--check-careers` sends one GET to each link, without parsing the page. It writes `data/kenya_careers.json` with an `ok` flag for each link. A 401, 403 or 429 response counts as `ok`, because the site is refusing automated requests, not missing the page. 404s and connection errors are marked as possibly out of date.

## Running the viewer

```bash
cd web
npm run dev      # copies ../data/jobs.json and kenya_careers.json into public/, then starts Vite on http://localhost:5173
npm run build    # production build in web/dist
npm run preview  # serve the build
```

### Controls

| Action | Swipe / mouse | Keyboard | Status change |
|---|---|---|---|
| Skip | Swipe left, or the X button | Left arrow | `skipped` |
| Save | Swipe right, or the check button | Right arrow | `saved` |
| Turn to the next page | Double-click or double-tap the page | Down arrow or Space | none (stays `new`) |
| Back to the previous page | "Back" link | Up arrow or Backspace | none |
| Read the full description | Single tap on the page, or "Read the full description" | Tab to the button | none |

Every page shows "Job N of M" at the bottom. The deck is a snapshot of the jobs that were `new` when the page loaded, sorted by `fit_score` with ties broken newest first, so the numbers stay stable while you work through it.

Each card shows up to two badges under the location line: an entry-level badge ("Entry level", "Likely entry level" or "Level unclear") and a Kenya badge ("Based in Kenya", "Kenya OK", "Likely open to Kenya" or "Location unclear"). The fit score sits on the right of that line, and the next line gives the top two reasons. Each of these takes exactly one ruled line.

### Filter chips

Four chips sit above the deck. Your choice is saved in `localStorage` under `qa-job-filters`, and changing a chip re-deals the deck from the first page.

| Chip | Default | Effect |
|---|---|---|
| Last 7 days | on | Only jobs posted within `max_age_days` (from `jobs.json`, default 7). The label follows the setting. |
| Strong matches only | on | Only jobs with `fit_score` of 60 or more |
| Include unclear | off | Also show jobs whose entry level or Kenya eligibility is `unknown` |
| Kenya-based only | off | Only jobs located in Kenya |

Jobs that score 0 are never shown, and neither are closed or expired jobs, whatever the chips say. Jobs that `--rescore` has not reached yet count as unclear.

The location line shows a relative date ("posted today", "posted yesterday", "posted 3 days ago"); hover it for the full date. A Himalayas job that expires within a week also says "closes in N days". In the Saved view, a closed or expired job is marked "Closed", and one posted more than `max_age_days` ago is marked "May be closed".

### Kenyan employers page

The **Kenyan employers** tab lists the links from `data/kenya_careers.json`, grouped into banks, telcos, fintech and tech. Links that failed the last `--check-careers` run are marked "link may be out of date". When you reach the end, the app shows an "all caught up" page. Jobs you only turned past remain `new` and come back in the next session.

### Where statuses are stored

**Statuses are stored in the browser's `localStorage`**, under the key `qa-job-statuses`. A static site on GitHub Pages cannot write back to `data/jobs.json`. This means:

- Statuses are per browser and per device. Clearing site data clears them.
- The scraper never overwrites them, and new scrapes never reset them, because jobs are matched by their stable `id`.
- The Saved view has an **Export statuses** button that downloads a JSON backup of every status with company, title and apply link.

### Offline use

The viewer keeps the last loaded `jobs.json` in `localStorage` when it fits, and a small service worker (`web/public/sw.js`, production builds only) caches the app and the data network-first. If the network is down, the app shows the last saved list and says so.

### Notebook paper style

`web/src/styles/notebook.css` draws the page. One CSS variable, `--rule: 28px`, sets both the spacing of the ruled lines and every `line-height`, and all padding and margins are multiples of it. That keeps each text line on a ruled line, including the expanded description. The page is white with 1px `#6b6b6b` rules, plus a darker rule along the top edge. Each rule is its own `--rule`-tall background tile rather than a `repeating-linear-gradient`, because Chrome draws repeating 1px stops unevenly at 125% and 150% display scaling. Cards at rest have `transform: none`, and the page turn adds its 3D perspective only while it runs, so the lines are not blurred by a 3D layer. Swiped and turning cards are clipped at the window edge (`overflow-x: clip` on `html` and `body`), so the page never scrolls sideways. It has no margin line and no binder holes. The company name uses Caveat (bundled with `@fontsource/caveat`, so it works offline), and the body text uses Georgia.

## Tests

```bash
python -m pytest -q
```

177 tests, all offline, using fixtures in `tests/fixtures/`:

- `test_sources.py`: one parser test per source, plus pagination, the Himalayas API key header and `country` filter, a failing Greenhouse board being skipped, Lever EU URLs, and the extra location data (Himalayas seniority and restrictions, RemoteJobs scope, Greenhouse offices, Lever locations and country).
- `test_normalize.py`: the keyword filter (whole words, case-insensitive, title and description), HTML to text, truncation, ids, URL canonicalization, date parsing.
- `test_fit.py`: title tiers, years-of-experience parsing, each entry-level and Kenya-eligibility rule and their precedence, scoring order, the zero-score rules, and `enrich_job` leaving `id`, `status` and `first_seen_at` alone. It uses `fixtures/fit_examples.json`, which holds realistic postings such as "Junior QA Analyst - Worldwide", "QA Tester (US only)", "Associate QA Engineer, Nairobi" and "Business Analyst / QA Analyst, 3+ years".
- `test_dedupe.py`: duplicates by id and by URL, preserving existing statuses, running twice adding nothing, one failing source not stopping the rest. It also covers the drop rule and `--keep-all`, the `--report` table, `--rescore` keeping statuses, and `--check-careers`. For freshness it checks that `merge` touches only the liveness fields, that a board job closes when it disappears and reopens when it comes back, that a failed board closes nothing, the `dropped_old` and `dropped_expired` counts, `max_age_days` surviving `save` and `--rescore`, and `--verify-open` (404/410 close, 403 and errors do not, the 60-request cap).
- `test_freshness.py`: `is_recent`, `is_expired`, `is_active` and `job_age_days` (posted 2 and 10 days ago, no posted date, expired), Greenhouse using only `first_published`, and the Himalayas `expiryDate` mapping.
- `test_http_client.py`: the 1-second per-host delay, the `User-Agent` header, retries.

## Scheduled scraping and deployment

1. Push this repository to GitHub (the default branch is `main`).
2. In **Settings > Pages**, set **Source** to **GitHub Actions**.
3. Optional: add a `HIMALAYAS_API_KEY` repository secret.

Workflows:

- `scrape.yml` runs daily at 05:00 UTC (08:00 in Nairobi) and can also be started by hand. It runs the tests, runs the scraper, commits `data/jobs.json` if it changed, then calls `deploy.yml`. A push made with `GITHUB_TOKEN` does not trigger other workflows, so the scrape workflow calls the deploy workflow directly.
- `deploy.yml` builds `web/` and publishes it to GitHub Pages on pushes that touch `web/` or `data/jobs.json`, or when called.
- `ci.yml` runs the tests and the web build on every push and pull request.

The Vite `base` is `./`, so the build works at `https://<user>.github.io/<repo>/` without any change.

## Sources and terms

Only sources with an official public API are used. Before adding a source, read its terms of service and `robots.txt`. LinkedIn, Indeed, Glassdoor and any site that prohibits scraping are out of scope.

| Source | Terms that apply here |
|---|---|
| [Himalayas](https://himalayas.app/docs/remote-jobs-api) | Free and public, with an optional key for higher limits. Apply links must use the API's `applicationLink`, and the source must be credited visibly. Jobs must not be passed on to other job boards. The viewer shows "via Himalayas" on each card and in the footer. |
| [RemoteJobs.org](https://remotejobs.org/developers/api) | Free and public, about 200 requests per hour per IP. Keep the apply link intact and link back to RemoteJobs.org, which the viewer does. |
| [Greenhouse Job Board API](https://developers.greenhouse.io/job-board.html) | Public, read-only job board endpoints for each company. |
| [Lever Postings API](https://github.com/lever/postings-api) | Public, read-only postings for each company. |

`robots.txt` for himalayas.app and remotejobs.org allows the API paths used here (checked 2026-12-24). A full run makes about 60 requests, well inside every limit. `--check-careers` makes one request per career page and never reads the page content.

## License

MIT, see [LICENSE](LICENSE). Job data belongs to the sources it came from and is credited on every card.

