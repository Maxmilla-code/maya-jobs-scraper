// Top-level component: loads jobs.json, deals the swipe deck, and switches between the three views
// (Jobs, Saved, Kenyan employers). The per-card animation is in components/JobCard.jsx, the filter
// rules in lib/filters.js and persistence in lib/storage.js.
import { useCallback, useEffect, useMemo, useState } from 'react';
import { AnimatePresence } from 'framer-motion';
import JobCard from './components/JobCard.jsx';
import KenyaEmployers from './components/KenyaEmployers.jsx';
import SavedList from './components/SavedList.jsx';
import { exportStatuses, loadJobs, loadStatuses, saveStatuses, statusOf } from './lib/storage.js';
import { byFit, formatDate } from './lib/format.js';
import { DEFAULT_MAX_AGE_DAYS, filterChips, loadFilters, passesFilters, saveFilters } from './lib/filters.js';

/** The freshness window the scraper used, so the chip label and the filter match it. */
function maxAgeOf(data) {
  return data?.max_age_days ?? DEFAULT_MAX_AGE_DAYS;
}

/** The cards to deal: jobs still "new" that pass the filters, best fit first (ties: newest first). */
function buildDeck(jobs, statuses, filters, maxAgeDays) {
  const options = { now: Date.now(), maxAgeDays };
  return jobs.filter((job) => statusOf(job, statuses) === 'new' && passesFilters(job, filters, options)).sort(byFit);
}

/** Tell the user why the deck is empty and which chip to loosen, based on which chips are active. */
function emptyDeckMessage(filters, maxAgeDays) {
  const narrowed = filters.strongOnly || !filters.includeUnclear || filters.kenyaOnly;
  if (filters.recentOnly && narrowed) {
    return `No new jobs from the last ${maxAgeDays} days match these filters. Try "Include unclear", turn off "Strong matches only", or turn off "Last ${maxAgeDays} days".`;
  }
  if (filters.recentOnly) {
    return `No new jobs were posted in the last ${maxAgeDays} days. Check back after the next scrape, or turn off "Last ${maxAgeDays} days".`;
  }
  if (narrowed) return 'No new jobs match these filters. Try "Include unclear", or turn off "Strong matches only".';
  return 'There are no new jobs right now. Check back after the next scrape.';
}

