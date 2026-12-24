"""Everything that does not touch the network: the shared job schema and the rules that judge a job.

The module has four parts, top to bottom:

1. Text helpers: HTML to plain text, truncation, stable ids, URL canonicalization, timestamps.
2. `make_job`: the one place a job dict is built, so every source produces the same schema.
3. Freshness (`is_recent`, `is_expired`, `is_active`): is the job recent and still open?
4. Fit scoring for an entry-level candidate based in Kenya: a title filter, two classifiers
   (`classify_entry_level`, `classify_kenya_eligibility`) and `score_job`, which combines them.

Every function here is pure: no I/O, and the current time is passed in. That is what makes the
rules easy to test against the realistic postings in tests/fixtures/. The word lists that drive
the classifiers live in config/keywords.yaml, not in code.

The classifiers are best-effort guesses. The job APIs have no "can a Kenyan apply" or "years of
experience" field, so both are inferred from free text, and each classifier returns short
human-readable reasons so a wrong guess can be understood and fixed in the config.
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import yaml

DISPLAY_LIMIT = 600  # characters of the short description shown on a card
# Keeps jobs.json small enough for a fast page load; the apply link has the complete posting.
FULL_TEXT_LIMIT = 5000
SOURCES = ("himalayas", "remotejobs", "greenhouse", "lever")
# Query parameters that only record where a click came from. They are ignored when comparing URLs
# (utm_* parameters are ignored too), so the same job reached through two links counts as one.
TRACKING_PARAMS = {"gh_src", "ref", "source", "lever-source", "lever-origin"}

# Tags that start a new line when HTML is turned into plain text.
_BLOCK_TAGS = {
    "p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
    "tr", "table", "section", "article", "blockquote", "pre", "hr",
}
_SKIP_TAGS = {"script", "style"}


class _TextExtractor(HTMLParser):
    """Collects the text of an HTML document, with line breaks for block tags and "- " for list items.
    Text inside <script> and <style> is skipped."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in _BLOCK_TAGS and tag != "li":
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)


def html_to_text(raw: str | None) -> str:
    """Convert HTML (or HTML-escaped HTML, as Greenhouse returns) to plain text with paragraph breaks."""
    if not raw:
        return ""
    if "<" not in raw and "&lt;" in raw:
        raw = html.unescape(raw)
    parser = _TextExtractor()
    parser.feed(raw)
    parser.close()
    text = "".join(parser.parts).replace("\xa0", " ")
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in text.split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def collapse_whitespace(text: str) -> str:
    """Replace every run of whitespace (newlines included) with one space and trim the ends."""
    return re.sub(r"\s+", " ", text).strip()


