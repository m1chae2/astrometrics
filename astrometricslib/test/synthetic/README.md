# Synthetic truth-known frames

These generators build artificial images where the right answer is known in advance. A test can run a measurement on a generated frame and compare the result with the truth that went in. They give a test a fixed target, so a bug fix can prove that it recovers the truth within a stated tolerance.

Terms are defined in the [glossary](../../../documentation/Glossary.md). This document also defines each term the first time it appears.

All code is in this folder. Import from the package:

```python
from astrometricslib.test.synthetic import (
    SyntheticStar,
    make_photometry_frame,
    make_spectral_frame,
)
```

## Conventions shared by all generators

- **Array shape.** Images have shape `(ny, nx)`. The first index is the row (y). The second is the column (x), as in NumPy.
- **Pixel coordinates.** The center of pixel `(row j, column i)` is at `(x, y) = (i, j)`. The pixel covers `i - 0.5` to `i + 0.5` in x. The same holds in y.
- **Units.** Fluxes and levels are in ADU (analog-to-digital units, the counts a camera reports). Positions and widths are in pixels.
- **Pixel integration.** A star or trail is a Gaussian. Each pixel holds the exact integral of the Gaussian over the pixel area, found with the error function. A pixel does not hold a point sample at its center. The total of a noise-free star therefore equals its `flux_adu`. Both generators take this integral from `pixel_fractions` in `_pixel_math.py`, so they agree on what a pixel holds. That module also holds `FWHM_TO_SIGMA`.
- **Noise model.** The generator first builds the clean image plus the sky. It then multiplies by the gain (electrons per ADU), draws a Poisson number for each pixel (photon counting noise: the random scatter in the count of discrete photons, whose variance equals the mean count), and divides by the gain. Last, it adds Gaussian read noise. The result is clipped at the saturation level. Read noise can make faint pixels slightly negative.
- **Seed convention.** Every generator takes an integer `seed` and builds one `numpy.random.default_rng(seed)`. The Poisson draw comes first and the read-noise draw second. The same arguments and seed always return the same array. A different seed returns different noise.
- **Noise-free option.** `add_noise=False` skips the Poisson and read-noise steps. Use it to test a measurement's bias without noise in the way.
- **Return type.** Images are `float64` arrays.

## Photometry: `photometry_frame.py`

`SyntheticStar(x, y, flux_adu, fwhm_px=3.0)` describes one star. `flux_adu` is the total integrated flux. `fwhm_px` is the full width at half maximum, converted to a Gaussian standard deviation with `sigma = fwhm / (2 sqrt(2 ln 2))`.

| Function | What it produces |
| --- | --- |
| `render_stars(stars, shape)` | A clean, sky-free image of the stars. |
| `make_photometry_frame(stars, shape, sky_adu, read_noise_adu, gain_e_per_adu, seed, saturation_adu, add_noise)` | One noisy frame: stars, flat sky, Poisson noise, read noise, clipping. |
| `make_photometry_fits(path, stars, *, date_obs, exptime_s, extra_header, **frame_kwargs)` | The same frame written to a FITS file with `DATE-OBS`, `EXPTIME`, and any extra cards. Returns the array it wrote. |
| `make_drifted_sequence(stars, n_frames, drift_px_per_frame, rotation_deg_per_frame, flux_scale, **frame_kwargs)` | A list of frames in which the field drifts, rotates, and changes brightness. |
| `drifted_stars(stars, frame_index, ...)` | The true star positions in one frame of that sequence. |
| `drifted_frame_solves(paths, shape, drift_px_per_frame, rotation_deg_per_frame, scale_change_per_frame)` | The exact plate solution (a solved header) of every frame of such a sequence, for `VariabilityAnalyzer.process`. |
| `measure_reference_stars(path, reference_positions, mapping, saturation_threshold_adu, noise)` | Measures stars given by their pixels in the reference frame in one frame, as a photometry worker does (see `frame_worker.py`). |
| `star_flux_multipliers(n_stars, frame_index, flux_scale)` | The flux multiplier of each star in one frame. |

### Sequence convention

Frame `k` starts at frame 0 (the input stars) and applies these rules:

1. **Rotation.** The field rotates about the frame center `((nx - 1) / 2, (ny - 1) / 2)` by `k * rotation_deg_per_frame`. With x to the right and y increasing with the row number, a positive angle turns +x toward +y.
2. **Drift.** The field then shifts by `k * (dx, dy)`, where `(dx, dy) = drift_px_per_frame`. `dx` moves stars along columns. `dy` moves them along rows.
3. **Flux.** Each star's `flux_adu` is multiplied by a factor that depends on `flux_scale`:
   - `None`: the factor is 1.
   - A callable `f(k)`: every star gets `f(k)`. Use it for an airmass trend.
   - A dict `{star_index: f}`: the star at `star_index` in the input list gets `f(k)`. Every other star gets 1. Use it for a dip or a sinusoid on chosen stars.
4. **Noise.** Frame `k` uses the seed `seed + k`, so the frames have independent noise and the whole sequence repeats for a given `seed`.

