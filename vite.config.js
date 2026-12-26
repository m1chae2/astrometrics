/**
 * @fileoverview Vite configuration for building and serving the React application.
 *
 * The build has one page, the main app (index.html), with a vendor chunk split.
 *
 * CSP injection is handled by the inline `injectCspPlugin`, which replaces the
 * <!-- csp --> placeholder (a plain HTML comment, so the raw files stay valid HTML) in every HTML file during both dev and build. No
 * third-party HTML plugin is needed.
 */

import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from 'path';

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => {
  const isProd = mode === 'production';
  // Strict CSP for production, Lax for Dev (HMR requires ws:)
  // backend runs on 127.0.0.1:5000, so we must allow it.
  const cspContent = isProd
    ? "<!-- Production CSP --> <meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'self'; script-src 'self'; worker-src 'self' blob:; child-src 'self' blob:; connect-src 'self' https: http://127.0.0.1:* ws://127.0.0.1:*; img-src 'self' data: blob: http://127.0.0.1:*; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'self';\">"
    : "<!-- Dev CSP --> <meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'self'; connect-src 'self' http: ws: data:; script-src 'self' 'unsafe-inline' 'unsafe-eval'; worker-src 'self' blob:; child-src 'self' blob:; img-src 'self' data: blob: http:; style-src 'self' 'unsafe-inline';\">";

  /**
   * Inline Vite plugin that replaces the <!-- csp --> comment placeholder in any
   * HTML file with the resolved CSP meta tag. Applied to all HTML files so
   * index.html receives the tag.
   */
  const injectCspPlugin = {
    name: 'inject-csp',
    transformIndexHtml(html) {
      return html.replace(/<!-- csp -->/g, cspContent);
    },
  };

  return {
    plugins: [
      react(),
      injectCspPlugin,
    ],
    resolve: {
      alias: [
        // Match the longer path first to avoid Vite appending suffixes like
        // '/promises' to the replacement file path.
        { find: 'node:fs/promises', replacement: path.resolve(import.meta.dirname, 'ui', 'common', 'utils', 'nodeFsShim.js') },
        { find: 'node:fs', replacement: path.resolve(import.meta.dirname, 'ui', 'common', 'utils', 'nodeFsShim.js') },
        { find: 'fs/promises', replacement: path.resolve(import.meta.dirname, 'ui', 'common', 'utils', 'nodeFsShim.js') },
        { find: 'fs', replacement: path.resolve(import.meta.dirname, 'ui', 'common', 'utils', 'nodeFsShim.js') }
      ]
    },
    server: {
      // In regular dev we bind to loopback. If DEV_LAN=1 is set the dev server
      // should be LAN-accessible for testing from other devices (e.g., a tablet).
      host: (typeof process !== 'undefined' && process.env && process.env.DEV_LAN === '1') ? "0.0.0.0" : "127.0.0.1",
      port: (typeof process !== 'undefined' && process.env && process.env.DEV_PORT) ? parseInt(process.env.DEV_PORT, 10) : 5173,
      // don't watch large folders like Python virtualenvs or node_modules to avoid inotify limits
      watch: {
        ignored: ['**/.venv/**', '**/node_modules/**', '**/dist/**', '**/out/**'],
        // An editor empties a file before it writes it. Read too early, the
        // empty file would be served until the next change.
        awaitWriteFinish: { stabilityThreshold: 200, pollInterval: 50 }
      }
    },
    root: 'ui',
    publicDir: '../public',
    build: {
      outDir: '../dist',
      emptyOutDir: true,
      // Vite 8 bundles with Rolldown, so the old `rollupOptions` key is now
      // `rolldownOptions`, and the object form of `manualChunks` is gone.
      // Each `codeSplitting` group below puts one package (plus the packages
      // it imports) into its own named chunk, as `manualChunks` did before.
      rolldownOptions: {
        input: {
          main: path.resolve(import.meta.dirname, 'ui/index.html'),
        },
        output: {
          codeSplitting: {
            groups: [
              { name: 'vendor', test: /[\\/]node_modules[\\/](react|react-dom)[\\/]/ },
              { name: 'plotly', test: /[\\/]node_modules[\\/]plotly\.js-dist-min[\\/]/ },
              { name: 'fits', test: /[\\/]node_modules[\\/]jsfitsio[\\/]/ },
            ],
          },
        }
      },
      chunkSizeWarningLimit: 2000
    },
    base: './',
  };
});
