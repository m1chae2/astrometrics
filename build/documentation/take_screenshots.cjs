/**
 * @fileoverview Takes the pictures of the user manual, in a hidden window of the app's own Electron.
 *
 * Description: The app must be running with the simulator, moved to the public observatory named in EXAMPLE_LATITUDE.
 * The status header shows where the telescope points in two ways, and an observer's latitude can be worked out from
 * them. So the script works it out too, and saves nothing if it is not the example's. It only looks: it starts no
 * session and moves nothing.
 *
 * Before: Start the app with ASTROMETRICS_SIMULATOR_SITE=19.82,-155.47,4205, plan a few targets with M 81 among them,
 * press Start and wait for some pictures of M 81. Set TZ=Pacific/Honolulu for this script, so that the times fit.
 *
 * Usage: npm run docs:screenshots                              every view
 *        npm run docs:screenshots -- "Observation Manager"     some views
 */
const { app, BrowserWindow } = require('electron');
const fs = require('fs');
const os = require('os');
const path = require('path');

const APP_URL = 'http://localhost:5173/';
const FOLDER = path.join(__dirname, '..', '..', 'documentation', 'user_interface', 'user_guides', 'assets');
/** Mauna Kea, a public observatory, in degrees north. */
const EXAMPLE_LATITUDE = 19.8;
const WINDOW_SIZE = { width: 1870, height: 1040 };
/** What no picture shows: the mark of the simulator and passing messages. */
const HIDDEN = '.header__source-chip, .toast-container { display: none !important; }';

/**
 * The views, with what to do before the picture: the text to wait for, the texts to click, how often to zoom the sky
 * map in, and how long to wait afterwards in milliseconds, because a graph and a sky map need time to fill.
 */
const VIEWS = {
  'Observation Manager': { needs: /All night|Not tonight/, clicks: ['M 81'], rest: 5000 },
  'Observatory Manager': { needs: /Connected/, rest: 90000 },
  'Image Viewer': { needs: /All Targets\s+[1-9]/, clicks: ['M 31'], rest: 8000 },
  'Image Processing': { needs: /All Targets\s+[1-9]/, clicks: ['M 31'], rest: 15000 },
  'Astronomy Manager': { needs: /Stars\s+[1-9]/, clicks: ['Alcor'], rest: 8000 },
  Planetarium: { needs: /Stars\s+[1-9]/, clicks: ['Not now', 'M 81'], zoomSteps: 12, rest: 20000 },
};
/** The app's own saved choices for the pictures: the Planetarium shows the images on the sky, at full strength. */
const SAVED_CHOICES = {
  'astrometrics:planetarium:showImages': 'true',
  'astrometrics:planetarium:imagesOpacity': '1',
};
/** How long a view may take to load, in milliseconds. */
const LONGEST_WAIT = 90000;

/**
 * Waits.
 * @param {number} milliseconds How long.
 * @returns {Promise<void>} Resolves afterwards.
 */
const wait = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));

/**
 * Waits until an expression in the page gives something.
 * @param {Electron.WebContents} page The page.
 * @param {string} expression JavaScript for the page.
 * @returns {Promise<unknown>} What it gave, or its last empty answer when the time is up.
 */
async function waitFor(page, expression) {
  let answer = await page.executeJavaScript(expression);
  for (const end = Date.now() + LONGEST_WAIT; !answer && Date.now() < end; ) {
    await wait(1000);
    answer = await page.executeJavaScript(expression);
  }
  return answer;
}

/**
 * Clicks an element that reads exactly a text, once it is there. One in a list comes first.
 * @param {Electron.WebContents} page The page.
 * @param {string} text What it reads.
 * @returns {Promise<void>} Resolves after the click.
 */