export default function App() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [offline, setOffline] = useState(false);
  const [statuses, setStatuses] = useState(loadStatuses);
  const [filters, setFilters] = useState(loadFilters);
  // The deck is a snapshot of the jobs that were new when it was dealt, so "Job N of M" stays stable.
  const [deck, setDeck] = useState([]);
  const [index, setIndex] = useState(0);
  const [turn, setTurn] = useState('next');
  const [view, setView] = useState('deck');

  useEffect(() => {
    loadJobs()
      .then(({ data, offline }) => {
        setData(data);
        setOffline(offline);
        setDeck(buildDeck(data.jobs || [], loadStatuses(), loadFilters(), maxAgeOf(data)));
      })
      .catch((err) => setError(err.message));
  }, []);

  useEffect(() => saveStatuses(statuses), [statuses]);
  useEffect(() => saveFilters(filters), [filters]);

  const jobs = useMemo(() => data?.jobs ?? [], [data]);
  const maxAgeDays = maxAgeOf(data);
  const current = deck[index];
  const savedCount = jobs.filter((job) => ['saved', 'applied'].includes(statusOf(job, statuses))).length;

  const setStatus = useCallback((id, status) => {
    setStatuses((prev) => ({ ...prev, [id]: status }));
  }, []);

  // Move to the next card. `kind` is 'skip' or 'save' (which also record a status) or 'next' (just
  // turn the page, status stays "new"). It is stored as `turn` so JobCard picks the matching exit animation.
  const advance = useCallback(
    (kind) => {
      if (!current) return;
      if (kind === 'skip') setStatus(current.id, 'skipped');
      if (kind === 'save') setStatus(current.id, 'saved');
      setTurn(kind);
      setIndex((i) => Math.min(i + 1, deck.length));
    },
    [current, deck.length, setStatus],
  );

  const goBack = useCallback(() => {
    if (index === 0) return;
    setTurn('back');
    setIndex((i) => Math.max(i - 1, 0));
  }, [index]);

  // Rebuild the deck from the first page. Done when a chip changes or "Start again" is clicked, never
  // on every status change, so "Job N of M" stays stable while you work through the deck.
  const redeal = (nextFilters = filters) => {
    setDeck(buildDeck(jobs, statuses, nextFilters, maxAgeDays));
    setTurn('next');
    setIndex(0);
  };

  const toggleFilter = (key) => {
    const next = { ...filters, [key]: !filters[key] };
    setFilters(next);
    redeal(next);
  };

  // How many new jobs would be dealt if the deck were rebuilt now; drives "Start again".
  const remaining = buildDeck(jobs, statuses, filters, maxAgeDays).length;

  // Keyboard shortcuts for the deck. Ignored while typing in a field, with a modifier held, or on
  // other tabs. Space is left to a focused link or button so it does not turn the page by accident.
  useEffect(() => {
    if (view !== 'deck') return undefined;
    const onKey = (event) => {
      if (event.target.closest?.('input, textarea, select, [contenteditable]')) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const actions = {
        ArrowLeft: () => advance('skip'),
        ArrowRight: () => advance('save'),
        ArrowUp: goBack,
        Backspace: goBack,
        ArrowDown: () => advance('next'),
        ' ': () => advance('next'),
      };
      const action = actions[event.key];
      if (!action) return;
      if (event.key === ' ' && event.target.closest?.('a, button')) return;
      event.preventDefault();
      action();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [view, advance, goBack]);

  return (
    <div className="app">
      <header className="app-header">
        <h1 className="brand">QA Job Notebook</h1>
        <nav className="tabs" aria-label="Views">
          <button type="button" className={view === 'deck' ? 'tab active' : 'tab'} aria-pressed={view === 'deck'} onClick={() => setView('deck')}>
            Jobs
          </button>
          <button type="button" className={view === 'saved' ? 'tab active' : 'tab'} aria-pressed={view === 'saved'} onClick={() => setView('saved')}>
            Saved <span className="count">{savedCount}</span>
          </button>
          <button type="button" className={view === 'employers' ? 'tab active' : 'tab'} aria-pressed={view === 'employers'} onClick={() => setView('employers')}>
            Kenyan employers
          </button>
        </nav>
      </header>

      {data && (
        <p className="status-line">
          {offline ? 'Offline, showing the last saved list. ' : ''}
          {data.updated_at ? `Updated ${formatDate(data.updated_at)}` : 'No scrape yet'}
        </p>
      )}

      {error && !data && (
        <section className="paper notice">
          <h2 className="company">Could not load jobs</h2>
          <p>{error}. Run the scraper, then reload.</p>
        </section>
      )}

      {!data && !error && <p className="status-line">Loading jobs...</p>}

      {data && view === 'deck' && (
        <main className="deck">
          <div className="chips" role="group" aria-label="Filter jobs">
            {filterChips(maxAgeDays).map((chip) => (
              <button
                key={chip.key}
                type="button"
                className={filters[chip.key] ? 'chip active' : 'chip'}
                aria-pressed={filters[chip.key]}
                onClick={() => toggleFilter(chip.key)}
              >
                {chip.label}
              </button>
            ))}
          </div>
          <div className="deck-toolbar">
            <button type="button" className="back-link" onClick={goBack} disabled={index === 0} aria-label="Previous page">
              &larr; Back
            </button>
            <span className="hint">
              <span className="hint-mouse">Double-click</span>
              <span className="hint-touch">Double-tap</span> the page to turn it
            </span>
          </div>

          <div className="stack">
            <AnimatePresence initial={false} custom={turn}>
              {current ? (
                <JobCard
                  key={current.id}
                  job={current}
                  status={statusOf(current, statuses)}
                  position={index + 1}
                  total={deck.length}
                  turn={turn}
                  onSkip={() => advance('skip')}
                  onSave={() => advance('save')}
                  onNext={() => advance('next')}
                />
              ) : (
                <section key="done" className="paper notice caught-up">
                  <h2 className="company">You're all caught up</h2>
                  <p>
                    {deck.length === 0
                      ? emptyDeckMessage(filters, maxAgeDays)
                      : 'You have turned every page. Jobs you did not swipe stay new and come back next time.'}
                  </p>
                  <p className="notice-actions">
                    {remaining > 0 && (
                      <button type="button" className="ink-button" onClick={() => redeal()}>
                        Start again with the remaining new jobs
                      </button>
                    )}
                    <button type="button" className="ink-button" onClick={() => setView('saved')}>
                      See saved jobs
                    </button>
                  </p>
                </section>
              )}
            </AnimatePresence>
          </div>

          {current && (
            <div className="controls">
              <button type="button" className="round skip" onClick={() => advance('skip')} aria-label="Skip job (left arrow)" title="Skip (left arrow)">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
              </button>
              <button type="button" className="round save" onClick={() => advance('save')} aria-label="Save job (right arrow)" title="Save (right arrow)">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12.5l5 5L20 6.5" /></svg>
              </button>
            </div>
          )}
          <p className="keys">
            <kbd>&larr;</kbd> skip · <kbd>&rarr;</kbd> save · <kbd>&darr;</kbd> or <kbd>Space</kbd> turn page · <kbd>&uarr;</kbd> back
          </p>
        </main>
      )}

      {data && view === 'saved' && (
        <SavedList
          jobs={jobs}
          statuses={statuses}
          maxAgeDays={maxAgeDays}
          onSetStatus={setStatus}
          onExport={() => exportStatuses(statuses, jobs)}
        />
      )}

      {view === 'employers' && <KenyaEmployers />}

      <footer className="app-footer">
        Jobs from{' '}
        <a href="https://himalayas.app" target="_blank" rel="noopener noreferrer">Himalayas</a>,{' '}
        <a href="https://remotejobs.org" target="_blank" rel="noopener noreferrer">RemoteJobs.org</a>, and company boards on Greenhouse and Lever.
      </footer>
    </div>
  );
}
