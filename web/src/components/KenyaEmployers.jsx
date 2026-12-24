import { useEffect, useState } from 'react';
import { loadEmployers } from '../lib/storage.js';
import { formatDate } from '../lib/format.js';

// "Kenyan employers" page: career-page links for banks, telcos and fintechs, grouped by category.
// These employers have no public jobs API, so the scraper only checks that each link still answers
// (`--check-careers`) and never reads the pages. The list comes from data/kenya_careers.json.
const CATEGORY_LABELS = { bank: 'Banks', telco: 'Telcos', fintech: 'Fintech and payments', tech: 'Tech' };

export default function KenyaEmployers() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    loadEmployers()
      .then(setData)
      .catch((err) => setError(err.message));
  }, []);

  const employers = data?.employers ?? [];
  const groups = Object.entries(
    employers.reduce((acc, employer) => {
      (acc[employer.category] ||= []).push(employer);
      return acc;
    }, {}),
  );

  return (
    <main className="paper employers-sheet">
      <h2 className="company">Kenyan employers</h2>
      <p>
        These companies hire for QA, analyst and support roles in Kenya but do not publish their jobs through an API, so check
        their career pages yourself.
      </p>
      {data?.checked_at && <p className="meta">Links checked {formatDate(data.checked_at)}</p>}
      {!data && !error && <p className="meta">Loading the list...</p>}
      {error && <p>Could not load the list: {error}.</p>}
      {data && employers.length === 0 && <p>No employers yet. Run the scraper with --check-careers, then rebuild.</p>}

      {groups.map(([category, list]) => (
        <section key={category} className="employer-group">
          <h3 className="title">{CATEGORY_LABELS[category] ?? category}</h3>
          <ul className="employer-list">
            {list.map((employer) => (
              <li key={employer.url} className="employer-item">
                <a className="employer-link" href={employer.url} target="_blank" rel="noopener noreferrer">
                  {employer.name}
                </a>
                {!employer.ok && <span className="employer-note">link may be out of date</span>}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </main>
  );
}
