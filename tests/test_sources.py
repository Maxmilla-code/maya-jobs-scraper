"""One parser test per source against a saved API response (tests/fixtures), plus pagination, auth headers,
the Himalayas country filter, and a failing board being skipped. No network access."""

from sources import greenhouse, himalayas, lever, remotejobs
from normalize import make_id


def test_himalayas_parse(load_fixture):
    jobs = himalayas.parse(load_fixture("himalayas.json")["jobs"])

    assert len(jobs) == 2
    job = jobs[0]
    assert job["source"] == "himalayas"
    assert job["id"] == make_id("himalayas", "https://himalayas.app/companies/payco/jobs/junior-qa-engineer")
    assert job["company"] == "PayCo"
    assert job["title"] == "Junior QA Engineer"
    assert job["location"] == "Kenya, Nigeria"
    assert job["remote"] is True
    assert job["apply_url"].startswith("https://himalayas.app/companies/payco/jobs/junior-qa-engineer")
    assert job["posted_at"] == "2026-12-02T19:30:23+00:00"
    assert "<" not in job["description"]
    assert "- Write test cases" in job["description_full"]
    assert job["status"] == "new"
    assert jobs[1]["location"] == "Worldwide"


def test_himalayas_fetch_paginates_and_sends_key(load_fixture, fake_http, monkeypatch):
    monkeypatch.setenv("HIMALAYAS_API_KEY", "secret")
    page = load_fixture("himalayas.json")
    http = fake_http({himalayas.SEARCH_URL: page})
    raw = himalayas.fetch({"queries": ["QA"], "max_pages": 3}, http)

    # totalCount is 2 and one page returned 2 jobs, so it stops after page 1.
    assert len(raw) == 2
    assert http.calls == [(himalayas.SEARCH_URL, {"q": "QA", "page": 1})]


def test_himalayas_fetch_sends_country_filter(load_fixture, fake_http):
    http = fake_http({himalayas.SEARCH_URL: load_fixture("himalayas.json")})
    himalayas.fetch({"queries": ["junior QA"], "country": "KE"}, http)
    assert http.calls == [(himalayas.SEARCH_URL, {"q": "junior QA", "page": 1, "country": "KE"})]


def test_remotejobs_parse(load_fixture):
    jobs = remotejobs.parse(load_fixture("remotejobs.json")["data"])

    assert [j["company"] for j in jobs] == ["Acme Corp", "FintechCo"]
    first, second = jobs
    assert first["source"] == "remotejobs"
    assert first["remote"] is True
    assert first["apply_url"] == "https://remotejobs.org/remote-jobs/qa-automation-engineer-acme"
    assert first["posted_at"] == "2026-12-21T01:10:40+00:00"
    assert first["description"].startswith("Build Playwright suites.")
    assert second["remote"] is False
    assert second["posted_at"] == "2026-12-20T09:00:00+00:00"


def test_remotejobs_fetch_stops_when_no_more_pages(load_fixture, fake_http):
    http = fake_http({remotejobs.JOBS_URL: load_fixture("remotejobs.json")})
    raw = remotejobs.fetch({"categories": ["quality-assurance"], "max_pages": 5}, http)

    assert len(raw) == 2
    assert len(http.calls) == 1
    assert http.calls[0][1] == {"category": "quality-assurance", "limit": 50, "offset": 0}


def test_greenhouse_parse_unescapes_html(load_fixture):
    jobs = greenhouse.parse(load_fixture("greenhouse.json")["jobs"])

    job = jobs[0]
    assert job["source"] == "greenhouse"
    assert job["source_job_id"] == "8127182"
    assert job["company"] == "Stripe"
    assert job["location"] == "Nairobi, Kenya; Remote"
    assert job["remote"] is True
    assert job["apply_url"] == "https://stripe.com/jobs/search?gh_jid=8127182"
    assert job["posted_at"] == "2026-09-01T16:36:00+00:00"
    assert job["description_full"] == "About the role\n\nYou will own end-to-end testing & release quality."
    assert jobs[1]["remote"] is False


def test_greenhouse_fetch_skips_failing_board(load_fixture, fake_http):
    good = load_fixture("greenhouse.json")
    http = fake_http({
        greenhouse.board_url("broken"): RuntimeError("404"),
        greenhouse.board_url("stripe"): good,
    })
    cfg = {"boards": [{"token": "broken"}, {"token": "stripe", "company": "Stripe"}, {"token": "off", "enabled": False}]}

    raw = greenhouse.fetch(cfg, http)

    assert len(raw) == 2
    assert all(item["_company"] == "Stripe" for item in raw)
    assert [url for url, _ in http.calls] == [greenhouse.board_url("broken"), greenhouse.board_url("stripe")]


def test_lever_parse(load_fixture):
    jobs = lever.parse(load_fixture("lever.json"))

    job = jobs[0]
    assert job["source"] == "lever"
    assert job["company"] == "Tala"
    assert job["title"] == "Web/App Test Engineer"
    assert job["location"] == "Nairobi"
    assert job["remote"] is True
    assert job["apply_url"] == "https://jobs.lever.co/tala/1e519fbd-ce6a-47ce-a13f-14eaf9e79e5e"
    assert job["posted_at"] == "2026-10-21T09:37:46+00:00"
    assert "- Write automated tests" in job["description_full"]
    assert "We value curiosity." in job["description_full"]
    assert jobs[1]["remote"] is False


def test_himalayas_keeps_seniority_and_restrictions(load_fixture):
    raw = load_fixture("himalayas.json")["jobs"]
    raw[0]["seniority"] = ["Entry-level"]
    first, second = himalayas.parse(raw)
    assert first["seniority"] == ["Entry-level"]
    assert first["location_restrictions"] == ["Kenya", "Nigeria"]
    assert (second["seniority"], second["location_restrictions"]) == ([], [])


def test_remotejobs_adds_scope_to_location():
    base = {"id": "1", "title": "QA Tester", "apply_url": "https://r.test/1"}
    jobs = remotejobs.parse([
        {**base, "location": "Remote", "location_normalization": {"work_arrangement": "remote", "scope": "worldwide"}},
        {**base, "id": "2", "location": "Remote (Worldwide)", "location_normalization": {"scope": "worldwide"}},
        {**base, "id": "3", "location": "", "location_normalization": {"scope": "worldwide"}},
    ])
    assert [j["location"] for j in jobs] == ["Remote (worldwide)", "Remote (Worldwide)", "Worldwide"]


def test_greenhouse_adds_office_names_to_location():
    item = {
        "id": 1, "title": "QA Analyst", "absolute_url": "https://g.test/1",
        "location": {"name": "Remote"},
        "offices": [{"name": "Nairobi"}, {"name": "Remote"}, {"name": "Lagos"}],
    }
    assert greenhouse.parse([item])[0]["location"] == "Remote; Nairobi; Lagos"
    assert greenhouse.parse([{**item, "location": {}}])[0]["location"] == "Nairobi; Remote; Lagos"


def test_lever_combines_all_locations_and_country():
    item = {
        "id": "a", "text": "QA Analyst", "hostedUrl": "https://l.test/a",
        "categories": {"location": "Remote", "allLocations": ["Remote", "Nairobi"]},
        "country": "KE", "workplaceType": "remote",
    }
    job = lever.parse([item])[0]
    assert job["location"] == "Remote; Nairobi; Kenya"
    assert job["remote"] is True


def test_lever_eu_region_url():
    assert lever.postings_url({"token": "acme", "region": "eu"}) == "https://api.eu.lever.co/v0/postings/acme"
    assert lever.postings_url({"token": "acme"}) == "https://api.lever.co/v0/postings/acme"
