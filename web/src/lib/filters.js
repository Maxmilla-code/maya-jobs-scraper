/**
 * Which jobs reach the swipe deck.
 *
 * The scraper decides what is stored; this file decides what is shown. The two filter layers are:
 *   - always on: closed jobs (closed_at set, or past expires_at) and jobs the scraper scored 0
 *     (senior, or closed to Kenya) are never shown;
 *   - the four chips (Last N days, Strong matches only, Include unclear, Kenya-based only), whose
 *     state is kept in localStorage so it survives reloads.
 *
 * The age and expiry rules mirror scraper/normalize.py (is_recent, is_expired, is_active), so the
 * viewer and the scraper agree on what "active" means.
 */
const FILTERS_KEY = 'qa-job-filters';
const DAY_MS = 24 * 60 * 60 * 1000;

export const STRONG_SCORE = 60; // same threshold as STRONG_SCORE in scraper/scraper.py
export const DEFAULT_MAX_AGE_DAYS = 7; // used when jobs.json has no max_age_days

export const DEFAULT_FILTERS = { recentOnly: true, strongOnly: true, includeUnclear: false, kenyaOnly: false };

/** The chips to render, in order. The first label follows the window the scraper used ("Last 7 days"). */
export function filterChips(maxAgeDays = DEFAULT_MAX_AGE_DAYS) {
  return [
    { key: 'recentOnly', label: `Last ${maxAgeDays} days` },
    { key: 'strongOnly', label: 'Strong matches only' },
    { key: 'includeUnclear', label: 'Include unclear' },
    { key: 'kenyaOnly', label: 'Kenya-based only' },
  ];
}

/** The saved chip state merged over the defaults, so a chip added later gets its default value. */
export function loadFilters() {
  try {
    const raw = localStorage.getItem(FILTERS_KEY);
    return raw ? { ...DEFAULT_FILTERS, ...JSON.parse(raw) } : { ...DEFAULT_FILTERS };
  } catch {
    return { ...DEFAULT_FILTERS };
  }
}

/** Persist the chip state; a storage failure is logged and ignored. */
export function saveFilters(filters) {
  try {
    localStorage.setItem(FILTERS_KEY, JSON.stringify(filters));
  } catch (err) {
    console.warn('Could not save filters', err);
  }
}

/** An ISO string as milliseconds, or null if it is missing or invalid. */
function toTime(iso) {
  if (!iso) return null;
  const time = new Date(iso).getTime();
  return Number.isNaN(time) ? null : time;
}

/** Days since the job was posted, or first seen when the source gave no date. Null when neither is known. */
export function ageDays(job, now = Date.now()) {
  const time = toTime(job.posted_at) ?? toTime(job.first_seen_at);
  return time === null ? null : (now - time) / DAY_MS;
}

/** True when the source gave an expiry date and it has passed. */
export function isExpired(job, now = Date.now()) {
  const expires = toTime(job.expires_at);
  return expires !== null && expires <= now;
}

/** True when the scraper marked the job closed (a board dropped it, or a link check got 404/410) or it expired. */
export function isClosed(job, now = Date.now()) {
  return Boolean(job.closed_at) || isExpired(job, now);
}

/** True when the job is at most `maxAgeDays` old. A job with no usable date is not recent. */
export function isRecent(job, now = Date.now(), maxAgeDays = DEFAULT_MAX_AGE_DAYS) {
  const age = ageDays(job, now);
  return age !== null && age <= maxAgeDays;
}

/**
 * Whether a job may appear in the deck.
 *
 * Closed and expired jobs are always hidden; "Last N days" hides older ones.
 * Score 0 means the scraper found the job senior or closed to Kenya, so it is always hidden.
 * Unscored jobs (scraped before fit scoring) count as unclear: shown only with "Include unclear".
 * "Unclear" means the entry level or Kenya eligibility could not be determined, which is not the
 * same as "no", so those jobs are hidden by default but never discarded.
 *
 * @param {object} job one entry of jobs.json
 * @param {{recentOnly: boolean, strongOnly: boolean, includeUnclear: boolean, kenyaOnly: boolean}} filters chip state
 * @param {{now?: number, maxAgeDays?: number}} [options] the clock and window, injectable for tests
 */
export function passesFilters(job, filters, { now = Date.now(), maxAgeDays = DEFAULT_MAX_AGE_DAYS } = {}) {
  if (isClosed(job, now)) return false;
  if (filters.recentOnly && !isRecent(job, now, maxAgeDays)) return false;
  const scored = typeof job.fit_score === 'number';
  if (scored && job.fit_score === 0) return false;
  const unclear = !scored || job.entry_level === 'unknown' || job.kenya_eligible === 'unknown';
  if (unclear && !filters.includeUnclear) return false;
  if (filters.strongOnly && (!scored || job.fit_score < STRONG_SCORE)) return false;
  if (filters.kenyaOnly && !job.kenya_based) return false;
  return true;
}
