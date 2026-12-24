"""The pipeline around jobs.json: merging and de-duplication, the end-to-end scrape with fake sources,
--report, --rescore, --check-careers, and freshness (closed boards, the 7-day window, --verify-open)."""

import json
from datetime import datetime, timedelta, timezone

import yaml

import scraper
import storage
from normalize import FIT_FIELDS, KEYWORDS_FILE, default_profile, make_job
from sources import greenhouse, himalayas, lever, remotejobs


def job(source_job_id, url, source="lever", title="QA Engineer"):
    return make_job(
        source=source, source_job_id=source_job_id, company="Acme", title=title,
        description="", location="Remote", remote=True, apply_url=url,
    )


def test_merge_skips_same_id():
    existing = [job("1", "https://a.test/1")]
    merged, added = storage.merge(existing, [job("1", "https://a.test/other")])
    assert len(merged) == 1
    assert added == []


def test_merge_skips_same_apply_url_from_another_source():
    existing = [job("1", "https://a.test/jobs/1")]
    incoming = [job("xyz", "https://A.test/jobs/1/?utm_source=api", source="himalayas")]
    merged, added = storage.merge(existing, incoming)
    assert len(merged) == 1
    assert added == []


def test_merge_dedupes_within_one_batch():
    merged, added = storage.merge([], [job("1", "https://a.test/1"), job("1", "https://a.test/1")])
    assert len(merged) == len(added) == 1


def test_merge_preserves_existing_status_and_first_seen():
    stored = job("1", "https://a.test/1")
    stored["status"] = "saved"
    stored["first_seen_at"] = "2026-01-01T00:00:00+00:00"
    rescraped = job("1", "https://a.test/1")

    merged, _ = storage.merge([stored], [rescraped, job("2", "https://a.test/2")])

    assert merged[0]["status"] == "saved"
    assert merged[0]["first_seen_at"] == "2026-01-01T00:00:00+00:00"
    assert merged[1]["status"] == "new"


def test_save_and_load_round_trip(tmp_path):
    path = tmp_path / "data" / "jobs.json"
    jobs = [job("1", "https://a.test/1")]
    storage.save(path, jobs, "2026-12-24T00:00:00+00:00")

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["updated_at"] == "2026-12-24T00:00:00+00:00"
    assert payload["count"] == 1
    assert storage.load(path) == jobs
    assert storage.load(tmp_path / "missing.json") == []
    assert list(path.parent.glob(".jobs-*")) == []


def _fake_sources(load_fixture, fake_http):
    responses = {
        himalayas.SEARCH_URL: load_fixture("himalayas.json"),
        remotejobs.JOBS_URL: load_fixture("remotejobs.json"),
        greenhouse.board_url("stripe"): load_fixture("greenhouse.json"),
        lever.postings_url({"token": "tala"}): load_fixture("lever.json"),
    }
    cfg = {"sources": {
        "himalayas": {"enabled": True, "queries": ["QA"]},
        "remotejobs": {"enabled": True, "categories": ["quality-assurance"]},
        "greenhouse": {"enabled": True, "match_fields": ["title"], "boards": [{"token": "stripe", "company": "Stripe"}]},
        "lever": {"enabled": True, "match_fields": ["title"], "companies": [{"token": "tala", "company": "Tala"}]},
    }}
    keywords = {"keywords": ["QA", "quality assurance", "test", "tester", "testing", "SDET", "reconciliation", "automation"]}
    return fake_http(responses), cfg, keywords


def test_running_twice_adds_no_duplicates_and_keeps_status(tmp_path, load_fixture, fake_http):
    http, cfg, keywords = _fake_sources(load_fixture, fake_http)
    path = tmp_path / "jobs.json"

    first = scraper.scrape(cfg, keywords, path, http)
    assert {name: info["matched"] for name, info in first["sources"].items()} == {
        "himalayas": 2, "remotejobs": 2, "greenhouse": 1, "lever": 1,
    }
    assert first["added"] == first["total"] == 6

    stored = storage.load(path)
    stored[0]["status"] = "skipped"
    storage.save(path, stored)

    second = scraper.scrape(cfg, keywords, path, http)
    assert second["added"] == 0
    assert second["total"] == first["total"]
    assert storage.load(path)[0]["status"] == "skipped"


