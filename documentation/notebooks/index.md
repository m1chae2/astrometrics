# Notebook tutorials

*Generated from the notebooks at each documentation build.*

These tutorials are Jupyter notebooks that call the two Python libraries
directly. They cover image processing, catalog queries, photometry,
spectroscopy, asteroid detection, observation planning and telescope control.

Each notebook lives in `documentation/notebooks/`. Open it in VS Code or
JupyterLab to run it, or choose a card below to read it here.

---

## Astrometrics Library Tutorials

::::{grid} 1 2 2 2
:gutter: 3

:::{grid-item-card} Targets and images
:link: /notebooks/astrometrics/user_guide/01_targets_and_images
:link-type: doc

This notebook registers the M 13 sample frames as a target, then reads the target, its frames, its stack and the named stars of the stack.
:::

:::{grid-item-card} Stacking
:link: /notebooks/astrometrics/user_guide/02_stacking
:link-type: doc

This notebook stacks the M 13 Luminance frames into one image, then reviews the finished stack.
:::

:::{grid-item-card} Star identification
:link: /notebooks/astrometrics/user_guide/03_star_identification
:link-type: doc

This notebook identifies the stars in a stacked image of M 13 by plate solving, then reads the identified stars from the star database. Plate solving matches the stars in an image to a star catalog, so that every pixel has a position on the sky.
:::

:::{grid-item-card} Variable star light curve
:link: /notebooks/astrometrics/user_guide/04_variable_star_light_curve
:link-type: doc

This notebook measures the brightness of the stars in M 13 across many frames, lists candidate variable stars and plots the light curve of one star. A light curve is a graph of the brightness of a star over time. A variable star is a star whose brightness changes.
:::

:::{grid-item-card} Spectrum
:link: /notebooks/astrometrics/user_guide/05_spectrum
:link-type: doc

This notebook extracts spectra from a stacked image of M 13 taken through the Star Analyzer 200 grating and lists the spectral type found for each star. A spectrum is starlight spread into its colors, and the spectral type is a letter class that describes the temperature of a star.
:::

:::{grid-item-card} Full run on M 13
:link: /notebooks/astrometrics/user_guide/06_full_run_m13
:link-type: doc

This notebook runs the sample images of M 13 through stacking, plate solving, photometry and spectroscopy, then draws a dashboard of the results. The output of each step feeds the next. Plate solving matches the star pattern of an image against a catalog to find which part of the sky the image shows.
:::

::::

---

## Wayfinding Library Tutorials

::::{grid} 1 2 2 2
:gutter: 3

:::{grid-item-card} Night planning
:link: /notebooks/wayfinding/planning/night_planning
:link-type: doc

This notebook checks how high a target stands in the sky tonight and divides a large target into the panels of a mosaic.
:::

:::{grid-item-card} Telescope control
:link: /notebooks/wayfinding/control/telescope_control
:link-type: doc

This notebook reads the state of the mount, records guiding and weather samples for one session and copies frames from the observatory computer, all through the Python interface.
:::

::::

---

```{toctree}
:maxdepth: 2
:hidden:

/notebooks/astrometrics/user_guide/01_targets_and_images
/notebooks/astrometrics/user_guide/02_stacking
/notebooks/astrometrics/user_guide/03_star_identification
/notebooks/astrometrics/user_guide/04_variable_star_light_curve
/notebooks/astrometrics/user_guide/05_spectrum
/notebooks/astrometrics/user_guide/06_full_run_m13
/notebooks/wayfinding/planning/night_planning
/notebooks/wayfinding/control/telescope_control
```
