/**
 * Display helpers: how a job's fields are turned into the short texts on a card.
 * No React in here, so it stays easy to reason about.
 */

// Who gets credited on each card. Himalayas and RemoteJobs.org require a visible link back
// (see "Sources and terms" in the README); Greenhouse and Lever are named without a link.
export const SOURCE_CREDITS = {
  himalayas: { label: 'Himalayas', url: 'https://himalayas.app' },
  remotejobs: { label: 'RemoteJobs.org', url: 'https://remotejobs.org' },
  greenhouse: { label: 'Greenhouse', url: null },
  lever: { label: 'Lever', url: null },
};

/** "Dec 24, 2026" in the visitor's locale, or null for a missing or invalid date. */
export function formatDate(iso) {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

const DAY_MS = 24 * 60 * 60 * 1000;
const CLOSES_SOON_DAYS = 7;

function startOfDay(time) {
  const date = new Date(time);
  date.setHours(0, 0, 0, 0);
  return date.getTime();
}

/** "posted today", "posted yesterday", "posted 3 days ago", counted in calendar days. */
export function relativeAge(iso, now = Date.now()) {
  if (!iso) return null;
  const time = new Date(iso).getTime();
  if (Number.isNaN(time)) return null;
  const days = Math.max(0, Math.round((startOfDay(now) - startOfDay(time)) / DAY_MS));
  if (days === 0) return 'posted today';
  if (days === 1) return 'posted yesterday';
  return `posted ${days} days ago`;
}

/** "closes in 5 days" when the job expires within a week, otherwise null. */
export function closesIn(job, now = Date.now()) {
  if (!job.expires_at) return null;
  const time = new Date(job.expires_at).getTime();
  if (Number.isNaN(time) || time <= now) return null;
  const days = Math.ceil((time - now) / DAY_MS);
  if (days > CLOSES_SOON_DAYS) return null;
  return days === 1 ? 'closes within a day' : `closes in ${days} days`;
}

/** Full posted date for a tooltip, e.g. "Posted Dec 22, 2026". */
export function postedTitle(job) {
  const posted = formatDate(job.posted_at);
  if (posted) return `Posted ${posted}`;
  const seen = formatDate(job.first_seen_at);
  return seen ? `First seen ${seen}` : undefined;
}

/** Dates come before the location: long country lists are cut off with an ellipsis. */
export function jobMeta(job, now = Date.now()) {
  const parts = [];
  if (job.remote) parts.push('Remote');
  const posted = relativeAge(job.posted_at, now);
  if (posted) parts.push(posted);
  const closing = closesIn(job, now);
  if (closing) parts.push(closing);
  if (job.location && job.location !== 'Remote') parts.push(job.location);
  return parts.join(' · ');
}

/** Array.sort comparator: newest first, by posted date, falling back to when the scraper first saw the job. */
export function byNewest(a, b) {
  return (b.posted_at || b.first_seen_at || '').localeCompare(a.posted_at || a.first_seen_at || '');
}

/** Best fit first, then newest. Jobs scraped before fit scoring existed sort last. */
export function byFit(a, b) {
  const score = (job) => (typeof job.fit_score === 'number' ? job.fit_score : -1);
  return score(b) - score(a) || byNewest(a, b);
}

const ENTRY_LABELS = { yes: 'Entry level', likely: 'Likely entry level', unknown: 'Level unclear' };
const KENYA_LABELS = { yes: 'Kenya OK', likely: 'Likely open to Kenya', unknown: 'Location unclear' };

/** Short badges for the card: level, Kenya eligibility, Kenya-based. Empty for unscored jobs. */
export function fitBadges(job) {
  if (typeof job.fit_score !== 'number') return [];
  const badges = [];
  if (ENTRY_LABELS[job.entry_level]) badges.push({ key: 'entry', label: ENTRY_LABELS[job.entry_level], tone: job.entry_level });
  if (job.kenya_based) badges.push({ key: 'kenya', label: 'Based in Kenya', tone: 'yes' });
  else if (KENYA_LABELS[job.kenya_eligible]) badges.push({ key: 'kenya', label: KENYA_LABELS[job.kenya_eligible], tone: job.kenya_eligible });
  return badges;
}
