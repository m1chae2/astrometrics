# Planetarium

![Planetarium](../user_guides/assets/planetarium.png)

The Planetarium shows the sky from the observing site, locates objects and slews the telescope to them. This page describes the layout of the Planetarium, its map controls, the objects, the framing, the time bar and equipment, and the related settings.

## Layout

The left column lists targets and stars. The center is the sky map, with a toolbar at the top right and a time bar at the bottom.

## Map controls

| Control | Action |
| --- | --- |
| By target and By spectral class | Work as in the [Astronomy Manager](astronomy_manager.md). Selecting a star centers the map on it |
| Layers menu | Check boxes for Stars, Constellations, Coordinate Grid, My Stars, Ground Horizon and Tracking Risk Heatmap. My Stars shows the stars of your own library, and the target markers. A marker is a light green ellipse the size of the object on the sky, turned to its position angle, so it grows as you zoom in; when the library has only the object's length, the marker is a circle of that size, and one too small to see is drawn at the smallest size that shows. A target with no known size gets a small ring. Each target that is not selected has a name label like the one in the Image Processing view's Astrometry overlay: a dark rounded box with a green edge and the name, beside the marker. Crowded labels are left out, the largest objects first, and zooming in brings more back. The markers and labels stay on top of a target's picture when the Images layer is on. The selected target has no label, because its card is open; when it has a picture, a thin line also traces the picture's edge. The heatmap colors the sky by how likely the mount's tracking is to smear stars into short lines |
| Star appearance | Every star is a dot, including the stars of your own library. A library star that is also in a catalog is drawn once. The brighter a star is, the stronger and bigger it is drawn, from the brightest star in view down to the faintest star the view shows, so the spread changes as you zoom and pan. Stars in the By spectral class mode keep their class colors |
| Telescope and FOV Outline check boxes | Show the mount's pointing mark and the outline of the camera's field of view |
| Session menu | No Session Selected, All Sessions (Cumulative), or one dated session. A session draws its alignment points on the map. A click on a point opens a card with the pointing error, frame count and exposure total. The card plots the frame centers around their mean. Its ellipse is the 1σ error ellipse, which holds about 39% of the points (a 1σ interval holds 68% of a single measurement, but an ellipse covers two directions at once) |
| Date & Time button | Opens the Date and Time dialog. The Date and Time tab has arrows for each part of the date and time. The Julian Day tab moves in steps of one day, counting days in a continuous series. Reset to Now returns to the live sky |
| FOV readout | Field of view of the map in degrees |
| Mouse drag and wheel | Drag moves the view. The wheel zooms |
| Arrow keys | Move the view. Ctrl+Up and Ctrl+Down zoom |

## Objects

| Control | Action |
| --- | --- |
| Click on an object | Selects the object and opens an information card |
| Right-click on an object | Opens a menu with the star ID and coordinates. Open in Astronomy Manager appears when the object has a spectrum or photometry. Slew Telescope Here appears when a mount is connected. It is grayed out while Ekos, the imaging module of KStars, controls the equipment, with a Why unavailable? button beside it |
| Information card | Lists Magnitude and Spectral Type for stars. The magnitude is a catalog value. For a star in your library the spectral type is the class of its own best spectrum, and it is empty until the star has one; for a star only a catalog lists, it is the catalog's type. The card also lists RA/Dec, Alt/Az, Hour Angle (the time since the object crossed the north-south line of the sky) and Rise/Set. View in Astronomy Manager appears for stars with data |
| Add to observation package | On the information card. Opens the target's package in the [Observation Manager](observation_manager.md) library, or creates an empty one. It, and Send framing to package, are hidden when the Observation Manager is turned off in Settings |

## Framing

| Control | Action |
| --- | --- |
| Framing button and panel | Opens a panel for the selected target with Rows, Columns, Overlap (%) and a rotation. The panel lists the center and rotation of each panel, and the map outlines each panel. The rotation is in degrees east of north |
| Send framing to package | Saves the center, rotation and panels in the target's package. It is off, with the reason shown, until a target is selected and the panel list has panels |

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
