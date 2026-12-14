# Glossary

This glossary defines the terms used on more than one page of the site. Each entry links to the page that explains the term. A kind of sky object links to the section of the free textbook *Astronomy 2e* that explains it.

## Frames and calibration

| Term | Definition |
| --- | --- |
| Bias frame | A shortest-possible closed-shutter exposure that records the offset of the electronics. See [Calibration frames](basics/images_and_calibration.md#calibration-frames). |
| Binning | Joining neighboring pixels into one. See [Calibration frames](basics/images_and_calibration.md#calibration-frames). |
| Camera profile | The stored facts about the sensor of one camera model. |
| Dark frame | A closed-shutter exposure that records the heat signal of the sensor. See [Calibration frames](basics/images_and_calibration.md#calibration-frames). |
| Filter | A colored glass that passes one band of wavelengths; a luminance filter passes all visible light. |
| FITS | The standard astronomy image file, with a header of named entries before the pixel data. |
| Flat frame | An exposure of an evenly lit surface that records dimming by the optics and dust. See [Calibration frames](basics/images_and_calibration.md#calibration-frames). |
| Frame | One exposure from the camera, stored as one file. See [Frames](basics/images_and_calibration.md#frames). |
| Gain | How much the camera amplifies the signal. See [Calibration frames](basics/images_and_calibration.md#calibration-frames). |
| Light frame | A frame of the sky target, as opposed to a calibration frame. |
| Master frame | The average of many calibration frames of one kind. See [Calibration frames](basics/images_and_calibration.md#calibration-frames). |
| Offset | A small constant value the camera adds to every pixel so that noise is not cut off at zero. See [Calibration frames](basics/images_and_calibration.md#calibration-frames). |
| Session | The frames of one target from one continuous run with the same setup. See [Sessions](introduction/stored_data.md#sessions). |
| Target | One object in the sky, with its frames, stacks and results. See [Target](introduction/stored_data.md#target). |

## Stacking

| Term | Definition |
| --- | --- |
| Rejection (pixel) | Discarding pixel values that disagree with the rest of a stack. See [Stacking](pipelines/stacking.md). |
| Stack | The combined image of many frames. See [Combining frames](basics/images_and_calibration.md#combining-frames). |
| Stacking | Aligning and averaging many frames into one image. See [Stacking](pipelines/stacking.md). |
| Stretch | A brightness curve applied for display that lifts faint detail. See [Stacking](pipelines/stacking.md). |

## Plate solving

| Term | Definition |
| --- | --- |
| Arcsecond | An angle of 1/3600 of a degree. See [Coordinates](basics/sky_positions.md#coordinates). |
| Astrometry | Measuring the positions of objects on the sky. See [Astrometry](pipelines/astrometry.md). |
| Declination (Dec) | The angle north or south of the celestial equator. See [Coordinates](basics/sky_positions.md#coordinates). |
| Gaia | A European space telescope whose star catalog identifies the stars in an image. See [Star catalogs](basics/sky_positions.md#star-catalogs). |
| Plate solution | The mapping from pixel positions to sky positions. See [Plate solving](basics/sky_positions.md#plate-solving). |
| Plate solving | Finding where an image points by matching its star patterns to a catalog. See [Plate solving](basics/sky_positions.md#plate-solving). |
| Right ascension (RA) | The angle measured eastward along the celestial equator from the March equinox point. See [Coordinates](basics/sky_positions.md#coordinates). |
| SIMBAD | An online database of the names and types of objects in the sky. See [Star catalogs](basics/sky_positions.md#star-catalogs). |
| WCS (World Coordinate System) | The FITS header entries that store a plate solution. See [Plate solving](basics/sky_positions.md#plate-solving). |

## Photometry

| Term | Definition |
| --- | --- |
| B−V color | The B magnitude minus the V magnitude of a star, a measure of its color and temperature. See [Magnitudes](basics/brightness.md#magnitudes). |
| Comparison star | A steady star in the same field that a measurement is compared against. See [Comparison stars](basics/brightness.md#comparison-stars). |
| Light curve | A star's brightness plotted against time. See [Light curves](basics/brightness.md#light-curves). |
| Magnitude | A brightness scale on which lower numbers are brighter. See [Magnitudes](basics/brightness.md#magnitudes). |
| Point source | A star-like spot of light in an image. See [Moving objects](basics/moving_objects.md). |

## Spectroscopy

| Term | Definition |
| --- | --- |
| Absorption and emission lines | Narrow dark dips and bright peaks in a spectrum, at wavelengths set by kinds of atoms. See [Absorption lines](basics/spectra.md#absorption-lines). |
| Grating | A clear plate of fine parallel lines that spreads each star's light into a spectrum. See [Grating](basics/spectra.md#grating). |
| Spectrum | The amount of light of a star at each wavelength. See [Spectrum](basics/spectra.md#spectrum). |
| Spectrum trail | The spread-out spectrum of a star in a frame taken through the grating. See [Spectroscopy](pipelines/spectroscopy.md). |
| Star Analyzer 200 | A grating with 200 lines per millimeter. See [Grating](basics/spectra.md#grating). |

## Asteroids

| Term | Definition |
| --- | --- |
| Asteroid detection | The pipeline that finds moving objects in a sequence of frames. See [Asteroid detection](pipelines/asteroid_detection.md). |
| Moving object | A solar-system body that shifts against the stars from frame to frame. See [Moving objects](basics/moving_objects.md). |
| Streak | A line drawn in a frame by a satellite, meteor or other fast mover. See [Similar features](basics/moving_objects.md#similar-features). |

## Sky objects

| Term | Definition |
| --- | --- |
| Double star | Two stars that appear close together in the sky. Most are binary stars, which orbit each other. Learn more: [*Astronomy 2e*, 18.2 Measuring Stellar Masses](https://openstax.org/books/astronomy-2e/pages/18-2-measuring-stellar-masses). |
| Galaxy | A huge system of stars, gas and dust held together by gravity, such as M 81. Learn more: [*Astronomy 2e*, 26.2 Types of Galaxies](https://openstax.org/books/astronomy-2e/pages/26-2-types-of-galaxies). |
| Globular cluster | A dense ball of ten thousand to a million very old stars in the outer part of a galaxy, such as M 13. Learn more: [*Astronomy 2e*, 22.2 Star Clusters](https://openstax.org/books/astronomy-2e/pages/22-2-star-clusters). |
| Nebula | A cloud of gas and dust in space. A glowing nebula shines because hot young stars heat its gas. Learn more: [*Astronomy 2e*, 20.2 Interstellar Gas](https://openstax.org/books/astronomy-2e/pages/20-2-interstellar-gas). |
| Open cluster | A loose group of a few dozen to a thousand or more stars that formed together, much younger than a globular cluster. Learn more: [*Astronomy 2e*, 22.2 Star Clusters](https://openstax.org/books/astronomy-2e/pages/22-2-star-clusters). |
| Planetary nebula | A shell of gas thrown off by a dying star like the Sun, such as M 27 and M 57. It has nothing to do with planets. Learn more: [*Astronomy 2e*, 22.4 Further Evolution of Stars](https://openstax.org/books/astronomy-2e/pages/22-4-further-evolution-of-stars). |

## Observing and the app

| Term | Definition |
| --- | --- |
| Observation package | The plan for one target, independent of any night. See [Planning](observatory/planning_control_review.md#planning). |
| Observing session | The planned, ordered list of observation packages for one night. See [Planning](observatory/planning_control_review.md#planning). |
| Quality check | A pass or fail test that a pipeline runs on its own result. See [Quality checks](introduction/judging_quality.md). |
| View | One screen of the desktop app, such as Image Processing or the Observatory Manager. See [Window and views](user_interface/manual/window.md). |

## Sections

- [Overview](introduction/overview.md)
- [Stored data](introduction/stored_data.md)
- [Quality checks](introduction/judging_quality.md)
