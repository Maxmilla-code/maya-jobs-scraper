// The "Saved" view: every job you saved or marked applied, newest first, with a note when the
// posting is probably gone. Closed jobs are never deleted, so you can still see what you saved.
import { statusOf } from '../lib/storage.js';
import { byNewest, jobMeta, postedTitle } from '../lib/format.js';
import { isClosed, isRecent } from '../lib/filters.js';

/** A warning for a saved job that may no longer take applications, or null. "Closed" is known; "May be closed" is a guess from its age. */
function closedNote(job, now, maxAgeDays) {
  if (isClosed(job, now)) return { text: 'Closed: this job is no longer taking applications.', tone: 'closed' };
  if (!isRecent(job, now, maxAgeDays)) return { text: `May be closed: posted more than ${maxAgeDays} days ago.`, tone: 'stale' };
  return null;
}

export default function SavedList({ jobs, statuses, maxAgeDays, onSetStatus, onExport }) {
  const saved = jobs.filter((job) => ['saved', 'applied'].includes(statusOf(job, statuses))).sort(byNewest);
  const now = Date.now();

  return (
    <main className="paper saved-sheet">
      <div className="saved-header">
        <h2 className="company">Saved jobs</h2>
        {Object.keys(statuses).length > 0 && (
          <button type="button" className="ink-button" onClick={onExport}>
            Export statuses
          </button>
        )}
      </div>

      {saved.length === 0 ? (
        <p>Nothing saved yet. Swipe right on a job to keep it here.</p>
      ) : (
        <ol className="saved-list">
          {saved.map((job) => {
            const applied = statusOf(job, statuses) === 'applied';
            const note = closedNote(job, now, maxAgeDays);
            return (
              <li key={job.id} className={applied ? 'saved-item applied' : 'saved-item'}>
                <p className="saved-company">{job.company}</p>
                <p className="saved-title">{job.title}</p>
                <p className="meta" title={postedTitle(job)}>{jobMeta(job, now)}</p>
                {note && <p className={`closed-note closed-note-${note.tone}`}>{note.text}</p>}
                <p className="saved-actions">
                  <a className="apply" href={job.apply_url} target="_blank" rel="noopener noreferrer">
                    Apply here
                  </a>
                  <button
                    type="button"
                    className="text-button"
                    onClick={() => onSetStatus(job.id, applied ? 'saved' : 'applied')}
                    aria-pressed={applied}
                  >
                    {applied ? 'Applied ✓' : 'Mark applied'}
                  </button>
                  <button type="button" className="text-button muted" onClick={() => onSetStatus(job.id, 'skipped')}>
                    Remove
                  </button>
                </p>
              </li>
            );
          })}
        </ol>
      )}
    </main>
  );
}
