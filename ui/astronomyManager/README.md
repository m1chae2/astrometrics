# astronomyManager

This folder implements the "astronomy Manager" UI. Responsibilities:

- Left column: the browse panel and the star list. The panel's `Tabs` are Targets, Classification and Features. Targets is
  the target list with a search box, and the star list under it shows the target's stars. Classification lists the classes
  O to M, C and WR with their library-wide star counts, and Features lists emission-line stars, variable stars and each
  spectral line with its count (`planetarium:get_counts` without a target). The class and feature lists are compact label
  and value rows (`SelectableList` `compact`), hide rows with no stars, and take one pick at a time; the same row again
  clears it. A pick lists the matching stars library-wide (`hooks/useFilteredStarList.ts`, `stars:query_filtered`) with
  each star's class probability. Each tab keeps its own pick. There is no filter chip row on this screen. Clicking the
  panel title folds the whole column to a thin strip that shows "Targets" and the selected target, the same
  `CollapsibleColumn` that Image Processing uses. Clicking the strip opens it again. The choice is remembered under
  `astrometrics:astronomyManager:targetListCollapsed`.
- "Back to image" (on the star card, after the person opened a star from the Image
  Processing picture): the same star under the same target puts the saved Image Processing
  view back. Any other star, or a star of a target picked here later, opens in Image
  Processing on its target's main stack with the Astrometry overlay on, the star selected and
  the view zoomed in on it (`utils/backToImage.ts`). The target is the one selected in the
  Targets list when the star belongs to it, otherwise the star's first target.
- Center area: `astronomyViewer` — plots the parsed wavelength/flux arrays and
  renders annotations (known lines) when requested.

Key behavior

- The parent component `AstronomyManager.tsx` manages selection and caching of
  spectra. When a `pendingSpectrum` is selected it calls
  `src/services/backendApi.fetchAstronomyData(name, signal)` which returns a parsed
  JSON object from the backend.
- The open star reads itself again when its target changes (`targetsUpdated`, which the app also sends when any
  analysis job ends, even one started outside the app). It swaps in the new record without losing the tab or scroll,
  and a display that was hidden at the time reads it once when shown (`hooks/useSpectrumData.ts`).
- The display code contains parsing logic to support several possible shapes
  returned by the backend. The parsing block normalizes those shapes into two
  `number[]` arrays (wavelength and flux).

Default star

- No view should look empty when there is data to show. When a target's star list first
  loads (on first open, or after the target changes), `useSpectrumList` picks a star
  (`chooseDefaultStar`). The backend lists a target's stars most useful first: the target's own
  star, then stars with a spectrum, then the rest by brightness. The pick is the first star with
  a spectrum or photometry, else the first star.
- A star the user picked in a target is remembered for the session and chosen again when the
  user returns to that target. A star already open on first mount (a hand-off from another
  view) is kept.
- A star opened from another view also moves the Targets list to the star's own target
  (`chooseTargetForStar`, in `utils/handedOffStar.ts`). The target the user came from wins
  when the star belongs to it; otherwise the selected target stays if it holds the star, else
  the first target in the star's record. The Image Viewer sends the target it was showing.
- A target with no stars selects nothing, so the list shows its "No stars found" message.
- The Planetarium's "Stars in <target>" list uses the same hook, so it gets the same default.

Spectrum chart

- Only detected and possible lines are drawn. A line the library could not measure (its samples were
  blanked, or it sits in an air band) is not drawn, not listed in Stellar Analysis and not named in a
  blend label; the gap in the star's line shows the missing data. The stored data is unchanged.
- Drag a box on the chart to zoom the wavelength and brightness axes. The zoom stays while the same star is
  open; opening another star, or double-clicking, goes back to the full range (`uirevision` in `SpectrumViewer.tsx`).
- Brightness is shown as "Normalized flux": the star's curve and each dashed reference curve are scaled so
  their median between 5,450 and 5,650 Å is 1 (5,556 Å is where the Pickles reference library is normalized).
  A curve with no samples in that window uses the median of its whole range. Only the display changes; the
  stored data does not.
- Click the star's own line to add a marker: a thin white line at the nearest measured wavelength, labeled such
  as "6,563 Å · Hydrogen (Hα)". The name appears when a drawn line lies within one resolution element. You can
  place as many markers as you like; labels of close markers sit at different heights. Click near an existing
  marker (within two samples or 1.5% of the visible axis) to remove it. A click off the line changes nothing.
  Opening another star clears all markers.

Caching and cancellation

- This module uses a local cache and an `AbortController` signal to cancel
  in-flight fetches when the user selects a different spectrum quickly.

Testing and extension points

- `astronomyViewer.tsx` is focused on rendering and should accept normalized
  wavelength/intensity arrays so tests can exercise plotting without needing
  backend calls.
- To add custom annotations, enhance `astronomyViewer` and pass annotation
  configuration from the manager component.

Tips for exploring the code

- Start with `AstronomyManager.tsx` to see the parsing logic and caching.
- Inspect `src/services/backendApi.ts` to understand endpoint shapes.
- Use unit tests in `tests/` to validate parsing logic against fixtures.
