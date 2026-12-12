# Glossary

This glossary defines the terms used on the documentation site, in alphabetical order within each topic.

## Frames and calibration

| Term | Definition |
| --- | --- |
| Bias frame | A closed-shutter exposure as short as possible. It records the offset the electronics add to every pixel. See [Images and calibration](basics/images_and_calibration.md). |
| Camera profile | The stored facts about one camera model's sensor, each with a note on its source. |
| Dark frame | A closed-shutter exposure matching the light frames in length and temperature. It records heat signal in the sensor. See [Images and calibration](basics/images_and_calibration.md). |
| Filter | A colored glass that passes one band of wavelengths. A luminance filter passes all visible light. |
| FITS / FITS header | The standard astronomy image file format. The header holds named entries, such as exposure time, before the pixel data. |
| Flat frame | An exposure of an evenly lit surface. It records dimming by the optics, dust and pixel differences. See [Images and calibration](basics/images_and_calibration.md). |
| Frame | One exposure from the camera, stored as one file. See [Images and calibration](basics/images_and_calibration.md). |
| Light frame | A frame of the sky target, as opposed to a calibration frame. |
| Luminance frame | A light frame taken through a luminance filter. |
| Master frame | The average of many calibration frames of one kind, with less noise than any single frame. |
| Pixel scale | The sky covered by one pixel, in arcseconds per pixel. |
| Saturation | A pixel at its largest value, so that its true brightness is unknown. |
| Session | The frames of one target from one continuous run with the same setup. See [Stored data](introduction/stored_data.md). |
| Target | One object in the sky, with its frames, stacks and results. See [Stored data](introduction/stored_data.md). |

## Stacking

| Term | Definition |
| --- | --- |
| Registration | Aligning images so that the same star falls on the same pixel in each. |
| Rejection (pixel) | Discarding pixel values that disagree with the rest of a stack. |
| Sigma clipping | A rejection method that discards values far from the center, measured in standard deviations. |
| SNR (signal-to-noise ratio) | The signal divided by its noise. Higher means a cleaner measurement. |
| Stack | The combined image of many frames. |
| Stacking | Aligning and averaging many frames into one image. See [Stacking](pipelines/stacking.md). |
| Stretch | A brightness curve applied for display that lifts faint detail. |

## Plate solving

| Term | Definition |
| --- | --- |
| Arcsecond | An angle of 1/3600 of a degree. |
| Astrometry | Measuring the positions of objects on the sky. See [Astrometry](pipelines/astrometry.md). |
| Declination (Dec) | The angle north or south of the celestial equator, from −90° to +90°. See [Sky positions](basics/sky_positions.md). |
| Gaia | A European space telescope whose star catalog identifies the stars in an image. |
| Plate solution | The mapping from pixel positions to sky positions. |
| Plate solving | Finding where an image points by matching its star patterns to a catalog. See [Sky positions](basics/sky_positions.md). |
| Proper motion | The slow drift of a star across the sky, in arcseconds per year. |
| Right ascension (RA) | The angle eastward around the celestial equator, from 0° to 360° or 24 hours. See [Sky positions](basics/sky_positions.md). |
| WCS (World Coordinate System) | The FITS header entries that store a plate solution. |

## Photometry

| Term | Definition |
| --- | --- |
| Airmass | The amount of atmosphere the light crossed, relative to looking straight up. |
| Alignment star | A star used to line frames up with each other. |
| Aperture photometry | Measuring brightness by summing the pixels inside a circle on the star and subtracting the sky. |
| Comparison star | A steady star in the same field that a measurement is compared against. See [Brightness](basics/brightness.md). |
| Differential photometry | Measuring a star's brightness relative to other stars in the same image. |
| FWHM (full width at half maximum) | The width of a star's image at half its peak brightness. Smaller means sharper. |
| Instrumental magnitude | A magnitude from the camera's own counts, with no zero point applied. |
| Light curve | A star's brightness plotted against time. See [Brightness](basics/brightness.md). |
| Magnitude | A logarithmic brightness scale on which lower is brighter. See [Brightness](basics/brightness.md). |
| Photometric band | A fixed range of wavelengths that a standard filter passes, such as V. |
| Point source | A star-like dot in an image. |
| Standard star | A star with a well-known spectrum, used to calibrate a measured spectrum. |
| Zero point (magnitude) | The offset that converts instrumental magnitudes to catalog magnitudes. |

## Spectroscopy

| Term | Definition |
| --- | --- |
| Absorption line | A narrow dark dip in a spectrum at a wavelength set by one kind of atom. See [Spectra](basics/spectra.md). |
| Dispersion | Spreading light by wavelength into a spectrum. The dispersion angle is the direction of that spread on the sensor. |
| Emission line | A narrow bright peak in a spectrum at a wavelength set by one kind of atom. |
| First order | The brightest spread-out copy of a star's light beside the zero order. It is the measured spectrum. |
| Slitless spectroscopy | Spectroscopy without a slit, so that every star in the field makes its own spectrum. |
| Spectrum | The amount of light of a star at each wavelength. See [Spectra](basics/spectra.md). |
| Spectrum trail | The spread-out spectrum of a star in a slitless frame. |
| Star Analyzer 200 | A transmission grating with 200 lines per millimeter. |
| Transmission grating | A clear plate of fine parallel lines that spreads each star's light into a spectrum. See [Spectra](basics/spectra.md). |
| Wavelength zero point | The shift of the whole wavelength scale of a spectrum. |
| Zero order | The undispersed point image of a star. |

## Asteroids

| Term | Definition |
| --- | --- |
| ADES | The Astrometry Data Exchange Standard, the report format of the Minor Planet Center. |
| Asteroid detection | The pipeline that finds moving objects in a sequence of unstacked frames. See [Asteroid detection](pipelines/asteroid_detection.md). |
| Ephemeris | A table of the predicted positions of a solar-system object at given times. |
| Moving object | A solar-system body that shifts against the stars from frame to frame. See [Moving objects](basics/moving_objects.md). |
| MPC (Minor Planet Center) | The international clearing house for position reports of asteroids and comets. |
| Streak | A line drawn in a frame by a satellite, meteor or other fast mover. |

## Equipment and the app

| Term | Definition |
| --- | --- |
| Astronomy Manager | The view that shows the brightness history and spectrum of each star. |
| Autoguiding | Correction of mount tracking errors with a continuously imaged guide star. |
| Command Console | The view that runs Python commands and scripts. |
| Dither | A small deliberate pointing shift between exposures that spreads fixed sensor defects across the sky. |
| Image Processing | The view that checks frames, stacks them and runs star analysis. |
| Image Viewer | The view that displays the finished image of a target. |
| Meridian flip | The mount turn-over needed when a tracked target crosses the local meridian. |
| Observation Manager | The view that stores observation packages and tracks the observing session. |
| Observation package | The plan for one target, independent of any night. |
| Observatory Manager | The view that sets up and monitors the equipment. |
| Observing session | The planned, ordered list of observation packages for one night. |
| Planetarium | The view that shows the sky from the observing site and sends the telescope to objects. |
| Quality check | A pass or fail test that a pipeline runs on its own result. See [Quality checks](introduction/judging_quality.md). |
| Status Header | The bar at the top of the app that shows the state of the equipment and jobs. |

## Related pages

- [Overview](introduction/overview.md)
- [Stored data](introduction/stored_data.md)
- [Quality checks](introduction/judging_quality.md)
