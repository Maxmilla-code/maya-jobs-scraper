"""Freshness rules: is_recent, is_expired, is_active and job_age_days, plus the source details they rely on
(Greenhouse uses first_published only, Himalayas expiryDate maps to expires_at)."""

from datetime import datetime, timedelta, timezone

import pytest

from normalize import is_active, is_expired, is_recent, job_age_days, make_job
from sources import greenhouse, himalayas

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.isoformat()


def job(posted=None, first_seen=None, expires=None, closed=None):
    j = make_job(
        source="himalayas", source_job_id="1", company="Acme", title="Junior QA Analyst",
        description="", location="Remote", remote=True, apply_url="https://a.test/1",
        posted_at=posted, first_seen_at=first_seen or iso(NOW), expires_at=expires,
    )
    j["closed_at"] = closed
    return j


def test_job_posted_two_days_ago_is_active():
    j = job(posted=iso(NOW - timedelta(days=2)))
    assert job_age_days(j, NOW) == pytest.approx(2)
    assert is_recent(j, 7, NOW)
    assert not is_expired(j, NOW)
    assert is_active(j, NOW, 7)


def test_job_posted_ten_days_ago_is_too_old():
    j = job(posted=iso(NOW - timedelta(days=10)))
    assert job_age_days(j, NOW) == pytest.approx(10)
    assert not is_recent(j, 7, NOW)
    assert not is_active(j, NOW, 7)


def test_exactly_max_age_still_counts_as_recent():
    assert is_recent(job(posted=iso(NOW - timedelta(days=7))), 7, NOW)


def test_job_without_posted_date_uses_first_seen():
    j = job(first_seen=iso(NOW - timedelta(days=1)))
    assert j["posted_at"] is None
    assert job_age_days(j, NOW) == pytest.approx(1)
    assert is_active(j, NOW, 7)


def test_posted_date_wins_over_first_seen():
    # An old job scraped for the first time today is still old.
    j = job(posted=iso(NOW - timedelta(days=30)), first_seen=iso(NOW))
    assert not is_recent(j, 7, NOW)


def test_job_with_no_dates_is_not_recent():
    j = job()
    j["first_seen_at"] = None
    assert job_age_days(j, NOW) is None
    assert not is_recent(j, 7, NOW)


def test_expired_himalayas_job_is_not_active_even_if_recent():
    j = job(posted=iso(NOW - timedelta(days=1)), expires=int((NOW - timedelta(hours=1)).timestamp()))
    assert is_recent(j, 7, NOW)
    assert is_expired(j, NOW)
    assert not is_active(j, NOW, 7)


def test_future_expiry_is_not_expired():
    j = job(posted=iso(NOW), expires=iso(NOW + timedelta(days=3)))
    assert not is_expired(j, NOW)
    assert is_active(j, NOW, 7)


def test_closed_job_is_not_active():
    j = job(posted=iso(NOW), closed=iso(NOW))
    assert not is_active(j, NOW, 7)


def test_make_job_sets_liveness_fields():
    j = make_job(
        source="greenhouse", source_job_id="9", company="Acme", title="QA Tester", description="",
        location="Remote", remote=True, apply_url="https://a.test/9", first_seen_at="2026-12-20T00:00:00+00:00",
        expires_at="2026-12-31T00:00:00Z", board="acme",
    )
    assert j["last_seen_at"] == j["first_seen_at"] == "2026-12-20T00:00:00+00:00"
    assert j["expires_at"] == "2026-12-31T00:00:00+00:00"
    assert j["board"] == "acme"
    assert j["closed_at"] is None


def test_greenhouse_uses_first_published_only(load_fixture):
    jobs = greenhouse.parse(load_fixture("greenhouse.json")["jobs"])
    qa, sales = jobs
    assert qa["posted_at"] == "2026-09-01T16:36:00+00:00"
    # No first_published: updated_at is not used, since any edit to an old posting would make it look new.
    assert sales["posted_at"] is None


def test_himalayas_maps_expiry_date(load_fixture):
    first, second = himalayas.parse(load_fixture("himalayas.json")["jobs"])
    assert first["expires_at"] == "2026-12-24T10:58:00+00:00"
    assert second["expires_at"] is None
