# astronomyManager

This folder implements the "astronomy Manager" UI. Responsibilities:

- Left column: the "By target / By spectral class" tabs, the Targets (or Spectral classes)
  list and the star list. Clicking the Targets title folds the whole column to a thin strip
  that shows "Targets" and the selected target, the same `CollapsibleColumn` that Image
  Processing uses. Clicking the strip opens it again. The choice is remembered under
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

Quality chip

- `StarSummaryCard` shows a `QualityChip` (from `ui/common/components/quality/`) under the
  star's details. It asks the library (`advisory:result`) for the statements about this star's
  result. The star's id is the object id. The target is the selected target when the star belongs
  to it, otherwise the first target in the star's record. With no target, no chip shows.
- The card only draws what the library returns, in the order returned.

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
