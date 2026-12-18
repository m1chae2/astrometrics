# Planetarium

This folder holds the Planetarium display. It draws the sky from your site, lets you find objects and send the telescope to them, and sends targets and framing to the observation packages. The user manual describes every control: see [Planetarium](../../documentation/user_interface/manual/planetarium.md).

Terms are defined in the [glossary](../../documentation/Glossary.md). This file also explains each term when it first appears.

## What each folder is for

- `PlanetariumDisplay.tsx` puts the display together: the left column, the sky map, the filter bar (chips and sky controls), the time bar and the Framing panel. It keeps the selected object and takes the hand-offs from other displays.
- `components/` holds the map and its panels. `CelestialSkyMap.tsx` draws the map, `PlanetariumBrowserColumn.tsx` is the left column (see below), `PlanetariumInfoCard.tsx` is the card for a clicked object (it adds the session's alignment section when the object is the chosen session's target), `FramingPanel.tsx` is the framing panel, and `PlanetariumToolbar.tsx`, `PlanetariumContextMenu.tsx`, `PlanetariumDateTimeModal.tsx` (not opened by any control for now) and `AlignmentPointCard.tsx` (the alignment section, and a card of its own for a marker with no matching object, both in the side column) hold the other controls. `utils/alignmentMatch.ts` decides whether an object is the session's target.
- `hooks/` holds the data hooks. `useTargetListFilter.ts` applies the target filters and the horizon box to the left column, `useDrillInColumn.ts` runs its two levels, `useSkyVisibleObjects.ts` picks the stars, target markers and pictures the map draws, and `useSelectedSourceVisibility.ts` asks the backend for the selected object's rise and set times. `useTargetPackage.ts` and `useMosaicPreview.ts` serve the package actions (see below).
- `layers/` holds the overlays drawn on the map, such as stars, grid, constellations, the field of view and the framing outline (`FramingOverlay.ts`).
- Another display asks the map to center on a target with the `showOnSky` hand-off (see `ui/common/utils/README.md`). `PlanetariumDisplay.tsx` waits until the target lists have loaded, then acts on it. The `locateStar` hand-off from the Astronomy Manager works the same way. Both arrive even if the Planetarium was hidden when they were sent. In the other direction, *Open in Astronomy Manager* in the right-click menu sends the `astronomySelectStar` hand-off; no star or display name is written to browser storage.
- While the Planetarium is hidden, `App.tsx` pauses it: the drawing loop, the time playback and the arrow-key listeners stop, and start again when it is shown. The map's view and the time offset are kept.
- `webgl/`, `utils/` and `styles/` hold the star renderer, the projection and time helpers and the stylesheets.
- Star look: brightness and radius (2 to 4 px) are spread over the stars in the view, from the brightest one to the view's limiting magnitude (`computeMagnitudeScale` in `layers/StarOverlay.ts`), the same in the WebGL renderer and the 2D fallback. Every star is a filled dot, library stars (no catalog driver) included; a class-colored star keeps its class color. A library star with no catalog magnitude has nothing to place it on the scale, so it is drawn at the faintest size and fades in as the view narrows below 10 degrees. `utils/starDedupe.ts` drops a catalog star within 2 arcseconds of a library star that is itself drawn (checked at draw time and on a click), so each star is drawn once and a catalog star stays when Measured Stars is off. The Layers check box *Measured Stars* gates the library stars and the target markers.
- `tests/` holds the Vitest tests.

## Left column

The left column works in two levels. Level 1 is the target list (with a star chip on, the matching stars of the library) at the full height of the column. Picking an entry centers the map on it, as before, and slides the column to level 2: the stars of that target (with a star chip on, the matching stars in it), with the target's name and a *‹ Targets* button in the title row. The button, or Escape, slides back to level 1 with the entry still picked. The slide uses the Framing panel's timing and is off when the system asks for reduced motion. To keep it smooth, the map centers on the target only after the slide ends, and a target's first page of stars starts loading while the pointer rests on its row (`prefetchAstronomyList`), so the star list is filled as it slides in. The level that is off screen is inert, so Tab skips it. Arrow keys move through level 1 and move the map, but do not slide; Enter opens the picked entry. A *Show on sky* request, and a *Locate in Planetarium* request that names the star's target (the Astronomy Manager sends the target picked in its list), open that target's star list.

