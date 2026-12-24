// Copies the scraper output (../data/*.json) into public/ so Vite serves and bundles it.
import { copyFileSync, existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));

const files = [
  { name: 'jobs.json', empty: { updated_at: null, count: 0, jobs: [] }, hint: 'Run the scraper first' },
  { name: 'kenya_careers.json', empty: { checked_at: null, employers: [] }, hint: 'Run the scraper with --check-careers' },
];

for (const { name, empty, hint } of files) {
  const src = resolve(here, '../../data', name);
  const dest = resolve(here, '../public', name);
  mkdirSync(dirname(dest), { recursive: true });
  if (existsSync(src)) {
    copyFileSync(src, dest);
    console.log(`Copied ${src} -> ${dest}`);
  } else {
    writeFileSync(dest, JSON.stringify(empty));
    console.warn(`No ${src} yet. ${hint}; wrote an empty file.`);
  }
}
