# Planetarium

![Planetarium](../user_guides/assets/planetarium.png)

The Planetarium shows the sky from the observing site, locates objects and slews the telescope to them. This page describes the layout of the Planetarium, its map controls, the objects, the framing, the time bar and equipment, and the related settings.

## Layout

The left column lists targets and stars. The center is the sky map, with one bar above it (the filter chips on the left, the sky controls on the right) and a time bar at the bottom.

## Map controls

| Control | Action |
| --- | --- |
| Target list | Lists targets below a Filter Targets panel, the same panel as in [Image Processing](image_processing.md). Its two tabs, *By catalog* and *By camera*, pick which targets to list, and the *A–Z* and *Newest* tabs at the bottom set the order. An *Above horizon* box at the right of the panel title hides targets at or under the horizon, and clicking the title folds the column. Each row shows at its right how many targets the list would show if you picked it. The search box is below the panel. Picking a target opens its stars. Selecting a star centers the map on it. A star picked on the map or sent from another screen opens the list of its own target, on the page that holds it; a star of no target leaves the target list with none marked |
| Filter chips | The bar above the map holds toggle chips: *Stars* (the number is every star your pictures detected; the chip itself keeps the stars with photometry or a spectrum), *Variable* (our period or dip search found something), *Emission* (the spectrum shows the star's own hydrogen emission, a detected or a possible bump, so its type ends in "e"; a possible bump is a maybe), *Galaxies*, then one chip for each class from O to M, then *C* (carbon stars) and *WR* (Wolf-Rayet stars). Each chip shows a count. The counts cover the targets the target list shows, so they change with the catalog, the camera, the search box and the *Above horizon* box (the whole library when none is set), or the open target while its star list is open (*Stars* counts each detected star once, even when two pictures show it, and *Galaxies* counts the distinct galaxies your pictures show, each once even when two targets show it; inside the open target it counts every galaxy seen in that target's field, not only the target itself, so M 13 also counts the two galaxies beside it. A picture whose astrometry has not run, or was made again since, adds no stars), and they do not change when you turn a chip on. A dash means the counts are not loaded yet |
| Combining chips | Chips combine: every chip that is on narrows the stars. *Stars*, *Variable* and *Emission* are independent. The class chips take one choice; press a chip again to turn it off. With any of these on, the left column lists the matching stars (the whole library, or inside the open target) and the map shows only those stars, in their class colors. A star with a measured class shows how likely the class is. *Galaxies* filters the target list to the targets that are galaxies or whose pictures show one, instead of filtering stars. It also outlines and names every galaxy that astrometry found in your pictures, the same galaxies the Image Processing view circles. The chip starts off, and the outlines show only while it is on. They appear when the map is about 5 degrees wide or less, and a galaxy too small to see is drawn as a small outline. Names appear when you zoom in a little more, or at once for a large galaxy. A target that is one of these galaxies is always drawn with the galaxy's real shape instead of a round marker, with the chip on or off, and you can still click it. Pictures whose astrometry ran before the galaxy search have none, so run astrometry again on them to count their galaxies. |
| Layers menu | Check boxes for Catalog Stars, Constellations, Coordinate Grid, Measured Stars and Ground Horizon, then Telescope (where the mount points: a cross-hair, or the camera's field when zoomed in), FOV Outline (the outline of the camera's field of view), Sync Markers (off until you choose it) and Images (each target's stack picture on the sky, with an opacity slider). Sync Markers draws a small diamond where the telescope pointed on the chosen night, with an arrow when the first slew ended far off. Click a diamond to open its card. Keep-out Zones, listed when there is something to show, marks sky in two ways. Faint red with a thin outline is blocked sky: everything below the telescope's minimum altitude, sky that trees and houses cover according to a skyline scan or a saved zone, and sky below something blocked. A very faint gray is sky that nothing is known about. All other sky is clear, including sky seen through thin twigs and sky where you took good pictures from the same spot. The red follows a new minimum altitude as soon as you save it. While a scan runs, its patches appear one by one with more detail: a paler red for sky seen through twigs, and hatching where a reading is in doubt. Measured Stars shows the stars of your own library, and the target markers. A marker is a light green ellipse the size of the object on the sky, turned to its [position angle](../../Glossary.md#observing-and-the-app), so it grows as you zoom in; a star cluster, or an object with no known shape, is a circle of its length, and one too small to see is drawn at the smallest size that shows. A target with no known size gets a small ring. Each target that is not selected has a name label like the one in the Image Processing view's Astrometry overlay: a dark rounded box with a green edge and the name, beside the marker. Crowded labels are left out, the largest objects first, and zooming in brings more back. The markers and labels stay on top of a target's picture when the Images layer is on. The selected target has no label, because its card is open; when it has a picture, a thin line also traces the picture's edge |
| Star appearance | Every star is a dot, including the stars of your own library. A library star that is also in a catalog is drawn once. The brighter a star is, the stronger and bigger it is drawn, from the brightest star in view down to the faintest star the view shows, so the spread changes as you zoom and pan. While a filter chip is on, the stars keep their class colors |
| The Sun | A yellow disk named *Sun*, drawn where the Sun is at the time the map shows, also when you move the time slider. The ground covers it when it has set |
| Find telescope | Moves the map to where the telescope points and follows that point of the sky. Shown while the telescope is connected |
| Night menu | No Night Selected, All Nights (Newest of Each Target), or one past night. With a night chosen, the card of a target of that night shows how it was tracked: the time tracked, the tracking error, the number of tracking readings (positions measured while tracking, not pictures), any drift in RA or DEC and any failed plate solve. The time between two visits to a target, when the telescope was on something else, is not counted. All Nights gives the newest visit of each target. The polar alignment is drawn on the map for the night of the latest polar alignment run. These details show only while a night is chosen here; with No Night Selected, a picked object shows just its own information. With Sync Markers on, a click on a marker opens the same numbers. The card plots the tracking readings around their mean. Its ellipse is the 1σ error ellipse, which holds about 39% of the points (a 1σ interval holds 68% of a single measurement, but an ellipse covers two directions at once) |
| FOV readout | Field of view of the map in degrees |
| Mouse drag and wheel | Drag moves the view. The wheel zooms |
| Arrow keys | Move the view. Ctrl+Up and Ctrl+Down zoom |

## Objects

| Control | Action |
| --- | --- |
| Click on an object | Selects the object and opens an information card |
| Right-click on the sky | Opens a small menu for the object there, or for that place in the empty sky, with its altitude at this moment. Slew Telescope Here appears when a mount is connected. It is grayed out below the horizon, during a session, and while the app may not command the mount. Copy Coordinates copies the RA and Dec as text |
| Information card | Sits in the top-right corner of the sky and scrolls when it is taller than the space. The title is the target's catalog name, such as *M 13*, with its common name under it when it has one, or the star's name. Below that it says when the object can be observed in the dark of the night, within the telescope's [altitude limits](observatory_manager.md#telescope-controls), on this computer's clock: *All night*, *Until 8:04 PM*, *From 11:43 PM*, *8:11 PM – 2:10 AM* or *Not tonight*. Below the buttons is *Details*. When a night is chosen and the object is a target of that night (for example M 31), the same card adds an Alignment section below, with the dispersion target, the drift chart and the tracking numbers, and one close button closes it all. Clicking the Sync marker of the target opens the same card. A marker whose target is not on the map opens a card of its own in the same place |
| Images table | For a target in your library, the card lists your images: one row for each filter and exposure time, with the count and the total time. Frames that were set aside do not count. A target with no images has no table |
| A star | Chips give the type in the catalog, the type from the star's own spectrum, *Variable* for a star a catalog lists as variable, and any repeating pattern found in your measurements. A small spectrum marks the lines found (detected or possible) with dashed lines, and a small plot shows the brightness night by night, brighter up, with the date of each night. Saturated points are left out. Neither shows values under the pointer; select one to open the star in the Astronomy Manager. A table gives the magnitude (the range, for a variable star) and the period when known |
| Buttons | Add Observation, then side by side Framing and Image Processing (for a target in your library, which opens its frames) or Astronomy Manager (for a star with data) |
| Details | A heading on the information card, closed at first. It opens to RA, Dec, Altitude, Azimuth, Rises, Transit, Sets and the time to the meridian flip when known. Rise, transit and set are on this computer's clock |
| Add Observation | On the information card. Puts the target in the Observations list of the [Observation Manager](observation_manager.md), where Add puts it in tonight's schedule. A target with a planned observation there shows Observation Planned and is not added twice. For a target with a suggested observation, the button plans the suggestion. The button and Send framing to observation are hidden when the Observation Manager is turned off in Settings |

## Framing

| Control | Action |
| --- | --- |
| Framing button and panel | Opens a panel for the selected target with Rows, Columns, Overlap (%) and a rotation. The panel lists the center and rotation of each panel, and the map outlines each panel. The rotation is in degrees east of north |
| Send framing to observation | Saves the center, rotation and panels in the target's planned observation. It is off, with the reason shown, until a target is selected and the panel list has panels |

## Time bar and equipment

| Control | Action |
| --- | --- |
| Play button | Starts and pauses the motion of the sky. While playing, a menu sets the speed |
| Slider | Sets the time from 12 hours before now to 12 hours after. The label reads Live Time or the offset in hours |
| Equipment button | Shows the camera name and opens a panel with Telescope, Focal Length, Camera, Pixel Size, Sensor, Plate Scale (the pixel scale) and FOV. Only the camera can be changed there |
| Deep catalog prompt | Appears when the Gaia DR3 star catalog, a large catalog of star positions and brightnesses, is missing or incomplete on this computer. It shows a command to run in a terminal. Copy copies it. Not now and Don't remind me hide the prompt |

## Related settings

- [Equipment tab](settings.md#equipment-tab)

## Summary

- The Planetarium shows the sky map for the observing site and a list of targets and stars.
- Map controls and the time bar change the view and the time.
- The view locates objects, sets the framing and slews the telescope.

## Sections

- [Window and views](window.md)
- [Astronomy Manager](astronomy_manager.md)
- [Observation Manager](observation_manager.md)
- [Monitoring, control and planning](../../observatory/planning_control_review.md)