Level 1 starts with the shared *Filter Targets* panel (`targetList.filterPanel` from `useTargetListLogic`, drawn by `TargetListFilterPanel`), the same panel Image Processing shows: the *By catalog* and *By camera* tabs, the category list (*All Targets*, *Messier Catalog*, *NGC IC Catalog*, *Stars*, *Planets*, *No Image*) and the *A–Z* / *Newest* sort row. The *Above horizon* box sits at the right end of the panel's title row (`topPanelHeaderContent` of `RadioListManager`), and clicking the title folds the column. The target list, with its search box, is below the panel. The choices are shared with the other screens.

The sky follows the same filters. The target markers and the *Images* layer show only the library targets that pass the panel's filter and, when it is on, *Above horizon* (`utils/skyTargetFilter.ts`). One set of visible targets serves both, and a hidden target's picture is never loaded. The search text does not change the sky, and the selected target stays drawn. Markers that are not library targets are not filtered.

## Targets below the horizon

In *By target*, a target that is at or under the horizon (altitude 0° or less) at the planning time gets a small grey *Below* badge beside its S and P badges. Targets that are up get no badge. The *Above horizon* box in the title row hides the badged targets; the choice is remembered in this browser. The check uses the library targets' positions and your site (`hooks/useTargetsBelowHorizon.ts`). It runs once for a fixed planning time and once a minute when the time is Now. A target with no position gets no badge, and the filter hides it. Until the site has loaded there are no badges and the box is greyed.

## Star filter chips