def truncate(text: str, limit: int = DISPLAY_LIMIT) -> str:
    """Shorten to at most `limit` characters on a word boundary, ending with '...'."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 3]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,.;:-") + "..."


def make_id(source: str, source_job_id: str | int) -> str:
    """Stable 16-character id from the source name and that source's own job id.

    The same posting always gets the same id, which is how a re-scrape recognises a stored job and
    how the viewer keeps your saved/skipped choices across scrapes.
    """
    return hashlib.sha1(f"{source}:{source_job_id}".encode("utf-8")).hexdigest()[:16]


def canonical_url(url: str | None) -> str:
    """Normalize a URL for duplicate detection: lowercase host, no tracking params, fragment or trailing slash."""
    if not url:
        return ""
    parts = urlsplit(url.strip())
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, urlencode(sorted(query)), ""))


def to_iso(value) -> str | None:
    """Accept Unix seconds, Unix milliseconds or an ISO string; return an ISO 8601 UTC timestamp or None."""
    if value is None or value == "":
        return None
    try:
        if isinstance(value, (int, float)):
            seconds = value / 1000 if value > 1e12 else value
            dt = datetime.fromtimestamp(seconds, tz=timezone.utc)
        else:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def now_iso() -> str:
    """The current UTC time as an ISO 8601 string without microseconds."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def make_job(
    *,
    source: str,
    source_job_id: str | int,
    company: str,
    title: str,
    description: str | None,
    location: str | None,
    remote: bool,
    apply_url: str,
    posted_at=None,
    first_seen_at: str | None = None,
    seniority: Iterable[str] | None = None,
    location_restrictions: Iterable[str] | None = None,
    expires_at=None,
    board: str | None = None,
) -> dict:
    """Build one job dict in the shared schema. Every source's `parse()` ends here.

    Text is cleaned (HTML to plain text, whitespace collapsed, a 600-character `description` for the
    card and a longer `description_full`), dates become UTC ISO strings, and `status` starts as
    "new". The id comes from `make_id`, so it is stable across runs.

    Args:
        source: one of SOURCES; anything else raises ValueError.
        source_job_id: the id the source itself uses for the job.
        posted_at / expires_at: Unix seconds or milliseconds, or an ISO string; None when unknown.
        first_seen_at: when this scraper first saw the job; defaults to now.
        seniority, location_restrictions, expires_at: structured hints some sources provide
            (Himalayas). The fit classifiers use the first two.
        board: the Greenhouse or Lever token the job was listed on, used to detect closed jobs.

    The last four fields of the result (`expires_at`, `board`, `last_seen_at`, `closed_at`) are the
    "liveness" fields: they are the only ones a later scrape may update on a stored job.
    """
    if source not in SOURCES:
        raise ValueError(f"Unknown source: {source}")
    full_text = html_to_text(description)
    seen = first_seen_at or now_iso()
    return {
        "id": make_id(source, source_job_id),
        "company": (company or "").strip() or "Unknown company",
        "title": collapse_whitespace(title or ""),
        "description": truncate(collapse_whitespace(full_text)),
        "description_full": truncate(full_text, FULL_TEXT_LIMIT),
        "location": (location or "").strip() or ("Remote" if remote else "Unspecified"),
        "remote": bool(remote),
        "apply_url": (apply_url or "").strip(),
        "source": source,
        "source_job_id": str(source_job_id),
        "posted_at": to_iso(posted_at),
        "first_seen_at": seen,
        "status": "new",
        "seniority": [str(s) for s in seniority or [] if s],
        "location_restrictions": [str(r) for r in location_restrictions or [] if r],
        "expires_at": to_iso(expires_at),
        "board": board or None,
        "last_seen_at": seen,
        "closed_at": None,
    }


# ---------------------------------------------------------------------------
# Freshness: is the job recent and still accepting applications?
# All functions take `now` explicitly so they stay pure.
# ---------------------------------------------------------------------------

