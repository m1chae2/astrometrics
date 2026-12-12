# Identifying stars

This tutorial plate solves a stacked image and labels the stars and objects in it. Plate solving matches the stars in an image to a star catalog, which gives the sky position of every pixel.

:::{admonition} Same task elsewhere
:class: seealso

- In Python: [Using the libraries: Plate solving](../api/using_the_libraries.md#plate-solving) and the [notebook](../notebooks/astrometrics/user_guide/03_star_identification.ipynb).
- How it works: the [Astrometry pipeline](../pipelines/astrometry.md).
:::

## Requirements

- A finished stack of one target. See [Stacking images](stacking_images.md).
- A plate solver. In Settings > Processing, enter an astrometry.net API Key, or install a local solver.
- An internet connection is helpful for the most familiar star names. Without one, the app uses Gaia names.

## 1. Target selection

1. Click the mode button in the status header and choose Image Processing.
2. Click the target in the Targets list.
3. Click the Data tab in the Frame Analysis panel. In the Final Stack row, click View.

The FITS Viewer shows the stack. When the target has stacks from more than one camera or lens, a Camera and lens selector on the Data tab chooses which stack to show.

## 2. Plate solving

1. Click the Astrometry button above the viewer.
2. Wait while a line beside the button shows progress. Analyze Target shows the job as running. The stack is plate solved first if it has no solution.

If the line states that the stack could not be plate solved, check the plate solver in Settings > Processing.

To run the step with the log visible, open the arrow beside Analyze Target and choose Astrometry. Click the Analysis tab to read the log.

## 3. Reading the labels

Small labels appear on the image. Each label sits on a star and carries its most familiar name.

- A circle marks a named star.
- A dashed circle marks a detected star with no catalog name.
- A cross marks a catalog star that was not detected.

The line beside the button gives the counts of each kind.

## 4. Star profile

Click a label to open the star profile. The profile has the star name at the top and shows the shape of the star in the image.

## 5. Nebulae and galaxies

The Enhance row in the Final Stack block of the Data tab lists the nebulae and galaxies in the stack. The choice gives the selected object a gentler stretch the next time the target is post processed. Plate solving must be finished first.

## 6. Star details

1. Click the label of a bright star.
2. A message states that the star is opening in the Astronomy Manager, and the view changes.
3. Read the star summary card. It shows the name, spectral type, RA / Dec, Mag and the targets that contain the star.

RA / Dec are the star's sky coordinates. Mag is the catalog magnitude, a brightness scale on which a smaller value is brighter. The Locate in Planetarium button centers the Planetarium on the star.

## Result

The image now carries the names of the stars in it. After plate solving, the Data tab shows the Plate Scale and Rotation of the stack, which give the size of one pixel on the sky and the tilt of the image. A catalog star marked with a cross is usually too faint to detect. A dashed circle is a detected star that has no catalog name.

The same solution lets later steps find each star again. See [Measuring a variable star](measuring_a_variable_star.md).

## Related pages

- [Astrometry pipeline](../pipelines/astrometry.md)
- [Sky positions](../basics/sky_positions.md)
- [Window](../user_interface/manual/window.md)
- [Image Viewer](../user_interface/manual/image_viewer.md)
- [Image Processing](../user_interface/manual/image_processing.md)
- [Astronomy Manager](../user_interface/manual/astronomy_manager.md)
