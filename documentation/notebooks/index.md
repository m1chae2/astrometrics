# Notebook tutorials

These tutorials are Jupyter notebooks that call the two Python libraries directly. They cover targets and images, stacking, plate solving, photometry, spectroscopy, observation planning and telescope control. Each notebook lives in `documentation/notebooks/`. Open it in VS Code or JupyterLab to run it, or choose a card below to read it here. This page explains the notebooks of the Astrometrics library and of the Wayfinding library.

---

## Astrometrics library tutorials

::::{grid} 1 2 2 2
:gutter: 3

:::{grid-item-card} Targets and images
:link: /notebooks/astrometrics/user_guide/01_targets_and_images
:link-type: doc

This notebook shows how to register the M 13 sample frames as a target and how to read the target, its frames, its stacks, the default observatory configuration, the FITS headers and the calibration matches.
:::

:::{grid-item-card} Stacking
:link: /notebooks/astrometrics/user_guide/02_stacking
:link-type: doc

This notebook shows how to stack the M 13 Luminance frames into one image, then how to read the stack output, the preview image, the frames set aside and the comparison with the previous stack.
:::

:::{grid-item-card} Star identification
:link: /notebooks/astrometrics/user_guide/03_star_identification
:link-type: doc

This notebook shows how to plate solve a stacked image of M 13, then how to read the detected stars and the star database.
:::

:::{grid-item-card} Variable star light curve
:link: /notebooks/astrometrics/user_guide/04_variable_star_light_curve
:link-type: doc

This notebook shows how to measure the brightness of the stars in M 13 across many frames, how to list candidate variable stars, how to plot the light curve of one star and how to draw the target dashboard.
:::

:::{grid-item-card} Spectrum
:link: /notebooks/astrometrics/user_guide/05_spectrum
:link-type: doc

This notebook shows how to select a stack taken through the Star Analyzer 200 grating, how to extract spectra from it and how to read the spectral type found for each star.
:::

:::{grid-item-card} Full run on M 13
:link: /notebooks/astrometrics/user_guide/06_full_run_m13
:link-type: doc

This notebook shows how the sample images of M 13 pass through stacking, plate solving, photometry and spectroscopy, and how a dashboard draws the results.
:::

:::{grid-item-card} Pipeline validation
:link: /notebooks/astrometrics/user_guide/07_pipeline_validation
:link-type: doc

This notebook asks whether the spectroscopy pipeline gives back the spectrum that went in: it makes pictures from physical equations, runs the pipeline on them and compares the results.
:::

::::

---

## Wayfinding library tutorials

::::{grid} 1 2 2 2
:gutter: 3

:::{grid-item-card} Night planning
:link: /notebooks/wayfinding/planning/night_planning
:link-type: doc

This notebook shows how to check how high a target stands in the sky tonight and how to divide a large target into the panels of a mosaic.
:::

:::{grid-item-card} Telescope control
:link: /notebooks/wayfinding/control/telescope_control
:link-type: doc

This notebook shows how to read the state of the mount and how to copy frames from the observatory computer.
:::

::::

---

## Summary

- The Astrometrics library notebooks take the M 13 sample data through stacking, plate solving, photometry and spectroscopy.
- The pipeline validation notebook judges the spectroscopy pipeline on made-up pictures whose content is known.
- The Wayfinding library notebooks cover night planning and telescope control.
- Each notebook runs in VS Code or JupyterLab.

## Sections

- [Using the libraries](../api/using_the_libraries.md)
- [Installation](../Installation.md)
- [Glossary](../Glossary.md)

```{toctree}
:maxdepth: 2
:hidden:

/notebooks/astrometrics/user_guide/01_targets_and_images
/notebooks/astrometrics/user_guide/02_stacking
/notebooks/astrometrics/user_guide/03_star_identification
/notebooks/astrometrics/user_guide/04_variable_star_light_curve
/notebooks/astrometrics/user_guide/05_spectrum
/notebooks/astrometrics/user_guide/06_full_run_m13
/notebooks/astrometrics/user_guide/07_pipeline_validation
/notebooks/wayfinding/planning/night_planning
/notebooks/wayfinding/control/telescope_control
```