## Spectroscopy: `spectral_frame.py`

`make_spectral_frame(...)` returns a `SyntheticSpectralFrame`. The frame holds three parts. The first is a bright zero-order star (the plain, undispersed image of the star that a slitless grating also records). The second is a tilted trail of light running away from it (the dispersed spectrum). The third is Gaussian absorption lines (dips in the trail) at chosen wavelengths.

The result has these fields:

| Field | Meaning |
| --- | --- |
| `image` | The frame, shape `(ny, nx)`, in ADU. |
| `zero_order_xy` | The zero-order position `(x, y)` in pixels. |
| `angle_deg` | The tilt of the trail. |
| `dispersion_a_per_px` | Å per pixel of column offset. |
| `trace_sigma_px` | Standard deviation of the trail cross-profile, in pixels. |
| `line_wavelengths_a` | Wavelength of each injected line, in Å. |
| `line_columns_px` | The column where each line is centered. |
| `trace_sigma_by_wavelength` | The `(wavelength, sigma)` entries the trail width was built from, or `None`. |

`trace_center_y(x)` returns the true row of the trail center at column `x`. `trace_sigma_at(wavelength_angstrom)` returns the true trail width at a wavelength.

### Geometry and convention

The generator matches `SpectrumExtractor` for horizontal dispersion.

- The trail runs from the zero order toward larger x. Wavelength grows with x.
- The trail center is at `y = y0 - tan(angle_deg) * (x - x0)`. The extractor uses the same rule (`slope = -tan(angle_deg)`). A positive angle moves the trail toward smaller row numbers as x grows.
- The offset `d` of a sample from the zero order is the column offset `x - x0`, not the distance along the tilted line. The extractor's `sample_distances_px` records the distance along the trail, so for a tilted trail it is larger than this column offset by a factor of `1 / cos(angle_deg)`.
- There is no trail at or left of the zero order. The trail ends at `x0 + trail_length_px`.
- The cross-profile is a Gaussian along each column, with standard deviation `trace_sigma_px`. The flux summed down one column outside any line equals `continuum_adu`.
- Each line is a Gaussian dip with a full width at half maximum of 3 pixels. `fractional_depth` is the fraction of the light removed at the line center. A line that falls between two columns shares its depth between them, so the deepest column can be slightly shallower than the requested depth.
- By default the width is the same at every column. Pass `trace_sigma_by_wavelength=((4200.0, 1.6), (8000.0, 3.0))` to make it depend on wavelength. Each pair is `(wavelength_angstrom, sigma_px)`. The generator interpolates between the pairs in a straight line and holds the first or last width outside them. A test can use this to model a spectrum whose red end is out of focus (a chromatic defocus). The zero order keeps `trace_sigma_px`.
- The zero order is a round Gaussian with the same standard deviation as the trail and a total flux of `zero_order_flux_adu`.
- The gain is fixed at 1 electron per ADU. The frame clips at 65535 ADU.

### Wavelength model

The generator uses a straight line: `wavelength = d * dispersion_a_per_px`, so a line at wavelength `w` is centered on column `x0 + w / dispersion_a_per_px`.

The real instrument follows the grating equation, `wavelength = spacing * sin(arctan(x_mm / L))`. Here `x_mm` is the offset on the sensor, `L` is the distance from the grating to the sensor, and `spacing` is the distance between grating lines. See `pipelines/spectroscopy/pre_processing/optics_physics.py`. A test that needs the real relation must compute its own line columns from the instrument parameters and not use `line_columns_px`. The straight-line model is a good approximation only near the zero order.

## Gaia XP spectra: `gaia_xp_spectra.py`

These helpers test the comparison of a calibrated spectrum with the star's Gaia DR3 XP spectrum (the low-resolution spectrum measured by the European Space Agency's Gaia satellite, third data release). They build both spectra from one Pickles template (a reference spectrum from the Pickles library of stellar spectra), so the true tilt and shift between them are known. They are not re-exported by the package; import them from the module.

| Name | What it produces |
| --- | --- |
| `make_xp_spectrum(spectral_type, relative_error)` | The template blurred to Gaia's resolution, sampled every 20 Å from 3360 to 10200 Å, as `(wavelength_angstrom, flux, flux_error)`. |
| `make_calibrated_spectrum(spectral_type, tilt_percent_per_1000_angstrom, shift_angstrom, noise_fraction, seed)` | The template blurred to the instrument's line spread and sampled every 11.2 Å (one pixel of the instrument). It is multiplied by a straight-line tilt factor, `1 + (tilt_percent_per_1000_angstrom / 100) * (wavelength - 5500 Å) / 1000 Å`, which is 1 at 5500 Å. Its features are shifted redward (toward longer wavelengths) by `shift_angstrom`, and optional noise is added. NaN outside 4200 to 8000 Å. |
| `FakeGaiaXpDriver(spectra)` | A `GaiaXpDriver` that serves the given spectra by source id and records the ids asked for. |

## Variability field: `variability_field.py`

