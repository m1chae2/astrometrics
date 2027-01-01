# Glossary

This glossary defines the terms used on more than one page of the site. Each entry links to the page that explains the term. A kind of sky object, and a term that a free OpenStax textbook teaches, links to the section of the textbook that explains it.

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
| Night | The time from one noon to the next, so frames taken before and after midnight belong together. See [Nights](introduction/stored_data.md#nights). |
| Offset | A small constant value the camera adds to every pixel so that noise is not cut off at zero. See [Calibration frames](basics/images_and_calibration.md#calibration-frames). |
| Target | One object in the sky, with its frames, stacks and results. See [Target](introduction/stored_data.md#target). |
| Vignetting | The dimming of a picture toward its corners, caused by the telescope. A flat frame records it. See [Photometry](pipelines/photometry.md). |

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
| Airmass | How much air the light of a star crosses: 1 straight overhead, larger toward the horizon. See [Air and time](basics/brightness.md#air-and-time). Learn more: [*Astronomy 2e*, 8.3 Earth’s Atmosphere](https://openstax.org/books/astronomy-2e/pages/8-3-earths-atmosphere). |
| Barycentric time (BJD_TDB) | A time given as a continuous count of days (the Julian date) and corrected to the center of the solar system, so that the motion of Earth does not shift the timing. See [Air and time](basics/brightness.md#air-and-time). Learn more: [*Astronomy 2e*, 1.5 Consequences of Light Travel Time](https://openstax.org/books/astronomy-2e/pages/1-5-consequences-of-light-travel-time). |
| B−V color | The B magnitude minus the V magnitude of a star, a measure of its color and temperature. See [Magnitudes](basics/brightness.md#magnitudes). |
| Comparison star | A steady star in the same field that a measurement is compared against. See [Comparison stars](basics/brightness.md#comparison-stars). |
| Light curve | A star's brightness plotted against time. See [Light curves](basics/brightness.md#light-curves). |
| Magnitude | A brightness scale on which lower numbers are brighter. See [Magnitudes](basics/brightness.md#magnitudes). |
| Point source | A star-like spot of light in an image. See [Moving objects](basics/moving_objects.md). |

## Spectroscopy

| Term | Definition |
| --- | --- |
| Absorption and emission lines | Narrow dark dips and bright peaks in a spectrum, at wavelengths set by kinds of atoms. See [Absorption lines](basics/spectra.md#absorption-lines). |
| Class probability | How likely it is, from 0% to 100%, that the class letter of a measured spectral type is right. It was checked against catalog types, so a higher value means the letter is right more often. See [Star classes](basics/spectra.md#star-classes). |
| Continuum | The smooth part of a spectrum that the star would show without its lines. A line depth is measured against it. See [Absorption lines](basics/spectra.md#absorption-lines). Learn more: [*Astronomy 2e*, 5.3 Spectroscopy in Astronomy](https://openstax.org/books/astronomy-2e/pages/5-3-spectroscopy-in-astronomy). |
| Equivalent width | The width, in Å, of a fully dark band that would remove the same light as a line. It does not depend on the blur of the instrument. See [Absorption lines](basics/spectra.md#absorption-lines). |
| Grating | A clear plate of fine parallel lines that spreads each star's light into a spectrum. See [Grating](basics/spectra.md#grating). |
| Instrument response | The smooth tilt that the grating, optics, air and sensor put on every spectrum. It is measured on many stars of known type and divided out, then adjusted for each night's stack. See [Spectroscopy](pipelines/spectroscopy.md). |
| Reddening | The extra B−V color that dust between a star and the telescope gives the star, because dust absorbs blue light more than red. See [Dust reddening](basics/spectra.md#dust-reddening). Learn more: [*Astronomy 2e*, 20.3 Cosmic Dust](https://openstax.org/books/astronomy-2e/pages/20-3-cosmic-dust). |
| Redshift | The change in wavelength of a line divided by its wavelength at rest. A source moving away from us shows a positive redshift. See [Redshift and velocity](basics/spectra.md#redshift-and-velocity). Learn more: [*Astronomy 2e*, 5.6 The Doppler Effect](https://openstax.org/books/astronomy-2e/pages/5-6-the-doppler-effect). |
| Spectral type range | The earliest and latest spectral types of the span that probably holds the true type of a star. A narrow range means one type fits well. See [Star classes](basics/spectra.md#star-classes). |
| Spectrum | The amount of light of a star at each wavelength. See [Spectrum](basics/spectra.md#spectrum). |
| Spectrum trail | The spread-out spectrum of a star in a frame taken through the grating. See [Spectroscopy](pipelines/spectroscopy.md). |
| Star Analyzer 200 | A grating with 200 lines per millimeter. See [Grating](basics/spectra.md#grating). |
| Titanium oxide band | A broad dark band that the molecule titanium oxide makes in the red light of the coolest stars, mostly class M. See [Spectroscopy](pipelines/spectroscopy.md). Learn more: [*Astronomy 2e*, 17.3 The Spectra of Stars (and Brown Dwarfs)](https://openstax.org/books/astronomy-2e/pages/17-3-the-spectra-of-stars-and-brown-dwarfs). |
| Template | A reference spectrum of a star of known type, to which a measured spectrum is compared. See [Spectroscopy](pipelines/spectroscopy.md). |
| Wavelength zero point | A constant shift of every wavelength of one spectrum, caused by an error in the position of the zero order. The pipeline measures it from the lines of the spectrum. See [Spectroscopy](pipelines/spectroscopy.md). |
| Zero order | The point image of a star that the grating does not bend, beside its spectrum trail. Wavelengths are counted from it. See [Grating](basics/spectra.md#grating). Learn more: [*University Physics Volume 3*, 4.4 Diffraction Gratings](https://openstax.org/books/university-physics-volume-3/pages/4-4-diffraction-gratings). |

## Asteroids

| Term | Definition |
| --- | --- |
| Asteroid detection | The pipeline that finds moving objects in a sequence of frames. See [Asteroid detection](pipelines/asteroid_detection.md). |
| Moving object | A solar-system body that shifts against the stars from frame to frame. See [Moving objects](basics/moving_objects.md). |
| Streak | A line drawn in a frame by a satellite, meteor or other fast mover. See [Similar features](basics/moving_objects.md#similar-features). |

## Measurements and statistics

| Term | Definition |
| --- | --- |
| Catalog value | A value that a star catalog lists, such as a catalog magnitude, position or spectral type. The app stores it apart from measured values. See [Star](introduction/stored_data.md#star). |
| Chance of noise (false-alarm probability) | How often noise alone would give a result at least as strong as the one found. It is a p-value. A small chance is evidence of a real signal. See [Error bars and chance of noise](basics/brightness.md#error-bars-and-chance-of-noise). Learn more: [*Introductory Statistics 2e*, 9.1 Null and Alternative Hypotheses](https://openstax.org/books/introductory-statistics-2e/pages/9-1-null-and-alternative-hypotheses). |
| Error bar | The size of the scatter that noise adds to a measurement, written as one standard deviation (1σ). About 68% of repeated measurements fall within one error bar of the true value. See [Error bars and chance of noise](basics/brightness.md#error-bars-and-chance-of-noise). Learn more: [*Introductory Statistics 2e*, 6.2 Using the Normal Distribution](https://openstax.org/books/introductory-statistics-2e/pages/6-2-using-the-normal-distribution). |
| False-discovery value (q-value) | The p-value corrected for the number of stars or searches tested together. It is the share of false detections among all the results accepted at that level. Learn more: [*Introductory Statistics 2e*, 9.2 Outcomes and the Type I and Type II Errors](https://openstax.org/books/introductory-statistics-2e/pages/9-2-outcomes-and-the-type-i-and-type-ii-errors). |
| Measured value | A value that the app measured from the user's frames, such as a measured position, a light curve or a spectral type. See [Star](introduction/stored_data.md#star). |
| Median absolute deviation (MAD) | A measure of spread that outliers hardly change: the median of the distances of the values from their median. Multiplied by 1.4826, it equals the standard deviation of a normal distribution. |
| p-value | The chance that noise alone gives a result at least as strong as the one found. Learn more: [*Introductory Statistics 2e*, 9.1 Null and Alternative Hypotheses](https://openstax.org/books/introductory-statistics-2e/pages/9-1-null-and-alternative-hypotheses). |
| Proper motion | The slow drift of a star across the sky, in arcseconds per year. See [Measured and catalog positions](basics/sky_positions.md#measured-and-catalog-positions). Learn more: [*Astronomy 2e*, 17.4 Using Spectra to Measure Stellar Radius, Composition, and Motion](https://openstax.org/books/astronomy-2e/pages/17-4-using-spectra-to-measure-stellar-radius-composition-and-motion). |
| Sigma clipping | Discarding values that lie more than a set number of standard deviations from the middle, then repeating on what is left. Learn more: [*Introductory Statistics 2e*, 12.6 Outliers](https://openstax.org/books/introductory-statistics-2e/pages/12-6-outliers). |
| Signal-to-noise ratio | The strength of a signal divided by the size of its noise. A high ratio means a clean measurement. |
| Significance | A value divided by its error bar, written in σ. A line depth of 5σ is five error bars deep. Learn more: [*Introductory Statistics 2e*, 6.1 The Standard Normal Distribution](https://openstax.org/books/introductory-statistics-2e/pages/6-1-the-standard-normal-distribution). |
| Stetson J | An index of variability that compares each pair of measurements close in time. It is near 0 for a constant star and above 0 for a star that changes smoothly. See [Photometry](pipelines/photometry.md). |

## Sky objects

| Term | Definition |
| --- | --- |
| Double star | Two stars that appear close together in the sky. Most are binary stars, which orbit each other. Learn more: [*Astronomy 2e*, 18.2 Measuring Stellar Masses](https://openstax.org/books/astronomy-2e/pages/18-2-measuring-stellar-masses). |
| Galaxy | A huge system of stars, gas and dust held together by gravity, such as M 81. Learn more: [*Astronomy 2e*, 26.2 Types of Galaxies](https://openstax.org/books/astronomy-2e/pages/26-2-types-of-galaxies). |
| Globular cluster | A dense ball of ten thousand to a million very old stars in the outer part of a galaxy, such as M 13. Learn more: [*Astronomy 2e*, 22.2 Star Clusters](https://openstax.org/books/astronomy-2e/pages/22-2-star-clusters). |
| Nebula | A cloud of gas and dust in space. A glowing nebula shines because hot young stars heat its gas. Learn more: [*Astronomy 2e*, 20.2 Interstellar Gas](https://openstax.org/books/astronomy-2e/pages/20-2-interstellar-gas). |
| Open cluster | A loose group of a few dozen to a thousand or more stars that formed together, much younger than a globular cluster. Learn more: [*Astronomy 2e*, 22.2 Star Clusters](https://openstax.org/books/astronomy-2e/pages/22-2-star-clusters). |
| Planetary nebula | A shell of gas thrown off by a dying star like the Sun, such as M 27 and M 57. It has nothing to do with planets. Learn more: [*Astronomy 2e*, 22.4 Further Evolution of Stars](https://openstax.org/books/astronomy-2e/pages/22-4-further-evolution-of-stars). |
| Supernova remnant | The gas thrown out by an exploded star, such as M 1. Learn more: [*Astronomy 2e*, 23.3 Supernova Observations](https://openstax.org/books/astronomy-2e/pages/23-3-supernova-observations). |

## Observing and the app

| Term | Definition |
| --- | --- |
| Observation | One target, planned and photographed in one night. A target can have more than one in a night. See [Planning](observatory/planning_control_review.md#planning). |
| Observation schedule | The ordered list of observations for one night. See [Planning](observatory/planning_control_review.md#planning). |
| Position angle | The direction an object points on the sky, in degrees from north toward east. An object that points north has 0 degrees, and one that points east has 90. |
| Quality check | A pass or fail test that a pipeline runs on its own result. See [Quality checks](introduction/judging_quality.md). |
| View | One screen of the desktop app, such as Image Processing or the Observatory Manager. See [Window and views](user_interface/manual/window.md). |

## Sections

- [Overview](introduction/overview.md)
- [Stored data](introduction/stored_data.md)
- [Quality checks](introduction/judging_quality.md)