def test_one_failing_source_does_not_stop_the_rest(tmp_path, load_fixture, fake_http):
    http, cfg, keywords = _fake_sources(load_fixture, fake_http)
    http.responses[himalayas.SEARCH_URL] = RuntimeError("boom")

    result = scraper.scrape(cfg, keywords, tmp_path / "jobs.json", http)

    assert result["sources"]["himalayas"] == {"error": "boom"}
    assert result["sources"]["remotejobs"]["matched"] == 2
    assert result["total"] > 0


# --- fit scoring pipeline (grouped keywords.yaml) ---------------------------

def _fit_keywords():
    with KEYWORDS_FILE.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_fit_pipeline_drops_jobs_closed_to_kenya(tmp_path, load_fixture, fake_http):
    http, cfg, _ = _fake_sources(load_fixture, fake_http)
    result = scraper.scrape(cfg, _fit_keywords(), tmp_path / "jobs.json", http)

    counts = {name: {k: info[k] for k in ("matched", "dropped_senior", "dropped_location", "kept")} for name, info in result["sources"].items()}
    assert counts == {
        "himalayas": {"matched": 2, "dropped_senior": 0, "dropped_location": 0, "kept": 2},
        # "Payments Reconciliation Analyst" is a hybrid job in London.
        "remotejobs": {"matched": 2, "dropped_senior": 0, "dropped_location": 1, "kept": 1},
        "greenhouse": {"matched": 1, "dropped_senior": 0, "dropped_location": 0, "kept": 1},
        "lever": {"matched": 1, "dropped_senior": 0, "dropped_location": 0, "kept": 1},
    }
    stored = storage.load(tmp_path / "jobs.json")
    assert len(stored) == result["added"] == 5
    assert all(set(FIT_FIELDS) <= set(job) for job in stored)
    assert all(job["fit_score"] > 0 for job in stored)
    assert "London, UK" not in {job["location"] for job in stored}


def test_keep_all_keeps_dropped_jobs(tmp_path, load_fixture, fake_http):
    http, cfg, _ = _fake_sources(load_fixture, fake_http)
    result = scraper.scrape(cfg, _fit_keywords(), tmp_path / "jobs.json", http, keep_all=True)

    assert result["sources"]["remotejobs"]["kept"] == 2
    assert result["sources"]["remotejobs"]["dropped_location"] == 1
    london = next(job for job in storage.load(tmp_path / "jobs.json") if job["location"] == "London, UK")
    assert (london["kenya_eligible"], london["fit_score"]) == ("no", 0)


def test_select_jobs_counts_senior_and_location_drops():
    def j(title, location="Remote", remote=True, description=""):
        return make_job(source="lever", source_job_id=title + location, company="Acme", title=title,
                        description=description, location=location, remote=remote, apply_url=f"https://a.test/{title}{location}")

    parsed = [
        j("Junior QA Analyst", "Worldwide"),
        j("Senior QA Engineer"),
        j("QA Tester", "Austin, TX", remote=False),
        j("Account Executive"),
    ]
    kept, counts = scraper.select_jobs(parsed, default_profile())
    assert counts == {"matched": 3, "dropped_senior": 1, "dropped_location": 1, "kept": 1}
    assert [job["title"] for job in kept] == ["Junior QA Analyst"]


