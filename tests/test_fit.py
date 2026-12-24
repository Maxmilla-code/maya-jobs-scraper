"""Fit scoring: title tiers, years-of-experience parsing, each entry-level and Kenya-eligibility rule and
their precedence, score arithmetic and the zero-score rules. Uses realistic postings from fixtures/fit_examples.json."""

import pytest

from normalize import (
    FIT_FIELDS,
    build_profile,
    classify_entry_level,
    classify_kenya_eligibility,
    default_profile,
    enrich_job,
    make_job,
    match_title,
    min_years_required,
    score_job,
)


def job(title="QA Tester", description="", location="Remote", remote=True, source="lever", **extra):
    return make_job(
        source=source, source_job_id=f"{title}-{location}", company="Acme", title=title,
        description=description, location=location, remote=remote, apply_url=f"https://x.test/{title}",
        **extra,
    )


@pytest.fixture
def examples(load_fixture):
    return {
        e["key"]: job(e["title"], e["description"], e["location"], e["remote"])
        for e in load_fixture("fit_examples.json")
    }


# --- title matching ---------------------------------------------------------

@pytest.mark.parametrize("title,tier", [
    ("Junior QA Analyst", "strong"),
    ("QA Tester (Manual or Automation)", "strong"),
    ("Business Analyst / QA Analyst", "strong"),
    ("Payments QA Analyst", "strong"),
    ("Technical Support Analyst", "strong"),
    ("Implementation Analyst - Fintech", "strong"),
    ("Software Test Engineer (Junior)", "strong"),
    ("SDET", "junior_only"),
    ("QA Engineer", "junior_only"),
    ("Business Analyst", "broad"),
    ("Support Analyst, Payments", "broad"),
])
def test_match_title_tiers(title, tier):
    assert match_title(job(title))[0] == tier


@pytest.mark.parametrize("title", ["Product Manager", "Data Analyst", "Backend Engineer", "Attestation Specialist"])
def test_match_title_rejects_other_roles(title):
    assert match_title(job(title)) is None


# --- years of experience ----------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("You have 3+ years of experience.", 3),
    ("2-4 years experience in QA", 2),
    ("2 to 4 years of relevant experience", 2),
    ("At least 2 years in a testing role", 2),
    ("A minimum of 3 years of experience", 3),
    ("0-1 years of experience", 0),
    ("Experience: 1 year with Postman", 1),
    ("Two years of experience with SQL", 2),
    ("5+ years overall and 2+ years with Selenium", 2),
])
def test_min_years_required(text, expected):
    assert min_years_required(text)[0] == expected


@pytest.mark.parametrize("text", [
    "We have been building payments for 20 years.",
    "This is a 2 year contract.",
    "No numbers here.",
])
def test_min_years_ignores_unrelated_numbers(text):
    assert min_years_required(text) is None


# --- entry level ------------------------------------------------------------

@pytest.mark.parametrize("title", ["Senior QA Engineer", "Lead QA Analyst", "QA Engineer II", "Sr. Test Analyst", "QA Manager"])
def test_senior_titles_are_not_entry_level(title):
    assert classify_entry_level(job(title))[0] == "no"


def test_roman_numerals_are_case_sensitive():
    assert classify_entry_level(job("QA Engineer II"))[0] == "no"
    assert classify_entry_level(job("QA Engineer ii"))[0] != "no"


@pytest.mark.parametrize("title", ["Junior QA Analyst", "QA Intern", "Jr. Tester", "Associate QA Engineer", "Graduate Test Analyst"])
def test_junior_titles_are_entry_level(title):
    value, reasons = classify_entry_level(job(title))
    assert value == "yes"
    assert reasons[0].startswith("title says ")


def test_years_requirement_beats_junior_title():
    assert classify_entry_level(job("Junior QA Engineer", "3+ years of experience required"))[0] == "no"


def test_himalayas_seniority_is_used():
    assert classify_entry_level(job("QA Engineer", seniority=["Entry-level"])) == ("yes", ["listed as entry-level"])
    assert classify_entry_level(job("QA Engineer", seniority=["Senior"]))[0] == "no"
    assert classify_entry_level(job("QA Engineer", seniority=["Mid-level"]))[0] == "unknown"