`make_variability_field(...)` returns a `SyntheticVariabilityField`: the raw light curves of a field of stars, with the answer for each. It does not render pixels. A test can pass its stars to `VariabilityAnalyzer` (normalize, detrend, that is, remove slow trends shared by all stars, and flag) and compare the result with the truth.

| Field | Meaning |
| --- | --- |
| `stars` | `StellarObject` list, each with a raw `light_curve` `TimeSeries` with columns `flux` (ADU per second), `flux_err`, `airmass` (how much atmosphere the light passed through, 1 straight overhead) and `time`. |
| `true_magnitudes` | The true instrumental magnitude of each star: `-2.5 log10(flux)`, a magnitude on the camera's own uncalibrated scale, with no magnitude zero point (the offset that ties it to a catalog scale). |
| `is_variable` | `True` for each star with an injected signal. |
| `injected` | One `InjectedVariable` per signal: kind, amplitude in magnitudes, period in frames. |

- **Brightness.** The true magnitudes are evenly spaced over `magnitude_span` (default 6) magnitudes.
- **Noise per point.** Photon noise plus a fixed background variance, as the CCD equation (the standard noise budget for a camera measurement) gives it. That value is written to `flux_err`. A systematic term (`systematic_fraction`, default 0.3% of the flux) is added to the flux and not to `flux_err`, so bright stars scatter above their stated errors. `outlier_fraction` makes a share of points scatter `outlier_scale` times more.
- **Common to all stars.** Extinction that rises with airmass, and a transparency change in each frame. Normalization removes both.
- **Variables.** `variable_fraction` (default 5%) of the stars get a sinusoid (two thirds) or an eclipsing dip (one third). Amplitudes are log-uniform (uniform in their logarithm, so each factor of ten is equally likely) over `amplitude_range_mag` (default 0.01 to 0.3 mag) and do not depend on brightness. A sinusoid's amplitude is its semi-amplitude. An eclipse's amplitude is its depth. Periods are log-uniform from 4 frames to the length of the run.
- **Seed.** One `numpy.random.default_rng(seed)` drives every draw, so the same arguments give the same field.

## Test stand-ins: `sky_map.py` and `fake_simbad.py`

Two helpers give tests the pieces most of them build. They are not re-exported by the package; import them from the module.

| Name | What it gives |
| --- | --- |
| `tan_sky_map(center_ra_deg, center_dec_deg, reference_pixel, degrees_per_pixel=None, cd=None)` | A sky map (World Coordinate System, WCS: the map from pixel to right ascension and declination) with a gnomonic (TAN) projection and no distortion terms. `reference_pixel` counts from 1, as `CRPIX` does. With `degrees_per_pixel` the map has north up and east to the left; `cd` gives a full 2 by 2 matrix instead. `wcs.to_header()` gives the header cards. |
| `FakeSimbad(region=..., objects=..., tap=..., failure=None)` | A `SimbadDriver` (the library's client for SIMBAD, the online database of named sky objects). Each answer is a fixed value or a function of the question; by default a region or table question gets an empty table and a name gets `None`. It records each question in `region_calls`, `object_calls` and `tap_calls`, and `call_count` counts them. Setting `failure` makes every question raise that error, as when the service cannot be reached. |

A test that checks distortion terms, a mirrored image or a turned field builds its own map, because those settings are what it tests. A test that fakes astroquery's own `Simbad` class, one layer lower, keeps its own stand-in.

## Point-sampled stars: `point_stars.py`

`add_gaussian_star(image, x, y, peak, sigma_px)` adds one round Gaussian star to an image in place. Each pixel gets the Gaussian's value at the pixel center (a point sample, not the pixel integral the generators above use), so it matches tests that drew stars with `np.exp` over the whole image. It draws only the square within `STAMP_HALF_WIDTH_SIGMAS` (8) widths of the center. Beyond that the Gaussian is about 1e-14 of its peak, so a float32 image comes out the same as one drawn over every pixel, at a small part of the cost. Import it from the module; the package does not re-export it.

## Extending the generators

- Add new frame types as a new module here and export the names in `__init__.py`.
- Keep the conventions above. Document any new quantity with its units.
- Give each generator an `add_noise` switch and a `seed`.
- Add a test to `test_synthetic_generators.py` that recovers the injected truth.

## Tests

The variability field is tested through the photometry pipeline's own tests (`pipelines/photometry/test/test_variability_injection.py`). `test_synthetic_generators.py` checks flux conservation, sub-pixel centroid shifts, the drift rule, line depth and column, the extractor's tilt sign, and seed repeatability. `test_wavelength_dependent_trace.py` checks the `trace_sigma_by_wavelength` option of the spectral generator: leaving it out changes nothing, a constant table gives the same image as the plain width, and the trail width measured at a column follows the table. `test_stand_ins.py` checks that `tan_sky_map` puts its reference pixel at the given sky position, that `FakeSimbad` gives its answers, records each question and raises a set failure, and that `add_gaussian_star` gives the same float32 image as a star drawn over every pixel, also at the image edge. Run them all with:

```bash
.venv/bin/pytest astrometricslib/test/synthetic -q
```

For exact behavior, read the code.