def test_fit_pipeline_running_twice_adds_nothing_and_keeps_status(tmp_path, load_fixture, fake_http):
    http, cfg, _ = _fake_sources(load_fixture, fake_http)
    path = tmp_path / "jobs.json"
    first = scraper.scrape(cfg, _fit_keywords(), path, http)

    stored = storage.load(path)
    stored[0]["status"] = "applied"
    storage.save(path, stored)

    second = scraper.scrape(cfg, _fit_keywords(), path, http)
    assert second["added"] == 0
    assert second["total"] == first["total"]
    assert storage.load(path)[0]["status"] == "applied"


def test_report_lists_every_column(tmp_path, load_fixture, fake_http):
    http, cfg, _ = _fake_sources(load_fixture, fake_http)
    http.responses[himalayas.SEARCH_URL] = RuntimeError("boom")
    result = scraper.scrape(cfg, _fit_keywords(), tmp_path / "jobs.json", http)

    report = scraper.format_report(result["sources"]).splitlines()
    assert report[0].split() == ["source", *scraper.REPORT_COLUMNS]
    assert report[1] == "himalayas   error: boom"
    remotejobs_row = next(line for line in report if line.startswith("remotejobs")).split()
    # fetched, matched, dropped_senior, dropped_location, dropped_old, dropped_expired, kept, added, closed
    assert remotejobs_row == ["remotejobs", "2", "2", "0", "1", "0", "0", "1", "1", "0"]


def test_rescore_updates_fit_fields_only(tmp_path):
    path = tmp_path / "jobs.json"
    legacy = make_job(source="lever", source_job_id="1", company="Acme", title="Senior QA Engineer",
                      description="", location="Remote", remote=True, apply_url="https://a.test/1")
    fresh = make_job(source="lever", source_job_id="2", company="Acme", title="Junior QA Analyst",
                     description="", location="Nairobi", remote=False, apply_url="https://a.test/2")
    legacy.update(status="saved", first_seen_at="2026-01-01T00:00:00+00:00")
    storage.save(path, [legacy, fresh], "2026-12-01T00:00:00+00:00")

    summary = scraper.rescore_file(_fit_keywords(), path)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["updated_at"] == "2026-12-01T00:00:00+00:00"
    rescored = payload["jobs"]
    assert [job["id"] for job in rescored] == [legacy["id"], fresh["id"]]
    assert (rescored[0]["status"], rescored[0]["first_seen_at"]) == ("saved", "2026-01-01T00:00:00+00:00")
    assert (rescored[0]["entry_level"], rescored[0]["fit_score"]) == ("no", 0)
    assert rescored[1]["kenya_based"] is True and rescored[1]["fit_score"] >= scraper.STRONG_SCORE
    assert {k: v for k, v in rescored[0].items() if k not in FIT_FIELDS} == legacy
    assert summary == {"total": 2, "dropped": 1, "strong": 1}


def test_check_careers_records_status_without_parsing(tmp_path, fake_http):
    http = fake_http({
        "https://bank.test/careers": 200,
        "https://gone.test/jobs": 404,
        "https://down.test/": ConnectionError("timeout"),
        "https://guarded.test/careers": 403,
    })
    cfg = {"employers": [
        {"name": "Bank", "category": "bank", "url": "https://bank.test/careers"},
        {"name": "Gone", "category": "fintech", "url": "https://gone.test/jobs"},
        {"name": "Down", "url": "https://down.test/"},
        {"name": "Guarded", "category": "telco", "url": "https://guarded.test/careers"},
    ]}
    out = tmp_path / "data" / "kenya_careers.json"

    scraper.check_careers(cfg, http, out)

    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["checked_at"]
    assert [(e["name"], e["category"], e["ok"]) for e in payload["employers"]] == [
        ("Bank", "bank", True), ("Gone", "fintech", False), ("Down", "other", False), ("Guarded", "telco", True),
    ]
    assert payload["employers"][1]["status"] == 404
    assert payload["employers"][2]["status"] == "error: ConnectionError"
    assert payload["employers"][3]["status"] == 403
    assert [url for url, _ in http.calls] == [e["url"] for e in cfg["employers"]]