@pytest.mark.parametrize("description,reason", [
    ("A great early career opportunity.", "mentions early career"),
    ("No experience required.", "mentions no experience required"),
    ("1 year of experience with testing tools.", "1 year"),
])
def test_description_signals_make_entry_level_likely(description, reason):
    assert classify_entry_level(job("QA Tester", description)) == ("likely", [reason])


def test_entry_level_unknown_without_signals():
    assert classify_entry_level(job("QA Tester", "Test our app.")) == ("unknown", [])


def test_graduate_in_description_alone_is_not_a_junior_signal():
    assert classify_entry_level(job("QA Tester", "A graduate degree is a plus."))[0] == "unknown"


# --- Kenya eligibility ------------------------------------------------------

@pytest.mark.parametrize("location,remote,expected", [
    ("Nairobi, Kenya", False, "yes"),
    ("Mombasa", False, "yes"),
    ("Remote - Africa", True, "yes"),
    ("Remote (EMEA)", True, "yes"),
    ("Worldwide", True, "yes"),
    ("Remote", True, "likely"),
    ("", True, "likely"),
    ("Lagos, Nigeria", True, "unknown"),
    ("Unspecified", False, "unknown"),
    ("London, UK", False, "no"),
    ("Remote - United States", True, "no"),
    ("Denver, CO; Remote", True, "no"),
    ("Remote, LATAM", True, "no"),
    ("Taiwan (restricted)", True, "no"),
    ("Hong Kong", True, "no"),
    ("Quezon City, Remote, PH", True, "no"),
    ("South Africa", True, "unknown"),
    ("Remote (EAT)", True, "yes"),
    ("Remote, UTC+3 overlap", True, "yes"),
    ("Remote - Flexible hours", True, "likely"),
    ("Albania, Algeria, Angola, Argentina, Armenia, Australia", True, "no"),
])
def test_kenya_eligibility_by_location(location, remote, expected):
    assert classify_kenya_eligibility(job(location=location, remote=remote))[0] == expected


@pytest.mark.parametrize("description", [
    "This role is US only.",
    "Candidates must be authorized to work in the United States.",
    "You must reside in Germany.",
    "Requires an active security clearance.",
])
def test_blocked_phrases_close_remote_jobs(description):
    assert classify_kenya_eligibility(job(description=description))[0] == "no"


def test_kenya_beats_blocked_phrases():
    j = job(location="Nairobi", remote=False, description="Applicants must be authorized to work in the US.")
    assert classify_kenya_eligibility(j)[0] == "yes"


def test_emea_counts_as_a_pass_even_with_a_residence_rule():
    j = job(location="Remote - EMEA", description="You must reside in EMEA.")
    assert classify_kenya_eligibility(j)[0] == "yes"


def test_worldwide_does_not_override_us_only():
    j = job(location="Remote (Worldwide)", description="US only, no exceptions.")
    assert classify_kenya_eligibility(j)[0] == "no"


def test_global_in_description_is_not_an_open_signal():
    j = job(location="Remote", description="Join a global payments company.")
    assert classify_kenya_eligibility(j)[0] == "likely"


def test_explicit_description_phrase_is_an_open_signal():
    j = job(location="Remote", description="You can work from anywhere in the world.")
    assert classify_kenya_eligibility(j)[0] == "yes"


def test_himalayas_restrictions_are_authoritative():
    open_to_kenya = job(source="himalayas", location="Kenya, Nigeria", location_restrictions=["Kenya", "Nigeria"])
    closed = job(source="himalayas", location="Indonesia", location_restrictions=["Indonesia"])
    assert classify_kenya_eligibility(open_to_kenya)[0] == "yes"
    assert classify_kenya_eligibility(closed) == ("no", ["restricted to Indonesia"])


def test_south_africa_is_not_the_africa_region_signal():
    j = job(source="himalayas", location="South Africa", location_restrictions=["South Africa"])
    assert classify_kenya_eligibility(j)[0] == "no"
    long_list = job(location="Albania, Algeria, Angola, South Africa, Spain, Sweden")
    assert classify_kenya_eligibility(long_list) == ("no", ["lists 6 places, not Kenya"])