The chip row (`ui/common/components/StarFilterBar.tsx`, used only by the Planetarium) holds toggle `Badge`s: *Stars* (a spectrum or photometry), *Variable*, *Emission* and *Galaxies*, then the classes O to M, C and WR (the library's class W). Chips combine with AND. The library takes one class, so the class chips are a single choice. With a star chip on, one request, `stars:query_filtered` (`hooks/useFilteredStars.ts`), lists the matching stars (library-wide, or inside the open target); the left column shows them and the map shows only them, each in its class color and drawn whole when there are 200 or fewer. The rows read star summaries (no whole star) and show the class probability. *Galaxies* filters the target list (`planetarium:get_galaxy_targets`) and the target markers. The colors are the `--star-color-*` tokens in `theme.css` (the chips carry the class colors, and there is no separate legend); a star with a spectrum but no class is gray. The left column folds to a strip like the Astronomy Manager's. A star list never uses the selection's pending id, so only the picked star is highlighted.

## Toolbar and sessions

The sky controls sit at the right end of the filter bar, which stays on one line (the chips shrink and scroll first). They are the shared compact `Toolbar`: the Layers menu (sky layers, then Telescope, FOV Outline and Images), the session picker and the FOV readout. The planning time readout and the Date & Time button are left out until the planning workflow is defined (the state and the shared planning time are unchanged; the bottom time bar still works). The toolbar is the shared compact `Toolbar` (small labels, compact controls, one text size). With *No Session Selected* the map draws no session overlays; picking a session draws its pointings, syncs and error arrows. While tracking is on, the time bar shows a *Tracking equatorial* chip.

## Images layer

The Layers menu's *Images* switch (remembered) lays each target's processed stack picture on the sky; its opacity is in the Layers menu. The backend (`planetarium:get_stack_pictures`) gives each picture (the color picture when there is one, else the stack's preview) with where a 17 x 17 grid of picture points lies on the sky, from the stretched stack's plate solution including its distortion terms. The library works this out (`visualization.get_sky_picture`) and keeps each answer until the files change. `layers/StackPictureOverlay.ts` splits the grid into triangles, sends each corner through the map's own projection and draws the picture into each triangle, under the grid, lines, markers and stars. Only pictures in view are loaded (`hooks/useStackPictures.ts`), as a smaller copy unless the view is zoomed in on one. A picture drawn much smaller than its file is drawn from a cached copy halved until it is close to its on-screen size, with high quality smoothing, so point-like stars do not flicker as the sky slowly moves. The layer shows while it is on.

## Target markers

`layers/TargetOverlay.ts` marks each library target, and `layers/targetMarkers.ts` picks the marker:

- A target whose picture the *Images* layer draws gets the same marker and name label as one without a picture, drawn above the picture (`TargetOverlay` is after `StackPictureOverlay` in the draw order in `CelestialSkyMap.tsx`). When it is the selected target, a thin line also traces the picture's edge (`chooseFootprintOutline`): the outer points of its sky grid, sent through the map's projection, so the line bends and turns with the picture. The marker shows the object and the line shows how far the picture reaches, so the selected target keeps both.
- A target with a catalog shape (major axis, minor axis and position angle) gets an ellipse of that shape. Its direction comes from projecting a point a short way along the position angle, so it stays right when the sky turns on screen. The library records only the major axis for now (`majorAxisArcmin`, SIMBAD's size, from `planetarium:get_targets`), so most targets are a circle of that size. The ellipse is scaled like the stars and never smaller than the small ring's size (the selected one, 16 px across).
- Any other target gets a small, faint ring of fixed size. When it is selected, four corner brackets frame the object's size: its catalog major axis, else its field of view. The brackets and the ellipse are never smaller than 16 px, so the selected target shows at any zoom.

A target that is not selected and is drawn as a ring or an ellipse gets a name label in the look of the FITS viewer's Astrometry label for a galaxy or nebula: a rounded dark badge with a `--field-object-marker` green edge, the name, and a short line to the marker when the badge does not touch it. `layers/targetLabels.ts` places it with the viewer's own helpers (`fieldObjectLayout.ts` in `ui/common/fitsViewer/utils`): the largest objects first, up to a cap that grows with the map's area, each badge on the first free side (above, below, right, left); an object with no free side has none. `TargetOverlay` draws it. Stars have no label. The selected target gets no name label, because its panel is open beside the map. A target with a catalog size is drawn at that size and turned to its position angle (a circle of the major axis when the library has no minor axis or angle), so it grows with the zoom; one too small is grown to the smallest size, keeping its shape. Only a target with no known size gets the fixed ring. The marker colors are the `--sky-target-marker` (the same light green as `--field-object-marker`) and `--sky-target-marker-selected` (bright blue) tokens in `theme.css`, read through `ui/common/utils/themeToken.ts`. A click picks a target anywhere within the size its marker is drawn at (`utils/hitTesting.ts`); a star under the click wins.

## Tracking view

With tracking on (the `t` key, or a list pick that asks for it), the map follows one point of the sky, the picked object's RA and Dec. The camera eases to a new point once. After it arrives, the map sets the camera each frame from the same clock reading that draws the stars, so the stars stay still on screen while the horizon and the other alt-az overlays drift (`utils/trackingView.ts`). Only a different point makes the camera move again.

## Smooth sky motion

The map reads the clock on every animation frame, so the sky turns smoothly, even at a 0.1° view where one second of sky turning is about 15 arcseconds. While time plays, the offset is carried forward between the 100 ms playback steps (`hooks/useTimeController.ts`). Only the cheap projection runs on each frame. Catalog queries, visibility and labels do not. The map draws a frame again only when the sky has turned by more than a quarter of a pixel since the last draw (`utils/skyMotion.ts`). A wide view therefore idles (a draw every few seconds), and a tight view draws almost every frame. In tracking mode the camera turns with the sky, so it gets the same quarter-pixel tolerance.

## Package actions

The Planetarium sends two things to the observation packages. Both work on the package of the chosen target (`hooks/useTargetPackage.ts`).

- *Add to observation package* is a button on the information card. It looks for the target's planned package, then its suggested package. If it finds neither, the library creates an empty package (`plan:create_package`). For a catalog star that is not in the library yet, the library first creates the target from its catalog name. If the library cannot find the name, it refuses, and the card shows the reason under the button.
- *Send framing to package* is a button in the Framing panel. It stores the center, the rotation and the panels in the target's package.

## Framing panel

The selected object's card sits in the top-right corner of the sky. Its Framing button opens a panel for the object, under the card in the same column, so the two never cover each other. You set Rows, Columns, Overlap (%) and a rotation. The panel asks the library for the panel centers and corners (`mosaic:preview`) and draws each panel's outline on the map. The rotation is in degrees east of north. The words that explain the rotation come from the library and sit behind the ⓘ button beside the Rotation box. The Planetarium does no framing math. Send framing to package stays off, with its reason shown, until a target is chosen and the library has returned panels.

## Device commands

Slew Telescope Here, in the right-click menu, is a device command. It is greyed, with a Why unavailable? button, while Ekos controls the equipment (`ui/common/hooks/useCommandAvailability.ts`). With the simulated observatory it is on, because the commands reach only simulated devices. A failed slew shows one error message.

## Shared time and target

The current target and the planning time follow the backend's handoff state, so a second Planetarium window shows the same target and time (`ui/common/context/HandoffContext.tsx`). Choosing a time in the Date & Time dialog, or clicking an alignment point, sets the shared planning time.

For exact behavior, read the code.

The Planetarium has no spectral line filter; the Astronomy Manager's *Features* tab sets it.

The chip counts come from one request, `planetarium:get_counts`, which runs indexed count queries and is kept until the library changes. They cover the open target's stars while a target's star list is showing, else the whole library, and do not change when a chip is on.
