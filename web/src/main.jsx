// Entry point: loads the fonts and styles, mounts <App />, and (production only) registers the
// service worker that lets the app and the last jobs.json work offline.
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource/caveat/500.css';
import '@fontsource/caveat/700.css';
import './styles/notebook.css';
import './styles/app.css';
import App from './App.jsx';

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register(`${import.meta.env.BASE_URL}sw.js`).catch(() => {});
  });
}
