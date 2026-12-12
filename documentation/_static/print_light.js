/**
 * Print the documentation in light mode.
 *
 * The site opens in dark mode. A printed page or a PDF saved from the
 * browser would then have light text on a black background. This script
 * switches the page to light mode while it prints and restores the reader's
 * choice afterward. The saved choice in the browser is not changed.
 */

/** The theme shown before printing started, or null when not printing. */
let themeBeforePrint = null;

/** Switch the page to light mode for printing. */
function useLightThemeForPrint() {
  if (themeBeforePrint !== null) return;
  themeBeforePrint = document.documentElement.getAttribute('data-theme');
  document.documentElement.setAttribute('data-theme', 'light');
}

/** Restore the theme that was shown before printing. */
function restoreThemeAfterPrint() {
  if (themeBeforePrint === null) return;
  document.documentElement.setAttribute('data-theme', themeBeforePrint);
  themeBeforePrint = null;
}

window.addEventListener('beforeprint', useLightThemeForPrint);
window.addEventListener('afterprint', restoreThemeAfterPrint);
window.matchMedia('print').addEventListener('change', (event) => {
  if (event.matches) useLightThemeForPrint();
  else restoreThemeAfterPrint();
});
