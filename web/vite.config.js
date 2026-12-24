import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Build configuration for the viewer.
// A relative base lets the same build work at a GitHub Pages sub-path
// (https://<user>.github.io/<repo>/) and from `vite preview`.
export default defineConfig({
  base: './',
  plugins: [react()],
});
