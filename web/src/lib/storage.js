/**
 * Data access for the viewer: loading the scraper's JSON files and keeping the user's choices.
 *
 * Your choices (new / saved / skipped / applied) are stored in this browser's localStorage, keyed
 * by job id. A static site on GitHub Pages cannot write back to data/jobs.json, and the stable job
 * id is what lets a choice survive every new scrape. The trade-off is that statuses are per
 * browser; the Saved view has an Export button as a backup.
 */
const STATUS_KEY = 'qa-job-statuses';
const JOBS_CACHE_KEY = 'qa-jobs-cache';

export const STATUSES = ['new', 'saved', 'skipped', 'applied'];

/** Read and parse a localStorage entry; return `fallback` if it is missing, corrupt or storage is blocked. */
function readJson(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

/** The saved choices as `{ [jobId]: status }`. Empty on first visit. */
export function loadStatuses() {
  return readJson(STATUS_KEY, {});
}

/** Persist the choices. Failure (private mode, full storage) is logged, not thrown, so swiping keeps working. */
export function saveStatuses(statuses) {
  try {
    localStorage.setItem(STATUS_KEY, JSON.stringify(statuses));
  } catch (err) {
    console.warn('Could not save statuses', err);
  }
}

/** A job's current status: your saved choice wins, then the status in jobs.json, then "new". */
export function statusOf(job, statuses) {
  return statuses[job.id] ?? job.status ?? 'new';
}

/** Fetch jobs.json; keep the last good copy so the app still works offline. */
export async function loadJobs() {
  try {
    const response = await fetch(`${import.meta.env.BASE_URL}jobs.json`, { cache: 'no-cache' });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    try {
      localStorage.setItem(JOBS_CACHE_KEY, JSON.stringify(data));
    } catch {
      // Over quota: the service worker cache still covers offline use.
    }
    return { data, offline: false };
  } catch (err) {
    const cached = readJson(JOBS_CACHE_KEY, null);
    if (cached) return { data: cached, offline: true };
    throw err;
  }
}

/** Career-page links written by `scraper.py --check-careers`. The service worker covers offline use. */
export async function loadEmployers() {
  const response = await fetch(`${import.meta.env.BASE_URL}kenya_careers.json`, { cache: 'no-cache' });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

/**
 * Download a JSON backup of every status, with company, title and apply link so it stays readable
 * even after those jobs have left jobs.json.
 */
export function exportStatuses(statuses, jobs) {
  const byId = Object.fromEntries(jobs.map((job) => [job.id, job]));
  const entries = Object.entries(statuses).map(([id, status]) => ({
    id,
    status,
    company: byId[id]?.company,
    title: byId[id]?.title,
    apply_url: byId[id]?.apply_url,
  }));
  const blob = new Blob([JSON.stringify({ exported_at: new Date().toISOString(), statuses: entries }, null, 2)], {
    type: 'application/json',
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `qa-job-statuses-${new Date().toISOString().slice(0, 10)}.json`;
  link.click();
  URL.revokeObjectURL(url);
}