async function clickText(page, text) {
  const place = await waitFor(page, `(() => {
    const found = [...document.querySelectorAll('body *')].filter((item) => item.childElementCount === 0
      && item.textContent.trim() === ${JSON.stringify(text)} && !item.closest('.header')
      && item.getBoundingClientRect().width > 0);
    const item = found.find((one) => one.closest('.selectable-list__item')) ?? found[0];
    item?.scrollIntoView({ block: 'nearest' });
    const box = item?.getBoundingClientRect();
    return box ? { x: Math.round(box.x + box.width / 2), y: Math.round(box.y + box.height / 2) } : null;
  })()`);
  if (!place) throw new Error(`not saved, because there is no ${text} to click.`);
  for (const type of ['mouseDown', 'mouseUp']) page.sendInputEvent({ type, ...place, button: 'left', clickCount: 1 });
}

/**
 * Works out the observer's latitude from the declination, altitude and azimuth in the status header.
 * @param {string} header The header's text.
 * @returns {number} Degrees north, or NaN when the header does not show them.
 */
function latitudeOf(header) {
  const angle = (label) => {
    const parts = new RegExp(`${label}\\s*([+-]?)(\\d+)°\\s*(\\d+)'\\s*(\\d+)`).exec(header);
    if (!parts) return NaN;
    return ((parts[1] === '-' ? -1 : 1) * (Number(parts[2]) + Number(parts[3]) / 60 + Number(parts[4]) / 3600) * Math.PI) / 180;
  };
  const [declination, altitude, azimuth] = [angle('DEC'), angle('ALT'), angle('AZ')];
  const north = Math.cos(altitude) * Math.cos(azimuth);
  const size = Math.hypot(Math.sin(altitude), north);
  return ((Math.asin(Math.sin(declination) / size) - Math.atan2(north, Math.sin(altitude))) * 180) / Math.PI;
}

/**
 * Shows one view and saves its picture.
 * @param {BrowserWindow} window The hidden window.
 * @param {string} view The name of the view.
 * @returns {Promise<void>} Resolves when the file is written.
 */
async function photograph(window, view) {
  const page = window.webContents;
  const saved = JSON.stringify({ ...SAVED_CHOICES, appMode: view });
  await page.executeJavaScript(`Object.entries(${saved}).forEach(([key, value]) => localStorage.setItem(key, value))`);
  await window.loadURL(APP_URL);
  const { needs, clicks = [], zoomSteps = 0, rest } = VIEWS[view];
  // A view behind this one may still load, so only what is visible counts.
  const isLoaded = `${needs}.test(document.body.innerText)
    && ![...document.querySelectorAll('[class*="skeleton__"]')].some((item) => item.checkVisibility())`;
  if (!(await waitFor(page, isLoaded))) throw new Error('not saved, because the view did not finish loading.');
  for (const text of clicks) {
    await clickText(page, text);
    await wait(3000);
  }
  for (let step = 0; step < zoomSteps; step += 1) {
    page.sendInputEvent({ type: 'keyDown', keyCode: 'Up', modifiers: ['control'] });
    await wait(200);
  }
  await page.insertCSS(HIDDEN);
  await wait(rest);
  const header = await page.executeJavaScript("document.querySelector('.header').innerText");
  const latitude = latitudeOf(header);
  if (!(Math.abs(latitude - EXAMPLE_LATITUDE) < 1)) {
    throw new Error('not saved, because the header does not show the example observatory.');
  }
  const image = await page.capturePage();
  fs.writeFileSync(path.join(FOLDER, `${view.toLowerCase().replaceAll(' ', '_')}.png`), image.toPNG());
  console.log(`Saved ${view}.`);
}

app.setPath('userData', fs.mkdtempSync(path.join(os.tmpdir(), 'astrometrics-pictures-')));
app.whenReady().then(async () => {
  const asked = process.argv.filter((word) => word in VIEWS);
  const window = new BrowserWindow({ ...WINDOW_SIZE, show: false, frame: false, webPreferences: { offscreen: true } });
  let failed = false;
  await window.loadURL(APP_URL);
  for (const view of asked.length > 0 ? asked : Object.keys(VIEWS)) {
    await photograph(window, view).catch((error) => {
      failed = true;
      console.error(`${view}: ${error.message}`);
    });
  }
  app.exit(failed ? 1 : 0);
});
