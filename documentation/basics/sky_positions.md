# Sky positions

To identify a star in an image, the software must know where on the sky the image points. This page explains sky coordinates, star catalogs, measured and catalog positions, plate solving and the uses of a solved image.

## Coordinates

Positions on the sky are given as two angles.

- Right ascension (RA) is the angle around the sky, measured eastward along the celestial equator from the March equinox point. This is the point where the Sun crosses the celestial equator each March. It runs from 0° to 360° and is often written in hours, minutes and seconds. The full circle is 24 hours, so 1 hour is 15°.
- Declination (Dec) is the angle north or south of the celestial equator, which is the Earth's equator projected onto the sky. It is written in degrees. The north celestial pole is at +90°.

Because the stars are so far away, their coordinates change only slowly. The coordinates of an object are therefore the same from any place on Earth.

Learn more: [*Astronomy 2e*, 2.1 The Sky Above](https://openstax.org/books/astronomy-2e/pages/2-1-the-sky-above) and [*Astronomy 2e*, 4.1 Earth and Sky](https://openstax.org/books/astronomy-2e/pages/4-1-earth-and-sky).

## Star catalogs

A star catalog is a list of stars with their positions, brightness and names. Examples are Gaia, a European Space Agency survey that measured the positions of more than a billion stars very precisely, and SIMBAD, a database that holds the common names and types of objects. A catalog allows a star in an image to be identified. The software checks the position of each star against Gaia and takes its name from SIMBAD.

## Measured and catalog positions

The software keeps two positions for a star. The measured position is where the software found the star in the image, through the plate solution. The catalog position is what Gaia or SIMBAD lists. They differ a little, because of measurement error and because stars move. Proper motion is the slow drift of a star across the sky, in arcseconds per year. A catalog gives a position for one date, so the software moves it to the date of the image before it compares the two. The distance between them is a quality check on the match, and the catalog position is never used as a measurement.

Learn more: [*Astronomy 2e*, 17.4 Using Spectra to Measure Stellar Radius, Composition, and Motion](https://openstax.org/books/astronomy-2e/pages/17-4-using-spectra-to-measure-stellar-radius-composition-and-motion).

## Plate solving

The mount reports roughly where the telescope points, but not precisely enough to name each star. Plate solving finds the exact pointing from the image itself:

1. The software finds the stars in the image.
2. It compares the pattern of the stars, meaning their distances and angles to each other, with the pattern in a catalog.
3. When a match is found, the position, rotation and scale of the image are known.

The result is the plate solution, a mapping from every pixel position to a position on the sky. It is also called a World Coordinate System (WCS).

## Uses

Once an image is solved, each star in it can be matched to a catalog entry. This provides its name and position. The matched stars are the input to brightness measurement and spectroscopy. Solving also confirms that the telescope pointed at the intended target.

## Summary

- Sky positions are given as right ascension and declination.
- A star catalog lists the positions, brightness and names of stars.
- The measured position and the catalog position of a star are kept apart and compared at one date.
- Plate solving matches the star pattern of an image to a catalog and gives a mapping from pixels to sky positions.
- A solved image lets each star be matched to a catalog entry.

## Sections

- [Astrometry](../pipelines/astrometry.md)
- [Images and calibration](images_and_calibration.md)
- [Brightness and variable stars](brightness.md)
- [Glossary](../Glossary.md)
