"""Normalization helpers: the keyword filter, HTML to text, truncation, stable ids, URL canonicalization and date parsing."""

import pytest

from normalize import (
    DISPLAY_LIMIT,
    FULL_TEXT_LIMIT,
    canonical_url,
    compile_keywords,
    filter_jobs,
    html_to_text,
    make_id,
    make_job,
    matches_keywords,
    to_iso,
    truncate,
)

KEYWORDS = ["QA", "quality assurance", "test", "tester", "testing", "SDET", "reconciliation", "automation"]


def job(title, description=""):
    return make_job(
        source="lever", source_job_id=title, company="Acme", title=title,
        description=description, location="Remote", remote=True, apply_url=f"https://x.test/{title}",
    )


@pytest.mark.parametrize("title", [
    "QA Engineer", "Junior qa analyst", "Quality  Assurance Lead", "Software Tester", "SDET II",
    "Payments Reconciliation Analyst", "Test Automation Engineer", "Manual Testing Specialist", "QA/QC Officer",
])
def test_keyword_matches_titles(title):
    assert matches_keywords(job(title), compile_keywords(KEYWORDS))


@pytest.mark.parametrize("title", ["Product Manager", "Attestation Specialist", "Latest Trends Writer", "Aqaba Office Manager"])
def test_keyword_is_whole_word(title):
    assert not matches_keywords(job(title), compile_keywords(KEYWORDS))


def test_keyword_matches_description_only_when_field_enabled():
    j = job("Backend Engineer", "<p>You will write automation for our CI.</p>")
    pattern = compile_keywords(KEYWORDS)
    assert matches_keywords(j, pattern, ("title", "description"))
    assert not matches_keywords(j, pattern, ("title",))


def test_filter_jobs_uses_configurable_keywords():
    jobs = [job("QA Engineer"), job("Data Analyst")]
    assert [j["title"] for j in filter_jobs(jobs, KEYWORDS)] == ["QA Engineer"]
    assert [j["title"] for j in filter_jobs(jobs, ["analyst"])] == ["Data Analyst"]


def test_empty_keyword_list_is_an_error():
    with pytest.raises(ValueError):
        compile_keywords(["", "  "])


def test_html_to_text_keeps_paragraphs_and_strips_tags():
    raw = "<h2>Role</h2><p>Hello&nbsp;<b>world</b></p><script>bad()</script><ul><li>One</li><li>Two</li></ul>"
    assert html_to_text(raw) == "Role\n\nHello world\n\n- One\n- Two"


def test_html_to_text_handles_escaped_html_and_empty():
    assert html_to_text("&lt;p&gt;Fish &amp;amp; chips&lt;/p&gt;") == "Fish & chips"
    assert html_to_text(None) == ""


def test_description_is_capped_for_display_but_full_text_kept():
    long_text = "word " * 400
    j = job("QA Engineer", long_text)
    assert len(j["description"]) <= DISPLAY_LIMIT
    assert j["description"].endswith("...")
    assert len(j["description_full"]) > DISPLAY_LIMIT


def test_full_description_is_capped():
    j = job("QA Engineer", "word " * 3000)
    assert len(j["description_full"]) <= FULL_TEXT_LIMIT
    assert j["description_full"].endswith("...")


def test_truncate_leaves_short_text_alone():
    assert truncate("short") == "short"


def test_id_is_stable_and_source_specific():
    assert make_id("lever", "abc") == make_id("lever", "abc")
    assert make_id("lever", "abc") != make_id("greenhouse", "abc")
    assert len(make_id("lever", "abc")) == 16


def test_canonical_url_ignores_tracking_and_trailing_slash():
    a = canonical_url("https://Himalayas.app/jobs/qa/?utm_source=api&utm_medium=x#top")
    b = canonical_url("https://himalayas.app/jobs/qa")
    assert a == b
    assert canonical_url("https://stripe.com/jobs/search?gh_jid=1") != canonical_url("https://stripe.com/jobs/search?gh_jid=2")
    assert canonical_url("") == ""


@pytest.mark.parametrize("value,expected", [
    (1796239823, "2026-12-02T19:30:23+00:00"),
    (1796239823000, "2026-12-02T19:30:23+00:00"),
    ("2026-12-20T09:00:00Z", "2026-12-20T09:00:00+00:00"),
    ("2026-09-01T12:36:00-04:00", "2026-09-01T16:36:00+00:00"),
    (None, None),
    ("not a date", None),
])
def test_to_iso(value, expected):
    assert to_iso(value) == expected


def test_make_job_rejects_unknown_source():
    with pytest.raises(ValueError):
        make_job(source="linkedin", source_job_id=1, company="x", title="QA", description="",
                 location="", remote=True, apply_url="https://x")
