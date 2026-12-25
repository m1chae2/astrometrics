# Planetarium

![Planetarium](../user_guides/assets/planetarium.png)

The Planetarium shows the sky from the observing site, locates objects and slews the telescope to them. This page describes the layout of the Planetarium, its map controls, the objects, the framing, the time bar and equipment, and the related settings.

## Layout

The left column lists targets and stars. The center is the sky map, with one bar above it (the filter chips on the left, the sky controls on the right) and a time bar at the bottom.

## Map controls

| Control | Action |
| --- | --- |
| Target list | Lists targets below a Filter Targets panel, the same panel as in [Image Processing](image_processing.md). Its two tabs, *By catalog* and *By camera*, pick which targets to list, and the *A–Z* and *Newest* tabs at the bottom set the order. An *Above horizon* box at the right of the panel title hides targets at or under the horizon, and clicking the title folds the column. Each row shows at its right how many targets the list would show if you picked it. The search box is below the panel. Picking a target opens its stars. Selecting a star centers the map on it |
| Filter chips | The bar above the map holds toggle chips: *Stars* (the number is every star your pictures detected; the chip itself keeps the stars with photometry or a spectrum), *Variable* (our period or dip search found something), *Emission* (the spectrum shows the star's own hydrogen emission, a detected or a possible bump, so its type ends in "e"; a possible bump is a maybe), *Galaxies*, then one chip for each class from O to M, then *C* (carbon stars) and *WR* (Wolf-Rayet stars). Each chip shows a count. The counts cover the targets the target list shows, so they change with the catalog, the camera, the search box and the *Above horizon* box (the whole library when none is set), or the open target while its star list is open (*Stars* counts each detected star once, even when two pictures show it, and *Galaxies* counts the distinct galaxies your pictures show, each once even when two targets show it; inside the open target it counts every galaxy seen in that target's field, not only the target itself, so M 13 also counts the two galaxies beside it. A picture whose astrometry has not run, or was made again since, adds no stars), and they do not change when you turn a chip on. A dash means the counts are not loaded yet |
| Combining chips | Chips combine: every chip that is on narrows the stars. *Stars*, *Variable* and *Emission* are independent. The class chips take one choice; press a chip again to turn it off. With any of these on, the left column lists the matching stars (the whole library, or inside the open target) and the map shows only those stars, in their class colors. A star with a measured class shows how likely the class is. *Galaxies* filters the target list to the targets that are galaxies or whose pictures show one, instead of filtering stars. It also outlines and names every galaxy that astrometry found in your pictures, the same galaxies the Image Processing view circles. The chip starts off, and the outlines show only while it is on. They appear when the map is about 5 degrees wide or less, and a galaxy too small to see is drawn as a small outline. Names appear when you zoom in a little more, or at once for a large galaxy. A target that is one of these galaxies is always drawn with the galaxy's real shape instead of a round marker, with the chip on or off, and you can still click it. Pictures whose astrometry ran before the galaxy search have none, so run astrometry again on them to count their galaxies. |
| Layers menu | Check boxes for Catalog Stars, Constellations, Coordinate Grid, Measured Stars, Ground Horizon and Tracking Risk Heatmap, then Telescope (where the mount points: a cross-hair, or the camera's field when zoomed in), FOV Outline (the outline of the camera's field of view) and Images (each target's stack picture on the sky, with an opacity slider). Measured Stars shows the stars of your own library, and the target markers. A marker is a light green ellipse the size of the object on the sky, turned to its [position angle](../../Glossary.md#observing-and-the-app), so it grows as you zoom in; a star cluster, or an object with no known shape, is a circle of its length, and one too small to see is drawn at the smallest size that shows. A target with no known size gets a small ring. Each target that is not selected has a name label like the one in the Image Processing view's Astrometry overlay: a dark rounded box with a green edge and the name, beside the marker. Crowded labels are left out, the largest objects first, and zooming in brings more back. The markers and labels stay on top of a target's picture when the Images layer is on. The selected target has no label, because its card is open; when it has a picture, a thin line also traces the picture's edge. The heatmap colors the sky by how likely the mount's tracking is to smear stars into short lines |
| Star appearance | Every star is a dot, including the stars of your own library. A library star that is also in a catalog is drawn once. The brighter a star is, the stronger and bigger it is drawn, from the brightest star in view down to the faintest star the view shows, so the spread changes as you zoom and pan. While a filter chip is on, the stars keep their class colors |
| Find telescope | Moves the map to where the telescope points and follows that point of the sky. Shown while the telescope is connected |
| Night menu | No Night Selected, All Nights (Newest of Each Target), or one past night. A night draws its alignment points on the map: where the telescope pointed, and how steadily it stayed there. All Nights draws the newest point of each target. The polar alignment is drawn for the night of the latest polar alignment run. These details show only while a night is chosen here; with No Night Selected, a picked object shows just its own information. A click on a point opens a card with the pointing error, frame count and exposure total. The card plots the frame centers around their mean. Its ellipse is the 1σ error ellipse, which holds about 39% of the points (a 1σ interval holds 68% of a single measurement, but an ellipse covers two directions at once) |
| FOV readout | Field of view of the map in degrees |
| Mouse drag and wheel | Drag moves the view. The wheel zooms |
| Arrow keys | Move the view. Ctrl+Up and Ctrl+Down zoom |

## Objects

| Control | Action |
| --- | --- |
| Click on an object | Selects the object and opens an information card |
| Right-click on an object | Opens a menu with the star ID and coordinates. Open in Astronomy Manager appears when the object has a spectrum or photometry. Slew Telescope Here appears when a mount is connected. It is grayed out while Ekos, the imaging module of KStars, controls the equipment, with a Why unavailable? button beside it |
| Information card | Sits in the top-right corner of the sky and scrolls when it is taller than the space. Under the name it says when the object can be observed in the dark of the night, within the telescope's [altitude limits](observatory_manager.md#telescope-controls), on this computer's clock: *All night*, *Until 8:04 PM*, *From 11:43 PM*, *8:11 PM – 2:10 AM* or *Not tonight*. *Details* lists the rise and set times in UTC. For a star that is not in your library it then shows the magnitude, a catalog value, and the spectral type. View in Astronomy Manager appears for stars with data. When a night is chosen and the object is a target of that night (for example M 31), the same card adds an Alignment section below, with the dispersion target, the drift chart and the tracking numbers, and one close button closes it all. Clicking the marker of the night opens the same card. A marker whose target is not on the map opens a card of its own in the same place |
| Library lines | For a target in your library, the card shows your exposure time for each filter and the month of the newest picture, or *No pictures yet*. Frames that were set aside do not count. With more than three filters it shows the total, and *Details* lists each one. The next line says *Photometry*, *Spectrum* or both when the target's stars have them, like the P and S badges in the lists. For a star with a spectrum it also gives the type measured from it |
| Suggestion line | At most one sentence, such as how much of the noise one more hour of exposure removes. It comes from the library's suggestion for the target and shows only when that suggestion rests partly on measurements from your own pictures. A best-case estimate is not shown |
| Details | A button on the information card, closed at first. It lists RA/Dec, Alt/Az, Hour Angle (the time since the object crossed the north-south line of the sky), Rise/Set and Transit in UTC (a time standard that does not change with the season or place), the time to the meridian flip when known, and for stars Magnitude and Spectral Type. For a star in your library the spectral type is the class of its own best spectrum, and it is empty until the star has one; for a star only a catalog lists, it is the catalog's type |
| Plan this target | On the information card. Plans the target, so that it appears as Planned in the [Observation Manager](observation_manager.md). A target that is planned or suggested already is not planned twice. It, and Add to Tonight and Send framing to observation, are hidden when the Observation Manager is turned off in Settings |
| Add to Tonight | On the information card, beside Plan this target. Puts the target in tonight's package, planning it first if needed. You set the exposures later in the [Observation Manager](observation_manager.md). The button reads In Tonight when the target is already in the package |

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
