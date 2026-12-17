# Brightness and variable stars

The brightness of a star can change over time, and measuring that change reveals what the star is doing. This page explains magnitudes, measuring brightness in an image, comparison stars, air and time, error bars, light curves, variable stars and exoplanet transits.

## Magnitudes

Astronomers measure brightness on the magnitude scale. The scale runs backward: a brighter star has a smaller number. A star of magnitude 1 is brighter than a star of magnitude 6. A difference of 5 magnitudes is a factor of 100 in brightness. The faintest stars visible to the unaided eye are near magnitude 6. The scale is anchored to the bright star Vega, which has a magnitude close to 0.

A catalog magnitude is the value that a catalog lists for a star, in its own band. The software also measures an instrumental magnitude from the light that it collects itself. It depends on the camera and the exposure, so it is not tied to the catalog scale and the two are not mixed.

A magnitude is measured through a filter. The filter passes one range of colors, called a band. The V band, for example, covers green and yellow light. The difference between a star's magnitudes in the blue B band and the V band is its B−V color. A hot, blue star has a small or negative B−V, and a cool, red star has a large one.

Learn more: [*Astronomy 2e*, 17.1 The Brightness of Stars](https://openstax.org/books/astronomy-2e/pages/17-1-the-brightness-of-stars) and [*Astronomy 2e*, 17.2 Colors of Stars](https://openstax.org/books/astronomy-2e/pages/17-2-colors-of-stars).

## Measuring brightness in an image

Photometry is the measurement of brightness. For each star the software adds up the light in the pixels that belong to the star. It then subtracts the light of the sky background around the star. The total depends on the camera and the exposure, so on its own it gives only a relative brightness.

## Comparison stars

The brightness of a star in an image also changes with thin cloud, haze and the height of the star above the horizon. These effects change all stars in the field by the same fraction. The software therefore divides each star by a group of comparison stars, which are steady stars in the same field. Only a real change in the star remains.

## Air and time

A star near the horizon shines through more air than a star overhead. The airmass is the amount of air the light crosses, which is 1 straight overhead and larger toward the horizon. The software records it for every measurement. Times are given as BJD_TDB, the barycentric Julian date, a continuous count of days. It corrects each time to the center of the solar system, because the motion of Earth changes how long the light takes to reach the telescope, by up to about 8 minutes over the year.

Learn more: [*Astronomy 2e*, 1.5 Consequences of Light Travel Time](https://openstax.org/books/astronomy-2e/pages/1-5-consequences-of-light-travel-time) and [*Astronomy 2e*, 8.3 Earth’s Atmosphere](https://openstax.org/books/astronomy-2e/pages/8-3-earths-atmosphere).

## Error bars and chance of noise

Every measurement has noise, so each value comes with an error bar. The error bar here is one standard deviation (1σ), the typical size of the scatter from noise. About 68% of repeated measurements fall within one error bar of the true value. It covers the noise in the measurement and leaves out errors that are the same in every measurement. A depth or a reddening cannot be below zero, so these are given as a range that holds 68% of the likelihood and need not be symmetric.

A test asks whether a result could be noise. The chance of noise (the p-value) is how often noise alone would give a result at least this strong. A small value is evidence of a real change. A field has hundreds of stars, so a few constant stars show a small chance by luck. The software therefore also gives a false-discovery value (the q-value), which allows for the number of stars tested. A star is flagged only when this value is small as well.

Learn more: [*Introductory Statistics 2e*, 6.2 Using the Normal Distribution](https://openstax.org/books/introductory-statistics-2e/pages/6-2-using-the-normal-distribution) and [*Introductory Statistics 2e*, 9.1 Null and Alternative Hypotheses](https://openstax.org/books/introductory-statistics-2e/pages/9-1-null-and-alternative-hypotheses).

## Light curves

A light curve is a graph of the brightness of one star over time. A flat light curve means a steady star.

## Variable stars

A variable star changes in brightness. Some stars pulsate, swelling and shrinking. In others, two stars orbit each other and take turns hiding the light of the other. Light curves reveal the period and the size of the change.

Learn more: [*Astronomy 2e*, 19.3 Variable Stars: One Key to Cosmic Distances](https://openstax.org/books/astronomy-2e/pages/19-3-variable-stars-one-key-to-cosmic-distances).

## Exoplanet transits

An exoplanet is a planet that orbits another star. When the planet passes in front of its star, it blocks a small part of the light. The light curve shows a shallow, flat-bottomed dip that repeats with each orbit. The dip is often only about 1% deep, so careful comparison with steady stars is needed.

Learn more: [*Astronomy 2e*, 21.4 Planets beyond the Solar System: Search and Discovery](https://openstax.org/books/astronomy-2e/pages/21-4-planets-beyond-the-solar-system-search-and-discovery).

## Summary

- Magnitude is a backward scale, and a difference of 5 magnitudes is a factor of 100 in brightness.
- Photometry adds up the light of a star and subtracts the sky background.
- Comparison stars cancel effects such as thin cloud, so only real changes remain.
- Every value has an error bar, and a flagged change must also survive a correction for the number of stars tested.
- A light curve shows brightness over time and reveals variable stars and exoplanet transits.

## Sections

- [Photometry](../pipelines/photometry.md)
- [Sky positions](sky_positions.md)
- [Spectra](spectra.md)
- [Glossary](../Glossary.md)
