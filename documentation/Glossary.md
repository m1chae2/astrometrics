# Glossary

*Version 2.0 · 2026-12-12 · Status: current*

These are the terms used in the introduction and the user pages, in alphabetical order within each topic.

## Frames and calibration

| Term | Definition |
| --- | --- |
| Bias frame | A closed-shutter exposure as short as the camera allows. It records the offset the camera electronics add to every pixel. |
| Camera profile | The stored facts about one camera model's sensor (clipping level, gain, read noise, quantum efficiency), each with a note saying where it came from. |
| Dark frame | A closed-shutter exposure with the same length and temperature as the light frames. It records dark current (signal made by heat in the sensor) and hot pixels. |
| Filter | A colored glass placed in front of the sensor that passes only one band of wavelengths. A luminance filter passes all visible light. |
| FITS / FITS header | The standard file format for astronomical images. The header is a block of named text entries (exposure time, filter, sky solution) stored before the pixel data. |
| Flat frame | An exposure of an evenly lit surface. It records how much each part of the image is dimmed by the optics, dust, and pixel-to-pixel differences. |
| Frame | One exposure from the camera, stored as one file. A light frame is a frame of the sky. Bias, dark, and flat frames are calibration frames. |
| Light frame | An exposure of the sky target itself, as opposed to a calibration frame (bias, dark, or flat). |
| Luminance frame | A light frame taken through a luminance (clear) filter, which passes all visible light. |
| Master frame | The average of many calibration frames of one kind (a master bias, master dark, or master flat), which has much less noise than any single frame. |
| Pixel scale | How much sky one pixel covers, in arcseconds per pixel. It follows from the pixel size and the telescope's focal length. |
| Saturation | A pixel that reached its largest value. Its true brightness is unknown. |

## Stacking

| Term | Definition |
| --- | --- |
| Registration | Aligning images so that the same star falls on the same pixel in each one. |
| Rejection (pixel) / sigma clipping / Winsorized | Pixel rejection throws out values that disagree with the rest of a stack. Sigma clipping rejects values more than a set number of standard deviations from the center. |
| SNR (signal-to-noise ratio) | The signal divided by its noise. Higher means a cleaner measurement. |
| Stacking | Aligning and averaging many exposures into one image, which raises the signal-to-noise ratio and removes one-off artifacts. |
| Stretch | A brightness curve applied to an image for display that lifts faint detail. Stacked data are linear and look almost black on screen until stretched. |

## Plate solving

| Term | Definition |
| --- | --- |
| Arcsecond | An angle of 1/3600 of a degree. Star positions and star widths on the sky are usually given in arcseconds. |
| Astrometry | Measuring the positions of objects on the sky. Here it means finding the sky position of every pixel in an image. |
| Declination / Right Ascension | The sky's latitude and longitude. Declination (Dec, $\delta$) runs from −90° at the south celestial pole to +90° at the north. Right Ascension (RA, $\alpha$) runs around the sky from 0° to 360°, often written in hours (24 h = 360°). |
| Gaia / Gaia XP | Gaia is a European space telescope that measured positions, motions and brightnesses for over a billion stars. Gaia XP are its low-resolution spectra. |
| Observation target | One field of sky and everything the app holds for it: raw frames, calibration masters, stacks, the sky solution, stars and moving objects. |
| Plate solving | Finding exactly where an image points on the sky by matching its star patterns to a catalog. The result is a WCS. |
| Proper motion | The slow drift of a star across the sky, in arcseconds (or milliarcseconds) per year. |
| WCS (World Coordinate System) | The set of FITS header entries that convert a pixel position into a sky position, and back. |

## Photometry

