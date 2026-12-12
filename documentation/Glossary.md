# Glossary

This glossary defines the terms used on the documentation site, in alphabetical order within each topic.

## Frames and calibration

| Term | Definition |
| --- | --- |
| Bias frame | A closed-shutter exposure as short as the camera allows. It records the offset the camera electronics add to every pixel. |
| Camera profile | The stored facts about one camera model's sensor (clipping level, gain, read noise, quantum efficiency), each with a note saying where it came from. |
| Dark frame | A closed-shutter exposure with the same length and temperature as the light frames. It records dark current (signal made by heat in the sensor) and hot pixels. |
| Filter | A colored glass placed in front of the sensor that passes only one band of wavelengths. A luminance filter passes all visible light. |
| FITS / FITS header | The standard file format for astronomical images. The header is a block of named text entries (exposure time, filter, plate solution) stored before the pixel data. |
| Flat frame | An exposure of an evenly lit surface. It records how much each part of the image is dimmed by the optics, dust, and pixel-to-pixel differences. |
| Frame | One exposure from the camera, stored as one file. A light frame is a frame of the sky. Bias, dark, and flat frames are calibration frames. |
| Light frame | A frame of the sky target itself, as opposed to a calibration frame (bias, dark, or flat). |
| Luminance frame | A light frame taken through a luminance (clear) filter, which passes all visible light. |
| Master frame | The average of many calibration frames of one kind (a master bias, master dark, or master flat), which has much less noise than any single frame. |
| Pixel scale | How much sky one pixel covers, in arcseconds per pixel. It follows from the pixel size and the telescope's focal length. |
| Saturation | A pixel that reached its largest value. Its true brightness is unknown. |
| Session | The frames of one target from one continuous run with the same setup. |
| Target | One object in the sky, together with its frames, stacks and results. |

## Stacking

| Term | Definition |
| --- | --- |
| Registration | Aligning images so that the same star falls on the same pixel in each one. |
| Rejection (pixel) | Discarding pixel values that disagree with the rest of a stack. |
| Sigma clipping | A rejection method that discards values more than a set number of standard deviations from the center. |
| SNR (signal-to-noise ratio) | The signal divided by its noise. Higher means a cleaner measurement. |
| Stack | The combined image of many frames. |
| Stacking | Aligning and averaging many frames into one image, which raises the signal-to-noise ratio and removes one-off artifacts. |
| Stretch | A brightness curve applied to an image for display that lifts faint detail. Stacked data are linear and look almost black on screen until stretched. |

## Plate solving

| Term | Definition |
| --- | --- |
| Arcsecond | An angle of 1/3600 of a degree. Star positions and star widths on the sky are usually given in arcseconds. |
| Astrometry | Measuring the positions of objects on the sky. Here it means finding the sky position of every pixel in an image. |
| Declination (Dec) | The angle of a position north or south of the celestial equator, from −90° at the south celestial pole to +90° at the north. |
| Gaia | A European space telescope that measured positions, motions and brightnesses for over a billion stars. Its catalog identifies the stars in an image. |
| Plate solution | The mapping from pixel positions to sky positions. |
| Plate solving | Finding where an image points on the sky by matching its star patterns to a catalog. The result is a plate solution. |
| Proper motion | The slow drift of a star across the sky, in arcseconds (or milliarcseconds) per year. |
| Right ascension (RA) | The angle around the sky, measured eastward from a fixed reference point on the celestial equator, from 0° to 360°. It is often written in hours (24 h = 360°). |
| WCS (World Coordinate System) | The set of FITS header entries that store a plate solution. |

## Photometry

| Term | Definition |
| --- | --- |
| Airmass | How much atmosphere the light passed through, relative to looking straight up. It is 1.0 overhead and about 2 at 30° above the horizon. |
| Alignment star | A star used to line frames up with each other. |
| Aperture photometry | Measuring a star's brightness by adding up the pixel values inside a circle on the star and subtracting the sky. |
| Comparison star | A steady star in the same field that a photometry measurement is compared against. |
| Differential photometry | Measuring a star's brightness relative to other stars in the same image, so that changes in the sky affect both and cancel. |
| FWHM (full width at half maximum) | The width of a star's image measured at half its peak brightness. Smaller means sharper. |
| Instrumental magnitude | A magnitude computed from the camera's own counts, with no zero point applied. It compares stars in one field but does not give catalog brightness. |
| Light curve | A star's brightness plotted against time. |
| Magnitude | A backwards, logarithmic brightness scale. Lower is brighter, and 5 magnitudes is a factor of 100 in brightness. |
| Photometric band | A fixed range of wavelengths that a standard filter passes, such as V. A magnitude is always measured in a named band. |
| Point source | A star-like dot in an image. |
| Standard star | A star with a well-known spectrum, used to calibrate a measured spectrum. |
| Zero point (magnitude) | The offset that converts instrumental magnitudes to catalog magnitudes. |

## Spectroscopy

| Term | Definition |
| --- | --- |
| Absorption line | A narrow dark dip in a spectrum at a wavelength set by one kind of atom. Cool gas in front of a hot source absorbs light at these wavelengths. |
| Dispersion | Spreading light out by wavelength into a spectrum. The dispersion angle is the direction of that spread on the sensor. |
| Emission line | A narrow bright peak in a spectrum at a wavelength set by one kind of atom. Hot, thin gas emits light at these wavelengths. |
| First order | The brightest spread-out copy of a star's light beside the zero order. It is the spectrum that is measured. |
| Slitless spectroscopy | Spectroscopy without a slit, so that every star in the field makes its own spectrum. |
| Spectrum | The amount of light of a star at each wavelength. |
| Spectrum trail | The spread-out spectrum of a star in a slitless frame. |
| Star Analyzer 200 | A transmission grating with 200 lines per millimeter. |
| Transmission grating | A clear plate ruled with many fine parallel lines, placed in front of the camera, that spreads each star's light into a short spectrum. |
| Wavelength zero point | The shift of the whole wavelength scale of a spectrum. |
| Zero order | The undispersed point image of a star. |

## Asteroids

| Term | Definition |
| --- | --- |
| ADES | The Astrometry Data Exchange Standard, the report format of the Minor Planet Center. |
| Asteroid detection | The pipeline that finds moving objects in a sequence of unstacked frames. |
| Ephemeris | A table of where a solar-system object is predicted to be at given times. |
| Moving object | A solar-system body, such as an asteroid or comet, that shifts against the stars from frame to frame. |
| MPC (Minor Planet Center) | The international clearing house that collects position reports of asteroids and comets. |
| Streak | A line drawn in a frame by a satellite, meteor or other fast mover. |

## Equipment and the app

| Term | Definition |
| --- | --- |
| Astronomy Manager | The view that shows the brightness history and spectrum of each star. |
| Autoguiding | Correction of mount tracking errors with a continuously imaged guide star. |
| Command Console | The view that runs Python commands and scripts. |
| Dither | A deliberate small pointing shift between exposures that spreads fixed sensor defects across the sky. |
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