def _parse_iso(value: str | None) -> datetime | None:
    """Parse an ISO timestamp into an aware datetime (naive input is taken as UTC); None if missing or invalid."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def job_age_days(job: dict, now: datetime) -> float | None:
    """Days since the job was posted, or since we first saw it when the source gave no posted date."""
    when = _parse_iso(job.get("posted_at")) or _parse_iso(job.get("first_seen_at"))
    if when is None:
        return None
    return (now - when).total_seconds() / 86400


def is_recent(job: dict, max_age_days: float, now: datetime) -> bool:
    """True when the job is at most `max_age_days` old (exactly that old still counts). A job with no dates is not recent."""
    age = job_age_days(job, now)
    return age is not None and age <= max_age_days


def is_expired(job: dict, now: datetime) -> bool:
    """True when the source gave an expiry date and it has passed. No expiry date means not expired."""
    expires = _parse_iso(job.get("expires_at"))
    return expires is not None and expires <= now


def is_active(job: dict, now: datetime, max_age_days: float) -> bool:
    """Recent, not past its expiry date, and not marked closed by a board check or link check.

    "Active" is an inference, not a fact: only Himalayas sends an expiry date, and only the board
    sources reveal a closed job. A job can fill between two scrapes.
    """
    return not job.get("closed_at") and not is_expired(job, now) and is_recent(job, max_age_days, now)


def compile_keywords(keywords: Iterable[str]) -> re.Pattern:
    """Build one case-insensitive, whole-word pattern. Multi-word keywords match any whitespace between words."""
    parts = [r"\s+".join(re.escape(word) for word in kw.split()) for kw in keywords if kw.strip()]
    if not parts:
        raise ValueError("Keyword list is empty")
    return re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(parts) + r")(?![A-Za-z0-9])", re.IGNORECASE)


def matches_keywords(job: dict, pattern: re.Pattern, fields: Iterable[str] = ("title", "description")) -> bool:
    """True when the pattern matches any of the given job fields. "description" searches the full text."""
    for field in fields:
        if field == "description":
            text = job.get("description_full") or job.get("description") or ""
        else:
            text = job.get(field) or ""
        if pattern.search(text):
            return True
    return False


def filter_jobs(jobs: Iterable[dict], keywords: Iterable[str], fields: Iterable[str] = ("title", "description")) -> list[dict]:
    """The original flat keyword filter, kept for configs that have a plain `keywords:` list."""
    pattern = compile_keywords(keywords)
    fields = tuple(fields)
    return [job for job in jobs if matches_keywords(job, pattern, fields)]


# ---------------------------------------------------------------------------
# Fit scoring for an entry-level candidate based in Kenya.
# Every classifier returns a value plus short, human-readable reasons.
# ---------------------------------------------------------------------------

KEYWORDS_FILE = Path(__file__).resolve().parent.parent / "config" / "keywords.yaml"
# The only fields enrich_job() writes, and the only ones --rescore may change.
FIT_FIELDS = ("entry_level", "kenya_eligible", "kenya_based", "fit_score", "fit_reasons")
MAX_REASONS = 4  # keep the reasons short enough to show on one line of a card

# Himalayas' own seniority labels, compared lower-case.
_ENTRY_SENIORITY = {"entry-level", "entry level", "junior", "intern", "internship"}
_SENIOR_SENIORITY = {"senior", "manager", "director", "executive", "lead", "principal"}
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_NUM = r"(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)"
# "3+ years", "2-4 years", "at least 2 years", "minimum of three years", "5 yrs". The lookbehind stops
# it matching inside a longer number or a version like "1.5 years of age".
_YEARS = re.compile(
    rf"(?:(?P<prefix>at\s+least|a\s+minimum\s+of|minimum\s+of|minimum|min\.?|over|more\s+than)\s+)?"
    rf"(?<![\w.])(?P<lo>{_NUM})\s*(?:(?P<plus>\+)|\s*(?:-|–|—|to)\s*(?P<hi>{_NUM}))?\s*\+?\s*(?:years?|yrs?)(?![A-Za-z])",
    re.IGNORECASE,
)
# ", CO" or ", TX" at the end of a location: a US state code, so the job is US-based.
_US_STATE = re.compile(
    r",\s*(?:A[KLRZ]|C[AOT]|D[CE]|FL|GA|HI|I[ADLN]|K[SY]|LA|M[ADEINOST]|N[CDEHJMVY]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[AT]|W[AIVY])(?![A-Za-z])"
)
_AFRICA_OR_EMEA = re.compile(r"africa|emea", re.IGNORECASE)
# Country names that contain "Africa" must not count as the region-wide "Africa" signal.
_AFRICA_IN_COUNTRY_NAME = re.compile(r"\b(?:south\s+africa|central\s+african\s+republic)\b", re.IGNORECASE)
# Words that say how or when someone works, not where. What is left after removing them names a place.
_GENERIC_LOCATION = re.compile(
    r"\b(?:remote|fully|work\s+from\s+home|wfh|home|based|unspecified|hybrid|on-?site|in-?office|office|flexible|"
    r"contract|full[\s-]?time|part[\s-]?time|freelance|temporary|distributed|multiple|various|locations?|"
    r"time\s*zones?|tz|utc|gmt|cet|cest|est|edt|pst|pdt|hours|overlap|only|first|preferred|and|or|the|of|in|"
    r"restricted)\b|[\d+±()\[\],;/|\-–—:.&%]",
    re.IGNORECASE,
)
# A location listing this many places without Kenya is an explicit allow-list that leaves Kenya out.
COUNTRY_LIST_MIN = 5


@dataclass(frozen=True)
class FitProfile:
    """The compiled word lists of config/keywords.yaml, built once by build_profile().

    Each field is a whole-word, case-insensitive regex (or None when its list is empty), except
    `senior_exact`, which is case-sensitive so the roman numerals "II" and "III" do not match "ii".
    """

    title_strong: re.Pattern | None
    title_broad: re.Pattern | None
    title_junior_only: re.Pattern | None
    junior_title: re.Pattern | None
    junior_description: re.Pattern | None
    senior: re.Pattern | None
    senior_exact: re.Pattern | None
    kenya_places: re.Pattern | None
    ok_location: re.Pattern | None
    ok_description: re.Pattern | None
    blocked: re.Pattern | None
    african: re.Pattern | None
    non_african: re.Pattern | None
    fintech: re.Pattern | None
    min_years_not_entry: int = 2
    ignore_years_above: int = 15


def _pattern(keywords, case_sensitive: bool = False) -> re.Pattern | None:
    """Compile a keyword list into one regex, or None for an empty list."""
    words = [str(k) for k in keywords or [] if str(k).strip()]
    if not words:
        return None
    pattern = compile_keywords(words)
    return re.compile(pattern.pattern) if case_sensitive else pattern


def _search(pattern: re.Pattern | None, text: str | None) -> str | None:
    """The first match of `pattern` in `text` as a string, or None (also None if either is missing)."""
    if pattern is None or not text:
        return None
    match = pattern.search(text)
    return collapse_whitespace(match.group(0)) if match else None


def has_fit_config(keywords_cfg: dict | None) -> bool:
    """True for the grouped keywords.yaml format (it has `title_keywords`); False for the old flat list."""
    return bool((keywords_cfg or {}).get("title_keywords"))


def build_profile(keywords_cfg: dict | None) -> FitProfile:
    """Compile the grouped lists from config/keywords.yaml once."""
    cfg = keywords_cfg or {}
    titles = cfg.get("title_keywords") or {}
    junior = cfg.get("junior_signals") or {}
    senior = cfg.get("senior_exclusions") or {}
    ok = cfg.get("kenya_ok_signals") or {}
    experience = cfg.get("experience") or {}
    return FitProfile(
        title_strong=_pattern(titles.get("strong")),
        title_broad=_pattern(titles.get("broad")),
        title_junior_only=_pattern(cfg.get("junior_only_titles")),
        junior_title=_pattern(junior.get("title")),
        junior_description=_pattern(junior.get("description")),
        senior=_pattern(senior.get("words")),
        senior_exact=_pattern(senior.get("case_sensitive"), case_sensitive=True),
        kenya_places=_pattern(cfg.get("kenya_places")),
        ok_location=_pattern(ok.get("location")),
        ok_description=_pattern(ok.get("description")),
        blocked=_pattern(cfg.get("kenya_blocked_signals")),
        african=_pattern(cfg.get("african_locations")),
        non_african=_pattern(cfg.get("non_african_locations")),
        fintech=_pattern(cfg.get("fintech_terms")),
        min_years_not_entry=int(experience.get("min_years_not_entry", 2)),
        ignore_years_above=int(experience.get("ignore_above", 15)),
    )


@lru_cache(maxsize=1)
def default_profile() -> FitProfile:
    """The profile built from config/keywords.yaml, cached so the regexes compile only once."""
    with KEYWORDS_FILE.open(encoding="utf-8") as fh:
        return build_profile(yaml.safe_load(fh) or {})


def _description(job: dict) -> str:
    """The longest description a job has; jobs stored early only have the short one."""
    return job.get("description_full") or job.get("description") or ""


def _years(value: str | None) -> int | None:
    """"3" or "three" as an int; None for None."""
    if value is None:
        return None
    value = value.lower()
    return _NUMBER_WORDS[value] if value in _NUMBER_WORDS else int(value)


def min_years_required(text: str, profile: FitProfile | None = None) -> tuple[int, str] | None:
    """Smallest minimum of years of experience the text asks for, with the phrase that said so.

    "3+ years" and "2-4 years" both give a minimum (3 and 2). We take the smallest across the whole
    text because a posting that says "2 years of QA or 5 years of support" is open to someone with 2.
    Numbers above `ignore_years_above` ("15 years of history") are not requirements and are skipped.
    A bare "3 years" only counts when the word "experience" is nearby, so "a 3 year contract" does not.

    Returns (minimum years, label such as "2-4 years"), or None when no requirement is found.
    """
    profile = profile or default_profile()
    best: tuple[int, str] | None = None
    for match in _YEARS.finditer(text or ""):
        lo, hi = _years(match.group("lo")), _years(match.group("hi"))
        if lo > profile.ignore_years_above or (hi is not None and hi < lo):
            continue
        window = text[max(0, match.start() - 50): match.end() + 60].lower()
        explicit = match.group("plus") or match.group("prefix") or "+" in match.group(0)
        if not explicit and "experien" not in window:
            continue
        if hi is not None:
            label = f"{lo}-{hi} years"
        elif explicit:
            label = f"{lo}+ years"
        else:
            label = "1 year" if lo == 1 else f"{lo} years"
        if best is None or lo < best[0]:
            best = (lo, label)
    return best


def match_title(job: dict, profile: FitProfile | None = None) -> tuple[str, str] | None:
    """Return (tier, matched phrase) where tier is strong, junior_only or broad; None when the title is off-target.

    Only the title is checked, never the description: company boards list every role, and nearly
    every engineering description mentions "testing". Tiers are tried in order: `strong` (the target
    titles), `junior_only` (SDET or QA Engineer, which score well only with a junior signal), `broad`.
    """
    profile = profile or default_profile()
    title = job.get("title") or ""
    for tier, pattern in (("strong", profile.title_strong), ("junior_only", profile.title_junior_only), ("broad", profile.title_broad)):
        found = _search(pattern, title)
        if found:
            return tier, found
    return None


def classify_entry_level(job: dict, profile: FitProfile | None = None) -> tuple[str, list[str]]:
    """'yes' | 'likely' | 'unknown' | 'no' for a candidate with less than a year of experience.

    The rules run in this order and the first one that fires decides, with a short reason:
      1. A senior word in the title (senior, lead, manager, ...)               -> no
      2. The description asks for at least `min_years_not_entry` years           -> no
      3. A junior word in the title, or Himalayas lists the job as entry-level  -> yes
      4. Himalayas lists only senior-type seniority                             -> no
      5. A junior phrase in the description, or a requirement of under 2 years  -> likely
      6. Nothing found                                                          -> unknown

    "unknown" is deliberately not "no": a missing signal must not hide a job that might fit.
    """
    profile = profile or default_profile()
    title = job.get("title") or ""
    description = _description(job)
    seniority = {str(s).strip().lower() for s in job.get("seniority") or []}

    senior_word = _search(profile.senior, title) or _search(profile.senior_exact, title)
    if senior_word:
        return "no", [f"senior title: {senior_word}"]
    years = min_years_required(description, profile)
    if years and years[0] >= profile.min_years_not_entry:
        return "no", [f"asks for {years[1]}"]
    junior_word = _search(profile.junior_title, title)
    if junior_word:
        return "yes", [f"title says {junior_word}"]
    if seniority & _ENTRY_SENIORITY:
        return "yes", ["listed as entry-level"]
    if seniority and seniority <= _SENIOR_SENIORITY:
        return "no", [f"listed as {', '.join(sorted(seniority))}"]
    junior_phrase = _search(profile.junior_description, description)
    if junior_phrase:
        return "likely", [f"mentions {junior_phrase.lower()}"]
    if years:
        return "likely", [years[1]]
    return "unknown", []


def _place_text(location: str) -> str:
    """The part of a location string that names a place, e.g. "Taiwan" from "Taiwan (restricted)"."""
    return collapse_whitespace(_GENERIC_LOCATION.sub(" ", location or ""))


def _is_generic_location(location: str) -> bool:
    """True when the location says only how people work ("Remote", "Hybrid") and names no place."""
    return not _place_text(location)


def _without_country_names(text: str) -> str:
    """Blank out "South Africa" and "Central African Republic" so they are not read as the region "Africa"."""
    return _AFRICA_IN_COUNTRY_NAME.sub(" ", text or "")


def _place_count(location: str) -> int:
    """How many separate places a location string names (split on , ; / |)."""
    return sum(1 for part in re.split(r"[,;/|]", location or "") if _place_text(part))


def is_kenya_based(job: dict, profile: FitProfile | None = None) -> bool:
    """The job is located in Kenya, not merely open to it as one country of a long allow-list.

    A Himalayas job open to 150 countries "mentions Kenya" too, so a location naming five or more
    places (COUNTRY_LIST_MIN) is treated as an allow-list rather than a Kenyan job.
    """
    profile = profile or default_profile()
    location = job.get("location") or ""
    return bool(_search(profile.kenya_places, location)) and _place_count(location) < COUNTRY_LIST_MIN


def classify_kenya_eligibility(job: dict, profile: FitProfile | None = None) -> tuple[str, list[str]]:
    """'yes' | 'likely' | 'unknown' | 'no': can someone living in Kenya apply? A best-effort guess from the posting text.

    The rules, in the order they are checked:
      1. The location names Kenya or a Kenyan city                              -> yes
      2. Himalayas country restrictions decide: an open signal (Africa, ...) -> yes, else no
      3. A blocking phrase ("US only", "must reside in") and no mention of
         Kenya, Africa or EMEA to rescue it                                     -> no
      4. On-site or hybrid outside Kenya                                        -> no
      5. A remote job limited to non-African places, or to a long list of
         places that leaves Kenya out                                           -> no
      6. Africa, EMEA, worldwide or "work from anywhere" language              -> yes
      7. Remote with no limits stated                                          -> likely
      8. Anything else                                                          -> unknown

    The "rescue" idea matters: "US only" is blocking, but "US, Canada or anywhere in Africa" is not.
    """
    profile = profile or default_profile()
    location = job.get("location") or ""
    description = _description(job)
    remote = bool(job.get("remote"))

    place = _search(profile.kenya_places, location)
    if place:
        count = _place_count(location)
        return "yes", [f"location: {place}" if count < COUNTRY_LIST_MIN else f"Kenya among {count} allowed countries"]

    restrictions = list(job.get("location_restrictions") or [])
    if not restrictions and "location_restrictions" not in job and job.get("source") == "himalayas" and location.lower() != "worldwide":
        restrictions = [location]  # rows stored before the field existed kept the joined list in `location`
    if restrictions:
        joined = ", ".join(restrictions)
        ok = _search(profile.ok_location, _without_country_names(joined))
        if ok:
            return "yes", [f"open to {ok}"]
        return "no", [f"restricted to {truncate(joined, 60)}"]

    described_place = _search(profile.kenya_places, description)
    ok_location = _search(profile.ok_location, _without_country_names(location))
    ok_description = _search(profile.ok_description, _without_country_names(description))
    rescue = described_place or (ok_location if ok_location and _AFRICA_OR_EMEA.search(ok_location) else None) or (
        ok_description if ok_description and _AFRICA_OR_EMEA.search(ok_description) else None
    )

    blocked = _search(profile.blocked, location) or _search(profile.blocked, description)
    if blocked and not rescue:
        return "no", [f"says \"{blocked}\""]

    if not remote and not ok_location:
        if _is_generic_location(location):
            return "unknown", ["on-site, location not stated"]
        return "no", [f"on-site in {truncate(location, 60)}"]

    if not ok_location and not rescue:
        count = _place_count(location)
        if count >= COUNTRY_LIST_MIN:
            return "no", [f"lists {count} places, not Kenya"]
        elsewhere = _search(profile.non_african, location) or (_US_STATE.search(location) and "a US state")
        if elsewhere:
            return "no", [f"location limited to {elsewhere}"]
        place_text = _place_text(location)
        if place_text and not _search(profile.african, location):
            return "no", [f"location limited to {truncate(place_text, 40)}"]

    if rescue:
        return "yes", [f"mentions {rescue}"]
    if ok_location:
        return "yes", [f"location: {ok_location}"]
    if ok_description:
        return "yes", [f"says \"{ok_description}\""]
    if remote and _is_generic_location(location):
        return "likely", ["remote, no location limits stated"]
    return "unknown", [f"location: {truncate(location, 60)}"] if location else []


def _title_points(tier: str | None, entry_level: str) -> int:
    """Points for the title: strong 40, broad 25, junior-only (SDET, QA Engineer) 40 / 25 / 10 by junior signal."""
    if tier == "strong":
        return 40
    if tier == "junior_only":
        return {"yes": 40, "likely": 25}.get(entry_level, 10)
    if tier == "broad":
        return 25
    return 0


def score_job(
    job: dict,
    profile: FitProfile | None = None,
    entry: tuple[str, list[str]] | None = None,
    kenya: tuple[str, list[str]] | None = None,
) -> tuple[int, list[str]]:
    """0-100 fit score and the reasons behind it. 0 when the title is off-target, or the job is not
    entry-level or not open to Kenya.

    Points add up and are capped at 100: title up to 40, entry level (30 / 20 / 5), Kenya (25 if the
    job is based in Kenya, else 20 / 15 / 5), plus a fintech bonus (10 for the title, 5 for the
    description). A score of 60 or more is a "strong match" in the viewer. A score of 0 means
    "never show": a `no` from either classifier is a hard stop, whatever the other points would be.

    The classifier results can be passed in, so enrich_job() does not run them twice.
    """
    profile = profile or default_profile()
    entry = entry or classify_entry_level(job, profile)
    kenya = kenya or classify_kenya_eligibility(job, profile)
    title = match_title(job, profile)
    reasons = ([f"title: {title[1]}"] if title else ["title is not a target role"]) + entry[1] + kenya[1]

    if not title or entry[0] == "no" or kenya[0] == "no":
        return 0, reasons[:MAX_REASONS]

    kenya_based = is_kenya_based(job, profile)
    score = _title_points(title[0] if title else None, entry[0])
    score += {"yes": 30, "likely": 20, "unknown": 5}[entry[0]]
    score += 25 if kenya_based else {"yes": 20, "likely": 15, "unknown": 5}[kenya[0]]

    fintech_title = _search(profile.fintech, job.get("title"))
    fintech_text = fintech_title or _search(profile.fintech, _description(job))
    if fintech_text:
        score += 10 if fintech_title else 5
        reasons.append(f"fintech: {fintech_text.lower()}")
    return min(score, 100), reasons[:MAX_REASONS]


def enrich_job(job: dict, profile: FitProfile | None = None) -> dict:
    """Return a copy of `job` with the fit fields (FIT_FIELDS) filled in. Never touches id, status or first_seen_at.

    This is the only function that writes the fit fields, which is why --rescore can safely re-run
    it over stored jobs after the keyword lists change.
    """
    profile = profile or default_profile()
    entry = classify_entry_level(job, profile)
    kenya = classify_kenya_eligibility(job, profile)
    score, reasons = score_job(job, profile, entry, kenya)
    return {
        **job,
        "entry_level": entry[0],
        "kenya_eligible": kenya[0],
        "kenya_based": is_kenya_based(job, profile),
        "fit_score": score,
        "fit_reasons": reasons,
    }