| Term | Definition |
| --- | --- |
| Airmass | How much atmosphere the light passed through, relative to looking straight up. It is 1.0 overhead and about 2 at 30° above the horizon. |
| Aperture photometry | Measuring a star's brightness by adding up the pixel values inside a circle on the star and subtracting the sky. |
| Differential photometry | Measuring a star's brightness relative to other stars in the same image, so that changes in the sky affect both and cancel. |
| FWHM (full width at half maximum) | The width of a star's image measured at half its peak brightness. Smaller means sharper. |
| Instrumental magnitude | A magnitude computed from the camera's own counts, with no zero point applied. It compares stars in one field but does not give catalog brightness. |
| Light curve | A star's brightness plotted against time. |
| Magnitude | A backwards, logarithmic brightness scale. Lower is brighter, and 5 magnitudes is a factor of 100 in brightness. It is always measured in a named photometric band, such as V. |
| Photometric band | A fixed range of wavelengths that a standard filter passes. A magnitude is always measured in a named band, such as V. |
| Reference star | A star used as a reference. Alignment stars line frames up with each other. Comparison stars are the steady stars that a photometry measurement is compared against. A standard star calibrates a spectrum. |
| Zero point (magnitude / wavelength) | The magnitude zero point converts instrumental magnitudes to catalog magnitudes. The wavelength zero point is the shift of a spectrum's whole wavelength scale. |

## Spectroscopy

| Term | Definition |
| --- | --- |
| Absorption line / emission line | A narrow dark dip (absorption) or bright peak (emission) in a spectrum at a wavelength set by one kind of atom. Cool gas in front of a hot source absorbs; hot thin gas emits. |
| Dispersion | Spreading light out by wavelength into a spectrum. The dispersion angle is the direction of that spread on the sensor. |
| Slitless spectroscopy / zero order / first order | Spectroscopy without a slit, so that every star in the field makes its own spectrum. The zero order is the undispersed point image of a star. The first order is the brightest spread-out copy of the star's light beside it, which is the spectrum that is measured. |
| Spectrum trail | The band of light that a star's first-order spectrum makes on the image. |
| Transmission grating | A clear plate ruled with many fine parallel lines, placed in front of the camera, that spreads each star's light into a short spectrum. The Star Analyser 200 used here is one. |

## Asteroids

| Term | Definition |
| --- | --- |
| Asteroid detection | The pipeline that finds moving objects in a sequence of unstacked frames. |
| Ephemeris | A table of where a solar-system object is predicted to be at given times. |
| Moving object | A solar-system body, such as an asteroid or comet, that shifts against the stars from frame to frame. The asteroid detection pipeline finds moving objects. |
| MPC (Minor Planet Center) | The international clearing house that collects position reports of asteroids and comets. It defines the classic fixed-width and the ADES report formats. |
| SkyBoT | An online service that lists which known asteroids and comets lie in a given patch of sky at a given time. |

## Equipment and the app

| Term | Definition |
| --- | --- |
| Astronomy Manager | The app view for targets, stars and their measurements. |
| Autoguiding | Correction of mount tracking errors with a continuously imaged guide star. |
| Command Console | The app window for running Python scripts against the library. |
| Dither | A deliberate small pointing shift between exposures that spreads fixed sensor defects across the sky. |
| Image Processing | The app view for ingesting, stacking and measuring frames. |
| Image Viewer | The panel that shows frames and stacks. |
| Meridian flip | The mount turn-over needed when a tracked target crosses the local meridian. |
| Observation Manager | The app view for planning targets, packages and the night's queue. |
| Observation package | A reusable imaging request for one target, written independent of any night. |
| Observation session | The stored record of one observing night, with its planned queue, telemetry and faults. |
| Observatory Manager | The app view for equipment, the Calibration Library and Camera Profiles. |
| Planetarium | The app view that shows targets and stack pictures on the sky. |
| Quality check | A measurement that describes one processing run or one frame and, where a limit exists, whether the result passes it. See [Quality checks](introduction/judging_quality.md). |
| Status Header | The bar at the top of the app that shows the state of the equipment and jobs. |
| Tuned parameter | A setting of a calculation whose value was chosen from data or by design. The [parameters page](developers/parameters.md) lists each one with its status. |