def test_kenya_in_a_long_allow_list_is_open_but_not_kenya_based():
    countries = ["Afghanistan", "Albania", "Algeria", "Kenya", "Spain", "Zambia"]
    j = job(source="himalayas", location=", ".join(countries), location_restrictions=countries)
    assert classify_kenya_eligibility(j) == ("yes", ["Kenya among 6 allowed countries"])
    assert enrich_job(j)["kenya_based"] is False
    assert enrich_job(job(location="Nairobi, Kenya; Remote"))["kenya_based"] is True


def test_legacy_himalayas_rows_use_location_as_restrictions():
    legacy = job(source="himalayas", location="United States")
    del legacy["location_restrictions"]
    assert classify_kenya_eligibility(legacy)[0] == "no"
    legacy["location"] = "Worldwide"
    assert classify_kenya_eligibility(legacy)[0] == "yes"


# --- scoring ----------------------------------------------------------------

def test_fixture_examples_classify_as_expected(examples):
    expected = {
        "junior_worldwide": ("yes", "yes"),
        "senior": ("no", "likely"),
        "us_only": ("unknown", "no"),
        "nairobi_associate": ("yes", "yes"),
        "emea_implementation": ("unknown", "yes"),
        "ba_three_years": ("no", "likely"),
        "sf_onsite": ("unknown", "no"),
        "sdet_plain": ("unknown", "likely"),
        "sdet_junior": ("likely", "likely"),
        "qa_engineer_unknown": ("unknown", "likely"),
    }
    actual = {key: (classify_entry_level(j)[0], classify_kenya_eligibility(j)[0]) for key, j in examples.items()}
    assert actual == expected


@pytest.mark.parametrize("key", ["senior", "us_only", "ba_three_years", "sf_onsite"])
def test_not_entry_level_or_not_open_to_kenya_scores_zero(examples, key):
    assert score_job(examples[key])[0] == 0


def test_scoring_order(examples):
    scores = {key: score_job(j)[0] for key, j in examples.items()}
    assert scores["nairobi_associate"] > scores["junior_worldwide"] > scores["emea_implementation"]
    assert scores["emea_implementation"] > scores["qa_engineer_unknown"]
    assert scores["sdet_junior"] > scores["sdet_plain"]
    assert all(0 <= s <= 100 for s in scores.values())


def test_strong_matches_reach_the_viewer_threshold(examples):
    for key in ("nairobi_associate", "junior_worldwide", "emea_implementation"):
        assert score_job(examples[key])[0] >= 60, key
    assert score_job(examples["qa_engineer_unknown"])[0] < 60


def test_off_target_title_scores_zero():
    score, reasons = score_job(job("Paid Advertising Specialist", location="Worldwide"))
    assert (score, reasons[0]) == (0, "title is not a target role")


def test_fintech_terms_add_a_bonus_and_a_reason():
    plain = job("QA Tester", location="Worldwide")
    fintech = job("Payments QA Analyst", location="Worldwide")
    plain_score, _ = score_job(plain)
    fintech_score, reasons = score_job(fintech)
    assert fintech_score > plain_score
    assert "fintech: payments" in reasons


def test_reasons_are_short_and_capped(examples):
    _, reasons = score_job(examples["nairobi_associate"])
    assert reasons[0] == "title: Associate QA Engineer"
    assert "location: Nairobi" in reasons
    assert len(reasons) <= 4


def test_enrich_job_adds_fields_without_touching_identity(examples):
    original = dict(examples["nairobi_associate"], status="saved", first_seen_at="2026-01-01T00:00:00+00:00")
    enriched = enrich_job(original)
    assert set(FIT_FIELDS) <= set(enriched)
    assert enriched["kenya_based"] is True
    assert {k: enriched[k] for k in ("id", "status", "first_seen_at")} == {
        "id": original["id"], "status": "saved", "first_seen_at": "2026-01-01T00:00:00+00:00",
    }
    assert "fit_score" not in original


def test_profile_is_configurable():
    profile = build_profile({
        "title_keywords": {"strong": ["Data Analyst"]},
        "kenya_places": ["Kenya"],
        "kenya_ok_signals": {"location": ["worldwide"]},
    })
    j = job("Data Analyst", location="Worldwide")
    assert match_title(j, profile) == ("strong", "Data Analyst")
    assert match_title(j, default_profile()) is None
    assert score_job(j, profile)[0] > 0