def test_shipped_careers_config_is_valid():
    with (KEYWORDS_FILE.parent / "kenya_careers.yaml").open(encoding="utf-8") as fh:
        employers = yaml.safe_load(fh)["employers"]
    assert len(employers) >= 15
    assert all(e["url"].startswith("https://") and e["name"] and e["category"] for e in employers)


# --- freshness: liveness fields, closed boards, age drops, link checks -------

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


def test_merge_refreshes_only_liveness_fields():
    stored = storage.rescore([job("1", "https://a.test/1")])[0]
    stored.update(status="applied", first_seen_at="2026-12-01T00:00:00+00:00", closed_at="2026-12-10T00:00:00+00:00")
    seen = job("1", "https://a.test/1", title="Renamed QA Engineer")
    seen.update(last_seen_at="2026-12-24T00:00:00+00:00", expires_at="2027-01-05T00:00:00+00:00", status="new")

    merged, added = storage.merge([stored], [seen])

    assert added == []
    refreshed = merged[0]
    assert refreshed["last_seen_at"] == "2026-12-24T00:00:00+00:00"
    assert refreshed["expires_at"] == "2027-01-05T00:00:00+00:00"
    assert refreshed["closed_at"] is None
    assert {k: v for k, v in refreshed.items() if k not in storage.LIVENESS_FIELDS} == {
        k: v for k, v in stored.items() if k not in storage.LIVENESS_FIELDS
    }
    assert stored["closed_at"] == "2026-12-10T00:00:00+00:00", "merge must not mutate the stored dict"


def test_merge_keeps_known_expiry_when_resighting_has_none():
    stored = job("1", "https://a.test/1")
    stored["expires_at"] = "2027-01-05T00:00:00+00:00"
    merged, _ = storage.merge([stored], [job("1", "https://a.test/1")])
    assert merged[0]["expires_at"] == "2027-01-05T00:00:00+00:00"


def _greenhouse_only(load_fixture, fake_http):
    http = fake_http({greenhouse.board_url("stripe"): load_fixture("greenhouse.json")})
    cfg = {"sources": {"greenhouse": {"enabled": True, "boards": [{"token": "stripe", "company": "Stripe"}]}}}
    return http, cfg


def test_board_job_closes_when_it_disappears_and_reopens_when_back(tmp_path, load_fixture, fake_http):
    http, cfg = _greenhouse_only(load_fixture, fake_http)
    path = tmp_path / "jobs.json"
    scraper.scrape(cfg, _fit_keywords(), path, http, now=NOW)
    (qa,) = storage.load(path)
    assert (qa["board"], qa["closed_at"]) == ("stripe", None)

    http.responses[greenhouse.board_url("stripe")] = {"jobs": []}
    later = NOW + timedelta(days=1)
    result = scraper.scrape(cfg, _fit_keywords(), path, http, now=later)
    (closed,) = storage.load(path)
    assert result["sources"]["greenhouse"]["closed"] == 1
    assert closed["closed_at"] == later.isoformat()
    assert (closed["id"], closed["status"], closed["first_seen_at"]) == (qa["id"], qa["status"], qa["first_seen_at"])

    http.responses[greenhouse.board_url("stripe")] = load_fixture("greenhouse.json")
    result = scraper.scrape(cfg, _fit_keywords(), path, http, now=later + timedelta(days=1))
    (reopened,) = storage.load(path)
    assert result["sources"]["greenhouse"]["reopened"] == 1
    assert reopened["closed_at"] is None
    assert reopened["first_seen_at"] == qa["first_seen_at"]


