# Identifying stars

This tutorial plate solves a stacked image and labels the stars and objects in it. [Plate solving](../basics/sky_positions.md#plate-solving) gives the sky position of every pixel. This page explains how to plate solve a stack, read the labels, open a star profile, choose nebulae and galaxies for a milder stretch and look up star details.

## Requirements

- A finished stack of one target. See [Stacking images](stacking_images.md).
- Siril and its star catalog, which the plate solver uses. See [Installation](../Installation.md). An image with no sky position in its header also needs the astrometry.net API Key in Settings > Processing.
- An internet connection, for the star catalogs. Without one, the app names stars from the Gaia catalog only. Gaia is a European space telescope that measured the positions and brightnesses of over a billion stars.

## Steps

1. **Target selection.** Choose the target in Image Processing. See [Window](../user_interface/manual/window.md) and [Image Processing](../user_interface/manual/image_processing.md).
2. **Stack viewing.** On the Data tab of the Frame Analysis panel, click View in the Final Stack row. When the target has stacks from more than one camera or lens, the Camera and lens selector chooses which stack to show.
3. **Plate solving.** Click the Astrometry button above the viewer. A line beside the button shows progress, and Analyze Target shows the job as running. The stack is plate solved first if it has no solution. If the line states that the stack could not be plate solved, check the plate solver in Settings > Processing. To run the step with the log visible, open the arrow beside Analyze Target, choose Astrometry and click the Analysis tab.
4. **Label reading.** Each label sits on a star and carries its most familiar name. A circle marks a named star. A dashed circle marks a detected star with no catalog name. A cross marks a catalog star that was not detected. A light-green outline with a name marks a galaxy or nebula seen in the image, and a dashed outline marks a galaxy group such as Stephan's Quintet. Larger objects are named first, and hovering a name shows the kind and size. The line beside the button gives the count of each kind.
5. **Star profile.** Click a label to open the star profile. The profile has the star name at the top and shows the shape of the star in the image.
6. **Nebulae and galaxies.** After plate solving, the next stack or Post Process Target gives a bright nebula or galaxy a milder stretch, so its center does not turn white. When the target is not a nebula or galaxy, such as a star cluster, the largest nebula or galaxy seen on the stack gets that stretch.
7. **Star details.** Click the label of a bright star. The app opens the star in the Astronomy Manager. The star summary card shows the name, the Catalog type, RA / Dec, Mag and the targets that contain the star. These are catalog values. The values that the app measures itself are labeled apart, such as the Spectrum chip. RA / Dec are the sky coordinates of the star. Mag is the catalog magnitude, a brightness scale on which a smaller value is brighter. The Locate in Planetarium button centers the Planetarium on the star.

## Result

The image carries the names of the stars in it. After plate solving, the Data tab shows the Plate Scale and Rotation of the stack. The plate scale is the size of one pixel on the sky, and the rotation is the tilt of the image. A catalog star marked with a cross is usually too faint to detect. The app stores only the stars it detected, so a cross has no star record.

The same plate solution lets later steps find each star again. See [Measuring a variable star](measuring_a_variable_star.md).

## Summary

- Plate solving gives each pixel of the stack a sky position.
- Labels mark detected stars, named stars, catalog stars that were not detected, and the galaxies and nebulae seen in the image.
- The Astronomy Manager shows the details of a labeled star.

## Sections

- [Astrometry pipeline](../pipelines/astrometry.md)
- [Image Viewer](../user_interface/manual/image_viewer.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Astronomy Manager](../user_interface/manual/astronomy_manager.md)
- [Star identification notebook](../notebooks/astrometrics/user_guide/03_star_identification.ipynb)
- [Using the libraries: plate solving](../api/using_the_libraries.md#plate-solving)
- [Glossary](../Glossary.md)