def test_failed_board_marks_nothing_closed(tmp_path, load_fixture, fake_http):
    http, cfg = _greenhouse_only(load_fixture, fake_http)
    path = tmp_path / "jobs.json"
    scraper.scrape(cfg, _fit_keywords(), path, http, now=NOW)

    http.responses[greenhouse.board_url("stripe")] = ConnectionError("down")
    result = scraper.scrape(cfg, _fit_keywords(), path, http, now=NOW + timedelta(days=1))

    assert result["sources"]["greenhouse"]["closed"] == 0
    assert all(j["closed_at"] is None for j in storage.load(path))


def test_mark_closed_finds_board_of_jobs_saved_before_the_board_field():
    legacy = job("1", "https://a.test/1")
    legacy["board"] = None
    other_board = job("2", "https://a.test/2")
    other_board["company"] = "Elsewhere"
    jobs, closed, reopened = storage.mark_closed(
        [legacy, other_board], "lever", {"acme"}, set(), "2026-12-24T00:00:00+00:00", {"Acme": "acme"},
    )
    assert (closed, reopened) == (1, 0)
    assert jobs[0]["closed_at"] == "2026-12-24T00:00:00+00:00"
    assert jobs[1]["closed_at"] is None
    assert legacy["closed_at"] is None, "mark_closed must not mutate the stored dict"


def test_fetch_with_status_reports_boards_that_answered(load_fixture, fake_http):
    http = fake_http({
        greenhouse.board_url("stripe"): load_fixture("greenhouse.json"),
        greenhouse.board_url("broken"): RuntimeError("500"),
        lever.postings_url({"token": "tala"}): load_fixture("lever.json"),
        lever.postings_url({"token": "odd"}): {"error": "not a list"},
    })
    raw, ok = greenhouse.fetch_with_status({"boards": [{"token": "stripe"}, {"token": "broken"}]}, http)
    assert ok == {"stripe"}
    assert {item["_board"] for item in raw} == {"stripe"}

    raw, ok = lever.fetch_with_status({"companies": [{"token": "tala"}, {"token": "odd"}]}, http)
    assert ok == {"tala"}
    assert raw and {item["_board"] for item in raw} == {"tala"}
    assert {j["board"] for j in lever.parse(raw)} == {"tala"}


def _dated(title, posted=None, expires=None):
    j = make_job(source="lever", source_job_id=title, company="Acme", title=title, description="",
                 location="Worldwide", remote=True, apply_url=f"https://a.test/{title}",
                 posted_at=posted, first_seen_at=NOW.isoformat(), expires_at=expires)
    return j


def test_select_jobs_counts_old_and_expired_drops():
    parsed = [
        _dated("Junior QA Analyst", posted=(NOW - timedelta(days=2)).isoformat()),
        _dated("QA Tester", posted=(NOW - timedelta(days=30)).isoformat()),
        _dated("Test Analyst", posted=(NOW - timedelta(days=1)).isoformat(), expires=(NOW - timedelta(hours=2)).isoformat()),
        _dated("Software Test Engineer"),  # no posted date: first seen now, so recent
        _dated("Senior QA Engineer", posted=(NOW - timedelta(days=40)).isoformat()),
    ]
    kept, counts = scraper.select_jobs(parsed, default_profile(), max_age_days=7, now=NOW)
    assert counts == {"matched": 5, "dropped_senior": 1, "dropped_location": 0,
                      "dropped_old": 1, "dropped_expired": 1, "kept": 2}
    assert [j["title"] for j in kept] == ["Junior QA Analyst", "Software Test Engineer"]

    kept_all, counts_all = scraper.select_jobs(parsed, default_profile(), keep_all=True, max_age_days=7, now=NOW)
    assert len(kept_all) == counts_all["kept"] == 5


def test_scrape_with_max_age_adds_only_recent_jobs(tmp_path, load_fixture, fake_http):
    http, cfg = _greenhouse_only(load_fixture, fake_http)
    path = tmp_path / "jobs.json"
    # The fixture's QA job was first published 2026-09-01, far outside a 7-day window.
    result = scraper.scrape(cfg, _fit_keywords(), path, http, max_age_days=7, now=NOW)
    assert result["sources"]["greenhouse"]["dropped_old"] == 1
    assert result["added"] == 0
    assert json.loads(path.read_text(encoding="utf-8"))["max_age_days"] == 7


def test_max_age_days_survives_save_and_rescore(tmp_path):
    path = tmp_path / "jobs.json"
    storage.save(path, [job("1", "https://a.test/1")], "2026-12-01T00:00:00+00:00", max_age_days=7)
    assert storage.load_meta(path) == {"updated_at": "2026-12-01T00:00:00+00:00", "max_age_days": 7}

    scraper.rescore_file(_fit_keywords(), path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert (payload["updated_at"], payload["max_age_days"]) == ("2026-12-01T00:00:00+00:00", 7)


def _search_job(n, days_old=1, source="himalayas", **extra):
    j = make_job(source=source, source_job_id=str(n), company="Acme", title="Junior QA Analyst", description="",
                 location="Worldwide", remote=True, apply_url=f"https://apply.test/{n}",
                 posted_at=(NOW - timedelta(days=days_old)).isoformat(), first_seen_at=NOW.isoformat())
    j.update({"fit_score": 70, **extra})
    return j


def test_verify_open_closes_only_404_and_410(fake_http):
    jobs = [_search_job(1), _search_job(2), _search_job(3), _search_job(4), _search_job(5, source="remotejobs")]
    http = fake_http({
        "https://apply.test/1": 404,
        "https://apply.test/2": 403,
        "https://apply.test/3": ConnectionError("timeout"),
        "https://apply.test/4": 200,
        "https://apply.test/5": 410,
    })
    checked, counts = scraper.verify_open(jobs, http, NOW, 7)

    assert counts == {"checked": 5, "closed": 2, "open": 2, "errors": 1}
    assert [j["closed_at"] for j in checked] == [NOW.isoformat(), None, None, None, NOW.isoformat()]
    assert [(j["id"], j["status"], j["first_seen_at"]) for j in checked] == [
        (j["id"], j["status"], j["first_seen_at"]) for j in jobs
    ]
    assert all(j["closed_at"] is None for j in jobs), "verify_open must not mutate the input"


def test_verify_open_skips_board_old_closed_and_unfit_jobs(fake_http):
    jobs = [
        _search_job(1, source="greenhouse"),
        _search_job(2, days_old=20),
        _search_job(3, closed_at="2026-12-20T00:00:00+00:00"),
        _search_job(4, fit_score=0),
        _search_job(5),
    ]
    http = fake_http({"https://apply.test/5": 200})
    _, counts = scraper.verify_open(jobs, http, NOW, 7)
    assert counts["checked"] == 1
    assert [url for url, _ in http.calls] == ["https://apply.test/5"]


def test_verify_open_respects_request_cap_newest_first(fake_http):
    jobs = [_search_job(n, days_old=n / 100) for n in range(scraper.VERIFY_LIMIT + 15)]
    http = fake_http({j["apply_url"]: 200 for j in jobs})
    _, counts = scraper.verify_open(list(reversed(jobs)), http, NOW, 7)
    assert counts["checked"] == len(http.calls) == scraper.VERIFY_LIMIT
    assert [url for url, _ in http.calls] == [j["apply_url"] for j in jobs[: scraper.VERIFY_LIMIT]]


def test_verify_file_keeps_meta(tmp_path, fake_http):
    path = tmp_path / "jobs.json"
    storage.save(path, [_search_job(1)], "2026-12-01T00:00:00+00:00", max_age_days=7)
    counts = scraper.verify_file(path, fake_http({"https://apply.test/1": 404}), 7, now=NOW)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert counts["closed"] == 1
    assert (payload["updated_at"], payload["max_age_days"]) == ("2026-12-01T00:00:00+00:00", 7)
    assert payload["jobs"][0]["closed_at"] == NOW.isoformat()
