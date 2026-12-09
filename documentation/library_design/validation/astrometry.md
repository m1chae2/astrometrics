# Astrometry Validation and Tuning

*Version 1.2 · 2026-11-28 · Status: current*

This file records how the tuned values of the astrometry pipeline were checked. The astrometry pipeline finds the stars in an image, works out where the image points on the sky (plate solving) and names the stars from the SIMBAD and Gaia DR3 catalogs. Each entry gives the library calls behind a number, so you can repeat the check on your own frames and keep or change the value. Terms are defined in the [glossary](../../Glossary.md), and the status labels in [index.md](index.md).

Two quantities appear in many entries. A *residual* is the distance left between where a plate solution puts a star and where a catalog puts it. An *RMS* (root mean square) of distances is the square root of the mean of their squares. Both are in arcseconds (1/3600 of a degree). Our frames come from a ZWO ASI 533MM Pro camera at 1.92 arcsec/pixel.

## Measured and partly measured values

### AST-01

**The solver's fit residual against an independent check with Gaia**

- **Claim:** The plate solver's own fit residual mostly measures position errors in its index files (its pre-built reference stars), not errors in the solution. Measured against Gaia DR3, the solutions were several times better than the fit residual says. One solution still carried a constant shift that no gate measured.
- **Settings it supports:**
  - The order in which the `astrometric_residual` gate picks its residual: the RMS distance of the Gaia-matched stars first, then the solver's fit residual, then the catalog match separation. This order is code, not a setting (`_residual_and_basis` in `astrometricslib/pipelines/astrometry/post_processing/record_quality.py`; changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.astrometry.post_processing.record_quality._residual_and_basis -->
  - The Gaia match itself (see [AST-02](#ast-02)). Relation: derived from this entry.
- **Status:** Partly measured. Two stacks from one camera, measured by hand with no script.
- **Data you need:** A stacked image solved by Siril, so that Siril's fit numbers and its fit residual exist. (The measurement was made on solve-field solutions, which the app no longer uses.) The image needs a `DATE-OBS` card and at least a few hundred unsaturated stars brighter than G = 16 that Gaia lists.
- **Procedure:**
  1. Solve the stack through the public API and read the solver's fit residual from the quality summary.
  2. Detect the stars and refine each center with a 2-D Gaussian fit, which is independent of the pipeline's own centroids. The detector call is public; `centroid_2dg` comes from photutils.
  3. Download the Gaia DR3 stars of the field brighter than G = 16 and move them to the image date (internal functions, not part of the public API; may change). <!-- impl: astrometricslib._internal.drivers.gaia_cone_driver.query_gaia_cone_vizier --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_field_matching.propagate_gaia_positions --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_field_matching.read_observation_time -->
  4. Match each refined center to the nearest Gaia star within 2 arcsec and compute the median offset in RA and in Dec (the constant shift) and the scatter about it.

```python
import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from photutils.centroids import centroid_2dg

from astrometricslib import Astrometrics
from astrometricslib._internal.drivers.gaia_cone_driver import query_gaia_cone_vizier
from astrometricslib.pipelines.astrometry.processing.gaia_field_matching import (
    propagate_gaia_positions,
    read_observation_time,
)

astrometrics = Astrometrics()
target = astrometrics.targets.get("NGC 2403")
stack = target.stacks[0]
answer = astrometrics.processing.astrometry.run(target, stack)
metrics = stack.quality.astrometry.astrometry_metrics
print(
    "solver fit residual",
    metrics.plate_solve_fit_residual_rms_arcsec,
    "arcsec over",
    metrics.plate_solve_matched_star_count,
    "stars",
)

wcs = answer.results["astrometry"]["wcs"]
path = stack.stacked_image
with fits.open(path, memmap=False) as hdul:
    data = np.asarray(hdul[0].data, dtype=float)
    header = hdul[0].header

stars = detect_point_sources(astrometrics.processing, data).stars
centres = []
for star in stars[:3000]:
    x = int(round(star.x - 1.0))  # 1-based to 0-based
    y = int(round(star.y - 1.0))
    box = data[y - 7 : y + 8, x - 7 : x + 8]
    if box.shape != (15, 15):
        continue
    dx, dy = centroid_2dg(box - np.median(box))
    centres.append((x - 7 + dx, y - 7 + dy))
centres = np.array(centres)

centre = wcs.pixel_to_world(data.shape[1] / 2, data.shape[0] / 2)
gaia = query_gaia_cone_vizier(centre.ra.deg, centre.dec.deg, 1.0, 16.0, 50_000, 60)
ra, dec = propagate_gaia_positions(
    gaia["ra"], gaia["dec"], gaia["pmra"], gaia["pmdec"], read_observation_time(header)
)
gaia_coords = SkyCoord(ra * u.deg, dec * u.deg)

sky = wcs.pixel_to_world(centres[:, 0], centres[:, 1])
index, separation, _ = sky.match_to_catalog_sky(gaia_coords)
close = separation.arcsec < 2.0
matched = gaia_coords[index[close]]
d_ra = (sky[close].ra - matched.ra).wrap_at(180 * u.deg).arcsec * np.cos(matched.dec.radian)
d_dec = (sky[close].dec - matched.dec).arcsec
print("constant shift RA, Dec:", np.median(d_ra), np.median(d_dec), "arcsec")
print("scatter:", np.median(np.hypot(d_ra - np.median(d_ra), d_dec - np.median(d_dec))), "arcsec")
```

  Run step 4 on the solver's solution. The run keeps the solver's fit residual and the Gaia match RMS beside it (see [AST-02](#ast-02)).

- **Acceptance criterion:** A constant shift above about a tenth of a pixel means the solution is offset as a whole.
- **What to look at:** The solver's fit residual against the scatter and the constant shift from the Gaia check, all in arcseconds. A scatter well under the fit residual means the fit residual is dominated by the index files. A constant shift above about a tenth of a pixel means the solution is offset as a whole.
- **Our result:** 2026-10-10, ASI 533MM stacks.

  | Stack | Solver fit residual | Stars in the solver's fit | Fit residual / star width |
  | --- | --- | --- | --- |
  | M 13 | 1.35 arcsec | 95 | 0.29 |
  | NGC 2403 | 0.82 arcsec | 24 | 0.11 |

  The independent Gaia check of the same solutions found a median scatter of 0.23 to 0.24 arcsec, and a constant shift of 0.60 arcsec in declination on NGC 2403. The app's old refit to Gaia later removed that shift of a solve-field solution (0.59 to 0.06 arcsec; see [AST-02](#ast-02)); Siril's solutions carry no such shift.
- **Verdict:** Not judged.
- **Limits:** Two stacks from one camera and one night of measurement. The check was done by hand and no record was saved. The Gaia check uses Gaia positions, so a systematic error in Gaia would not show.
- **To tune for your setup:** Nothing to tune directly. If your solver's fit residual is close to the Gaia scatter, your index files are better than ours and the fit residual is a fair measure. If the Gaia check shows a constant shift, compare it with the Gaia match RMS of the run (`gaia_match_rms_arcsec`; the flag `gaia_match_skipped` in the run's `astrometry_flags` says it was not measured).
- **Regenerate with:** No script; measured by hand on 2026-10-10. `astrometricslib/scripts/report_gate_limits.py` reports the spread of the stored fit residuals across the library (`python -m astrometricslib.scripts.report_gate_limits`).
- **Guarded by tests:** None.
- **Raw record:** None kept.

### AST-02

**The RMS distance of the plate solution to the Gaia stars (the Gaia match)**

- **Claim:** The plate solution of a stack sits 0.08 to 0.49 arcsec (RMS) from the Gaia DR3 stars the check matches, which is 0.018 to 0.058 of a star's width, for Siril's solutions of 11 stacks from two cameras. The same stacks, solved by solve-field, sat 0.47 to 3.99 arcsec from Gaia, and after the app's old refit of that solution to Gaia 0.16 to 0.53 arcsec (3.99 arcsec for one stack the refit refused). Siril's solution needs no refit, and the refit was removed.
- **Settings it supports:**
  - code constant `GAIA_MATCH_RADIUS_PIXELS` = 4.0 star widths in `astrometricslib/pipelines/astrometry/processing/gaia_match.py` (changing it means editing the code); it must exceed the largest solution error seen. Relation: sanity check only. The error was 0.5 arcsec at most here, so any radius from 1 star width up would give the same stars. <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_match.GAIA_MATCH_RADIUS_PIXELS -->
  - code constants `MINIMUM_MATCHED_STARS` = 40, `CLIP_SIGMAS` = 3.0 and `MAXIMUM_PASSES` = 5 in the same file. Relation: sanity check only. The matches kept ranged from 1,078 to 17,519 stars, so the minimum never limited, and the clipping and passes were not varied. `CLIP_SIGMAS` and `MAXIMUM_PASSES` are also used by the spectral star registration. <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_match.MINIMUM_MATCHED_STARS --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_match.CLIP_SIGMAS --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_match.MAXIMUM_PASSES -->
  - The order in which the `astrometric_residual` gate picks its residual, and its limit (see [AST-04](#ast-04)). Relation: derived from this entry.
- **Status:** Partly measured. 11 stacks from two cameras (ZWO ASI 533MM Pro and Nikon D5300) at about 1.92 and 2.0 arcsec per pixel, on one computer, one run each, all with a good solution.
- **Data you need:** Stacked images with a header position, a `DATE-OBS` card and Gaia stars cached for the field (the astrometry run fills the cache), plus Siril 1.4 with its Gaia catalog.
- **Procedure:**
  1. Run astrometry on each stack through the public API. The solve, the Gaia match and the gate run inside it.
  2. Read the result from the quality summary: `gaia_match_rms_arcsec`, `gaia_match_star_count`, `plate_solve_fit_residual_rms_arcsec`, `star_fwhm_px`, `plate_scale_arcsec_per_pixel` and the gate `astrometric_residual`. <!-- impl: astrometricslib.reports.AstrometryPipelineQualityMetrics -->
  3. For an independent view, repeat the Gaia check of [AST-01](#ast-01) (2-D Gaussian centers, Gaia stars brighter than G = 16 moved to the image date) and compare the constant shift and the scatter.

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
for name in ["M 13", "NGC 2403", "Alnath"]:
    target = astrometrics.targets.get(name)
    stack = target.stacks[0]
    astrometrics.processing.astrometry.run(target, stack)
    metrics = stack.quality.astrometry.astrometry_metrics
    print(name, metrics.astrometry_flags)
    print("  Gaia match RMS and stars:", metrics.gaia_match_rms_arcsec, metrics.gaia_match_star_count)
    print("  solver fit residual:", metrics.plate_solve_fit_residual_rms_arcsec)
```

- **Acceptance criterion:** Not recorded (set after the result). The check of the earlier solutions asked for a constant shift near zero, a scatter of about a tenth of a pixel and no trend across the field.
- **What to look at:** The Gaia match RMS in arcseconds and as a fraction of the star width (below the gate's limit of 0.5, [AST-04](#ast-04)), and the number of stars it rests on.
- **Our result:** 2026-11-28, on a copy of the library (the stacks read from the library, nothing written, offline so no catalog was asked, the Gaia stars read from the cache). The astrometry pipeline solved each stack with Siril and matched the detections to the cached Gaia stars. The "stored" columns come from the copy's database, from the earlier code: the RMS of the stars its refit used, and the RMS of the same stars under the solve-field solution.

  | Stack | Siril fit residual | Gaia match RMS (stars) | Star width | Fraction of the width | Stored: after the refit | Stored: solve-field |
  | --- | --- | --- | --- | --- | --- | --- |
  | M 13 | 0.19 arcsec | 0.15 arcsec (3,698) | 2.24 px | 0.035 | 0.26 arcsec | 0.66 arcsec |
  | NGC 2403 | 0.17 arcsec | 0.16 arcsec (3,668) | 3.68 px | 0.022 | 0.23 arcsec | 0.72 arcsec |
  | M 31 | 0.15 arcsec | 0.10 arcsec (6,605) | 2.01 px | 0.026 | 0.33 arcsec | 1.12 arcsec |
  | M 57 | 0.14 arcsec | 0.12 arcsec (14,127) | 3.04 px | 0.020 | 0.20 arcsec | 0.63 arcsec |
  | Alnath | 0.23 arcsec | 0.38 arcsec (1,653) | 3.46 px | 0.058 | 0.44 arcsec | 0.65 arcsec |
  | NGC 7331 | 0.16 arcsec | 0.08 arcsec (7,975) | 2.31 px | 0.018 | 0.16 arcsec | 0.47 arcsec |
  | NGC 7023 (Nikon) | 0.18 arcsec | 0.34 arcsec (7,576) | 5.09 px | 0.034 | 0.42 arcsec | 0.79 arcsec |
  | Altair | 0.22 arcsec | 0.49 arcsec (12,543) | 5.46 px | 0.045 | 3.99 arcsec | 3.99 arcsec |
  | M 45 | 0.31 arcsec | 0.27 arcsec (2,768) | 4.56 px | 0.031 | 0.30 arcsec | 2.34 arcsec |
  | M 42 | 0.31 arcsec | 0.40 arcsec (1,078) | 5.90 px | 0.036 | 0.53 arcsec | 0.88 arcsec |
  | IC 1396 (Nikon) | 0.17 arcsec | 0.32 arcsec (17,519) | 5.13 px | 0.031 | 0.41 arcsec | 0.95 arcsec |

  Siril's solution sat closer to Gaia than the stored RMS after the old refit on all 11 stacks, and none came near the gate's limit. The stored Altair solution had been refused by the refit (a solve-field solution 4 arcsec off, passing the gate at 0.34 of the star width); Siril's solution of the same stack is 0.49 arcsec off. The stored values come from earlier runs of other code on other detections, so the columns compare typical size, not star by star. All 11 gates passed.

  Earlier result (the refit, since removed). 2026-10-11, ASI 533MM stacks at 1.92 arcsec/pixel, Gaia check with stars brighter than G = 16:

  | Stack | Constant shift before refit | After refit | Scatter after refit | Stars in the refit | Solver fit residual |
  | --- | --- | --- | --- | --- | --- |
  | M 13 | 0.10 arcsec | 0.00 arcsec | 0.15 arcsec | 3,171 | 1.35 arcsec |
  | NGC 2403 | 0.59 arcsec | 0.06 arcsec | 0.14 arcsec | 431 | 0.73 arcsec |
  | Alnath (2-frame stack) | 2.75 arcsec (1.4 px) | 0.01 arcsec | 0.20 arcsec | 474 | 0.79 arcsec |

  Those were solve-field solutions, off by up to 2.7 arcsec, and the refit brought them to the Gaia stars. The AST-23 study then found that Siril's solutions are already at that level (0.24 arcsec median against Gaia on the ZWO frames), and that the refit was never applied to a Siril solution, so the refit was removed and only the measurement stayed.
- **Verdict:** Not judged.
- **Limits:** 11 stacks from two cameras, all good solves, one run each. The Gaia check uses the same cached Gaia positions as the match, so a systematic error in Gaia would not show. The match assumes the detected centroids are unbiased; saturated and blended stars are not, and the clipping removes most of them. The RMS is measured on the stars that were kept, so it is slightly smaller than the error at a position with no star. The "stored" columns come from other code and detections, so they are only a rough comparison.
- **To tune for your setup:** If your solution is off by more than about 4 star widths (the match radius), the match finds the wrong stars and the RMS is not the error; look at the solution first. If your field is crowded at your pixel scale, lower `GAIA_MATCH_RADIUS_PIXELS` so neighbors are not matched.
- **Regenerate with:** No script in the repository. The procedure above reads the same numbers from the quality summary; the 2026-11-28 table was made with a short script run on a copy.
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/processing/test_gaia_match.py` checks the match on a synthetic field with a known solution (the RMS under the true solution, a constant shift adding in quadrature, wrong matches clipped, the solution left unchanged, and too little to match giving a reason).
- **Raw record:** None kept.

### AST-04

**The residual limit of half a star width**

- **Claim:** On the saved solves, the residual was 0.14 to 0.44 of a star's width, so a limit of 0.5 does not fire on any of them. The gate now judges the Gaia match RMS of Siril's solution first: on 11 stacks it was 0.018 to 0.058 of a star's width (see [AST-02](#ast-02)), so the limit still fires on none of them, and it stays at 0.5. It is there to catch a failed solve, not to rank good ones.
- **Settings it supports:**
  - code constant `MAXIMUM_RESIDUAL_FRACTION_OF_FWHM` = 0.5 in `astrometricslib/pipelines/astrometry/post_processing/record_quality.py` (changing it means editing the code). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.astrometry.post_processing.record_quality.MAXIMUM_RESIDUAL_FRACTION_OF_FWHM -->
- **Status:** Partly measured. Set on catalog match separations. It was never tuned on the solver's fit residual or on the old Gaia refit RMS, so removing the refit leaves it where it was. The Gaia match RMS the gate now prefers was measured on 11 good solves (AST-02); no failed solve was in either sample.
- **Data you need:** A library of solved stacks with quality summaries that carry a plate scale and a star width. Include at least one known bad solve if you have one.
- **Procedure:**
  1. Run astrometry on each stack (public API).
  2. For each, divide the residual by the star width in arcseconds: residual / (`plate_scale_arcsec_per_pixel` × `star_fwhm_px`). Do this for each of the three residuals the gate can use. <!-- impl: astrometricslib.reports.AstrometryPipelineQualityMetrics -->
  3. Read the gate itself with `gate("astrometric_residual")` on the quality summary. <!-- impl: astrometricslib.reports.AstrometryQualitySummary.gate -->

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
for target in astrometrics.targets.query(include_empty=True).items:
    for stack in target.stacks:
        summary = stack.quality.astrometry
        if summary is None:
            continue
        m = summary.astrometry_metrics
        if not m.plate_scale_arcsec_per_pixel or not m.star_fwhm_px:
            continue
        width_arcsec = m.plate_scale_arcsec_per_pixel * m.star_fwhm_px
        for label, value in [
            ("Gaia match RMS", m.gaia_match_rms_arcsec),
            ("solver fit residual", m.plate_solve_fit_residual_rms_arcsec),
            ("catalogue match separation", m.catalog_match_separation_rms_arcsec),
        ]:
            if value is not None:
                print(target.id, label, round(value / width_arcsec, 3))
        gate = summary.gate("astrometric_residual")
        print("  gate:", gate.status if gate else None, gate.detail if gate else "")
```

- **Acceptance criterion:** Good solves sit well below the limit. A known bad solve sits above it.
- **What to look at:** The fraction of a star width, with no unit. Good solves should sit well below the limit; a known bad solve should sit above it.
- **Our result:** 2026-10-09, the library: the 8 saved solves whose stacked image carries a solved plate scale had catalog match separations of 0.14 to 0.44 of a star width (median 0.25). None fired.
- **Verdict:** Not judged.
- **Limits:** Eight solves, all from one camera, and all good. The numbers are catalog match separations; a fit residual is usually smaller, so the limit is more lenient for it. The limit has not been re-measured on fit residuals; on the Gaia match RMS it was checked on 11 good solves only (AST-02).
- **To tune for your setup:** Run the procedure with the Gaia match RMS on your library. If your good solves sit near 0.5, the limit is too tight for your optics; if a known bad solve sits below it, lower the limit. Re-run the procedure afterwards.
- **Regenerate with:** `astrometricslib/scripts/report_gate_limits.py` reports the spread of the stored fit residuals and catalog match separations in arcseconds, but not the fraction (`python -m astrometricslib.scripts.report_gate_limits`).
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/post_processing/test_record_quality.py` checks the gate logic.
- **Raw record:** None kept.

### AST-05

**The minimum of 20 catalog-matched stars**

- **Claim:** Solves with fewer than 20 catalog-matched stars are among those with the largest residuals, so a residual over so few stars cannot be trusted.
- **Settings it supports:**
  - code constant `MINIMUM_MATCHED_STARS` = 20 in `astrometricslib/pipelines/astrometry/post_processing/record_quality.py` (changing it means editing the code). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.astrometry.post_processing.record_quality.MINIMUM_MATCHED_STARS -->
- **Status:** Partly measured. One look at the saved solves; four solves below the limit, and no tuning of the value.
- **Data you need:** A library of solved stacks with quality summaries.
- **Procedure:**
  1. Run astrometry on each stack (public API).
  2. For each solve, read `catalog_matched_star_count` and the residual, and sort the solves by residual.
  3. See where the solves with few matches fall in that order.

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
rows = []
for target in astrometrics.targets.query(include_empty=True).items:
    for stack in target.stacks:
        summary = stack.quality.astrometry
        if summary is None:
            continue
        m = summary.astrometry_metrics
        residual = m.catalog_match_separation_rms_arcsec
        if residual is not None:
            rows.append((residual, m.catalog_matched_star_count, target.id))
for residual, matched, name in sorted(rows, reverse=True):
    print(f"{name:20s} {matched:6d} stars  {residual:.2f} arcsec")
```

- **Acceptance criterion:** If the solves below the limit cluster at the top of the residual list, the limit separates them.
- **What to look at:** The number of matched stars against the residual in arcseconds. If the solves below the limit cluster at the top of the residual list, the limit separates them.
- **Our result:** 2026-10-09, the library: of the 42 saved solves, 4 had fewer than 20 matched stars (4, 6, 11 and 19). They are among the five with the largest residuals: 5.8, 5.9, 9.0 and 7.1 arcsec.
- **Verdict:** Not judged.
- **Limits:** The residuals are catalog match separations. Four solves below the limit is a small sample, and the value 20 itself was not varied.
- **To tune for your setup:** Run the procedure. If your solves with, say, 15 matches have small residuals, lower the limit; if solves with 30 matches still scatter widely, raise it.
- **Regenerate with:** `astrometricslib/scripts/report_gate_limits.py` reports the spread of catalog-matched star counts and how many fall below 20 (`python -m astrometricslib.scripts.report_gate_limits`).
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/post_processing/test_record_quality.py` checks the gate logic.
- **Raw record:** None kept.

### AST-06

**Sizing the detection kernel from the blob width**

- **Claim:** Sizing the star finder's kernel from the blob width (the spread of all the light in a box around each bright source) gives about twice as many catalog matches, and a residual five times smaller, as sizing it from the fitted star width (FWHM).
- **Settings it supports:**
  - The choice of `measure_blob_width_from_data` over `measure_fwhm_from_data` to size the kernel in `find_unique_stars`, which `StarIdentifier.detect_stars` calls (code, in `astrometricslib/pipelines/astrometry/processing/star_detection.py`; changing it means editing the code). Relation: derived from this entry.
  - code constants `BLOB_WIDTH_BOX_RADIUS_PX` = 15 and `FWHM_MEASUREMENT_STAR_COUNT` = 15 in `astrometricslib/pipelines/astrometry/pre_processing/fwhm.py`. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.measure_blob_width_from_data --> <!-- impl: astrometricslib.pipelines.astrometry.processing.star_identifier.StarIdentifier.detect_stars --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.BLOB_WIDTH_BOX_RADIUS_PX --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.FWHM_MEASUREMENT_STAR_COUNT -->
- **Status:** Partly measured. One stack.
- **Data you need:** A monochrome stack that solves, with a few hundred stars SIMBAD or Gaia lists.
- **Procedure:**
  1. Measure the blob width and the fitted FWHM of the stack (internal functions, not part of the public API; may change). <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.measure_fwhm_from_data -->
  2. Run the star identifier twice on the stack: once as it is, and once with the blob-width measurement replaced by the FWHM (internal class, not part of the public API; may change). <!-- impl: astrometricslib.pipelines.astrometry.processing.star_identifier.StarIdentifier.process_image -->
  3. Compare the number of catalog-matched stars and the catalog match separation. <!-- impl: astrometricslib.pipelines.astrometry.processing.star_identifier.StarIdentifier.get_catalog_match_separation_rms_arcsec -->

```python
from unittest import mock

import numpy as np
from astropy.io import fits

from astrometricslib.pipelines.astrometry.pre_processing import fwhm
from astrometricslib.pipelines.astrometry.processing import star_detection
from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier

path = "/path/to/your_stack.fits"
with fits.open(path, memmap=False) as hdul:
    data = np.asarray(hdul[0].data, dtype=float)
print("blob width", fwhm.measure_blob_width_from_data(data), "px")
print("fitted FWHM", fwhm.measure_fwhm_from_data(data), "px")


def run(label):
    identifier = StarIdentifier()
    stars, wcs = identifier.process_image(path)
    matched = [star for star in stars if star.catalog_match_quality is not None]
    print(label, len(matched), "matched,", identifier.get_catalog_match_separation_rms_arcsec(), "arcsec")


run("blob width:")
with mock.patch.object(star_detection, "measure_blob_width_from_data", fwhm.measure_fwhm_from_data):
    run("fitted FWHM:")
```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The number of catalog-matched stars (more is better) and the catalog match separation in arcseconds (smaller is better).
- **Our result:** The Bubble Nebula stack (2026-10-02, ASI 533MM): blob width 4.9 px against a fitted FWHM of 2.5 px. Kernel from the blob width: 335 catalog matches and a 1.04 arcsec residual. Kernel from the fitted FWHM: 181 matches and 5.0 arcsec.
- **Verdict:** Not judged.
- **Limits:** One stack. The residual was the catalog match separation. Color frames do not use this path (they are averaged in 2 by 2 blocks instead).
- **To tune for your setup:** Run the procedure on two or three of your stacks. If the FWHM-sized kernel matches as many stars on your data, either choice works; the blob width stays the default.
- **Regenerate with:** No script; measured by hand.
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/processing/test_color_frame_detection.py` checks that monochrome frames size the kernel from the measurement, not the value.
- **Raw record:** None kept.

### AST-07

**Agreement of the star-width (FWHM) estimator with other estimators**

- **Claim:** The pipeline's FWHM (median of 2-D Gaussian fits to bright unsaturated stars) agrees with an independent Gaussian fit to within 0.1 px. Siril's PSF fit reads about 20% wider, by a roughly fixed factor, because it fits a profile with extended wings. Values from different estimators must not be compared.
- **Settings it supports:**
  - code constant `FWHM_SATURATION_FRACTION` = 0.95 in `astrometricslib/pipelines/astrometry/pre_processing/fwhm.py` (stars reaching it are skipped). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.FWHM_SATURATION_FRACTION -->
  - code constant `FWHM_EXCLUDED_CORE_RADIUS_PX` = 3 in the same file (stars with a masked pixel this close to the center are skipped). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.FWHM_EXCLUDED_CORE_RADIUS_PX -->
  - code constants `FWHM_FIT_BOX_RADIUS_PX` = 10 and `FWHM_MINIMUM_FIT_R_SQUARED` = 0.8 in the same file. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.FWHM_FIT_BOX_RADIUS_PX --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.FWHM_MINIMUM_FIT_R_SQUARED -->
- **Status:** Partly measured. A few stacks, mostly the Bubble Nebula stack.
- **Data you need:** A monochrome stack with many unsaturated stars and some saturated ones, and, if you use Siril, its registration output for the same frames.
- **Procedure:**
  1. Measure the stack with the pipeline's estimator (internal function, not part of the public API; may change). <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.measure_image_fwhm -->
  2. Measure it again with an independent method. The script below takes the half-maximum width of each star's averaged radial profile, which assumes no shape.
  3. Split the stars by peak value (above 0.95 of the saturation level, and below 0.75 of it) and fit each group, to see how much clipped stars widen the fit.

```python
from astrometricslib.pipelines.astrometry.pre_processing.fwhm import measure_image_fwhm

print(measure_image_fwhm("/path/to/your_stack.fits"), "px")
```

- **Acceptance criterion:** The pipeline's value and an independent Gaussian fit agree to about 0.1 px. A fixed ratio to another estimator is expected.
- **What to look at:** The FWHM in pixels from each estimator. The pipeline's value and an independent Gaussian fit should agree to about 0.1 px. A fixed ratio to another estimator is expected; a ratio that changes from stack to stack is not.
- **Our result:**

  | Stack and date | Pipeline FWHM | Independent Gaussian fit | Siril PSF fit |
  | --- | --- | --- | --- |
  | Bubble Nebula, 2026-10-02 | 2.5 px | 2.4 px | 2.8 px (about 20% wider) |

  On the Bubble Nebula stack (saturation level 1.0), stars that reach the saturation level fit 2.67 px wide and stars below 0.75 of it fit 2.45 px; a raw frame showed the same split (2.45 and 2.38 px). On the M 57 stack of 2026-10-03, all 15 stars measured without the core mask sat on saturated cores and read a median of 3.40 px, while 5,000 stars off those cores read 2.38 px.
- **Verdict:** Not judged.
- **Limits:** One stack for the estimator comparison. The radial-profile method of `recompute_headline_numbers.py` is not a Gaussian fit and reads smaller (the stored values are 1.2 to 1.5 times its values on this library), so it is compared as a scale factor.
- **To tune for your setup:** If your camera clips below its nominal saturation level, lower `FWHM_SATURATION_FRACTION`. If your stars are wider than about 7 px, check that the larger refit box is used (`FWHM_REFIT_SIGMA_PX`). Re-run steps 1 and 3.
- **Regenerate with:** `astrometricslib/scripts/recompute_headline_numbers.py` re-measures each stored stack's FWHM with the pipeline's method and with the radial-profile method and lists disagreements (`python -m astrometricslib.scripts.recompute_headline_numbers`).
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/pre_processing/test_fwhm.py` checks the estimator on synthetic stars.
- **Raw record:** None kept.

### AST-08

**Gaia service order and time limits**

- **Claim:** VizieR's copy of Gaia DR3 answered a dense field quickly when the ESA Gaia archive did not, and the ESA archive answered a query one magnitude shallower. Asking VizieR first, then ESA, then VizieR at shallower depths gets an answer in the cases seen. Each Gaia sky tile of the cache is asked for in this order.
- **Settings it supports:**
  - code constants `GAIA_VIZIER_TIMEOUT_SECONDS` = 45, `GAIA_ESA_TIMEOUT_SECONDS` = 60, `GAIA_DEPTH_STEP_MAGNITUDES` = 1.0 and `GAIA_DEPTH_STEPS_DOWN` = 2 in `astrometricslib/pipelines/astrometry/processing/gaia_tile_queries.py` (changing them means editing the code). Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_tile_queries.GAIA_VIZIER_TIMEOUT_SECONDS --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_tile_queries.GAIA_ESA_TIMEOUT_SECONDS --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_tile_queries.GAIA_DEPTH_STEP_MAGNITUDES --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_tile_queries.GAIA_DEPTH_STEPS_DOWN -->
- **Status:** Partly measured. The order and the time limits come from one day and one field and are not validated over many nights. The rule that a service which cannot be reached is skipped for the rest of the run, and that the shallower VizieR retries run only after a slow answer: no run has compared it with trying every step (design estimate). If every service fails for a tile, the tile is recorded as failed and its detections keep position-only names; a run with missing tiles records `gaia_tiles_missing` and a notice row. A shallower answer leaves the tile complete only to the shallower depth, so it counts as missing at the depth asked for. The order and limits were measured on cone searches, before the cache was cut into tiles; tile queries are smaller and have not been timed.
- **Data you need:** A dense field (a globular cluster or the Milky Way) and network access.
- **Procedure:**
  1. Time each service on the same sky tiles (internal driver functions, not part of the public API; may change). <!-- impl: astrometricslib._internal.drivers.gaia_cone_driver.query_gaia_tile_vizier --> <!-- impl: astrometricslib._internal.drivers.gaia_cone_driver.query_gaia_tile_esa -->
  2. Repeat at G < 18 and G < 17, and on several days.

```python
import time

from astrometricslib._internal.drivers.gaia_cone_driver import query_gaia_tile_esa, query_gaia_tile_vizier
from astrometricslib._internal.drivers.sky_tiles import tiles_for_cone

for tile in tiles_for_cone(250.42, 36.46, 0.3, 7):  # M 13
    for query in (query_gaia_tile_vizier, query_gaia_tile_esa):
        for depth in (18.0, 17.0):
            start = time.monotonic()
            arguments = (7, tile, 0.0, depth, 50_000) + ((120,) if query is query_gaia_tile_vizier else ())
            try:
                table = query(*arguments)
                print(
                    query.__name__,
                    tile,
                    depth,
                    len(table),
                    "rows in",
                    round(time.monotonic() - start, 1),
                    "s",
                )
            except Exception as error:
                print(
                    query.__name__,
                    tile,
                    depth,
                    "failed after",
                    round(time.monotonic() - start, 1),
                    "s:",
                    error,
                )
```

- **Acceptance criterion:** A time limit sits well above the normal answer time and below the time a failing service takes to give up.
- **What to look at:** The time to answer, in seconds, and whether the query failed. A time limit should sit well above the normal answer time and below the time a failing service takes to give up.
- **Our result:** 2026-10-10, M 13 (1.13° radius): VizieR returned the 14,275 stars brighter than G = 18 in 10 s. The ESA archive failed with HTTP 408 after 64 s at G < 18 and answered G < 17 in 6 s. On the same day every remote lookup of 22 of 23 targets had failed this way on the ESA archive. 2026-11-22, one run of the same tile query against each service: the ESA archive answered synchronously with 8,129 rows in 2.8 s, but its asynchronous query ended in HTTP 500 after 65 s. VizieR's Harvard mirror returned 24,551 rows in 39.7 s, and the Strasbourg (CDS) mirror timed out. The ESA archive has announced that it is down from 2026-11-25 until the Gaia DR4 release on 2026-12-02, so VizieR serves every tile in that period.
- **Verdict:** Not judged.
- **Limits:** One field on one day. The ESA archive said at the time that it may be unstable while it prepares for Gaia DR4, so its behavior may change.
- **To tune for your setup:** If your connection is slow, raise the time limits until a normal dense-field answer fits with room to spare. Re-run the procedure on a few days.
- **Regenerate with:** No script; measured by hand on 2026-10-10.
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/processing/test_gaia_service_fallback.py` checks the order of services and the run's note of a gateway pause, not the time limits.
- **Raw record:** None kept.

### AST-09

**Naming the center star of an unsolved spectral frame**

- **Claim:** The mount's reported position was within 2.5 arcmin of the target on every spectral stack seen, and the target's zero order was the brightest compact source near the center. On that evidence the pipeline named the star at the center of a spectral frame that had no plate solution, from the mount's position, with three limits (5 arcmin, 10% of the shorter side, 10% of the brightest pixel). The rule, its limits (`POINTING_ERROR_SEARCH_RADIUS_ARCSEC`, `CENTRE_STAR_SEARCH_RADIUS_FRACTION`, `CENTRE_STAR_MINIMUM_PEAK_FRACTION`) and its tuner (`astrometry.pointing_error`) were removed on 2026-11-28, with the user's decision that a spectral stack with no plate solution is skipped instead (issue 182). The same entry also showed that an extended target's catalog entry, which SIMBAD may give a spectral type, must not be put on a star; the star filter now drops every galaxy, nebula and cluster row before any matching (`_filter_stellar_rows`), and that part is kept.
- **Status:** Retired. Superseded by [AST-24](#ast-24).
- **Our result:** 2026-10-04 spectral stacks, ASI 533MM at about 1.9 arcsec/pixel, 3008 pixel frames: pointing error Aldebaran 24, Sirius 24, Mars 22 and Alhena 138 arcsec, and a wrong Vega match in an earlier session 145 arcsec from the mount's position; the Sirius zero order 151 px from the frame center; zero orders reached 0.64 to 1.0 of the brightest pixel and noise detections near the center of the Sirius stack 0.00003. On the M 57 (Ring Nebula) spectral stack of 2026-11-22 the SIMBAD entry for the nebula passed the star filter, no detection near the center reached the peak limit, and the run logged that the entry was not applied to any star (4 runs).
- **Limits:** One night of spectral stacks and one mount. Nothing in the library uses these numbers now. The tests of the retired rule were removed with it; the extended-target hint is still checked by `test_extended_source_hint.py` and `test_extended_catalog_entry.py` in `astrometricslib/pipelines/astrometry/test/processing/`.

### AST-10

**Unresolved catalog companions within 3 arcsec**

- **Claim:** Two catalog entries closer than 3 arcsec appear as one star in our frames, and the brighter one dominates the light. Naming the nearer entry can give the wrong star.
- **Settings it supports:**
  - code constant `UNRESOLVED_COMPANION_RADIUS_ARCSEC` = 3.0 in `astrometricslib/pipelines/astrometry/processing/simbad_matching.py` (changing it means editing the code). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.astrometry.processing.simbad_matching.UNRESOLVED_COMPANION_RADIUS_ARCSEC --> <!-- impl: astrometricslib.pipelines.astrometry.processing.simbad_matching.brightest_unresolved_entry_index -->
- **Status:** Partly measured. One pair (Albireo), a judgment call.
- **Data you need:** An image of a close double star whose two parts have different spectral types, closer than about two pixels at your scale.
- **Procedure:**
  1. Run astrometry (or spectroscopy) on the target through the public API.
  2. Check which catalog entry the star was named after, and whether its catalog spectral type matches the measured spectrum or color.

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
answer = astrometrics.processing.astrometry.run(astrometrics.targets.get("Albireo"))
for star in answer.results["astrometry"]["stellar_objects"][:5]:
    print(star.id, star.name, star.spectral_type)
```

- **Acceptance criterion:** The radius is about one and a half pixels. Below it, the pair cannot be split.
- **What to look at:** Whether the named entry is the brighter of the pair. The radius should be about one and a half pixels: below it, the pair cannot be split.
- **Our result:** Albireo (beta1 Cyg A, a K3II star, and its B9.5V companion, 0.4 arcsec apart): the spectrum was K-type, but the star had been named after the companion because the companion happened to be nearer by a fraction of a pixel. With the rule, the brighter star is chosen. The scale was 1.9 arcsec/pixel.
- **Verdict:** Not judged.
- **Limits:** One pair. The value was not varied.
- **To tune for your setup:** Set the radius to about 1.5 times your pixel scale, or to your typical star FWHM in arcseconds.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/processing/test_unresolved_companions.py` checks the selection rule, not the radius.
- **Raw record:** None kept.

### AST-11

**The same-star position tolerance of 2 arcsec**

- **Claim:** Pairs of named catalog rows (not position-only rows) within 1, 2 and 5 arcsec number 678, 754 and 793. The count nearly stops growing after 2 arcsec, so pairs inside it are one star under two names. A pair of one Gaia-keyed and one name-keyed row (a SIMBAD position, a few arcsec from Gaia's for a bright star) levels off later, near 3 arcsec.
- **Settings it supports:**
  - code constant `SAME_STAR_POSITION_TOLERANCE_ARCSEC` = 2.0 in `astrometricslib/pipelines/shared/catalog_star_identity.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.shared.catalog_star_identity.SAME_STAR_POSITION_TOLERANCE_ARCSEC -->
  - code constant `SAME_STAR_TOLERANCE_WITHOUT_GAIA_NUMBER_ARCSEC` = 3.0 in the same file, used when one row has no Gaia DR3 number. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.shared.catalog_star_identity.SAME_STAR_TOLERANCE_WITHOUT_GAIA_NUMBER_ARCSEC -->
- **Status:** Measured. On our star catalog.
- **Data you need:** A star catalog built by several runs that named stars from different catalogs (SIMBAD names and Gaia DR3 ids).
- **Procedure:**
  1. Read every star record (public API) and its stored position (internal function, not part of the public API; may change). <!-- impl: astrometricslib.pipelines.shared.star_kinds.stored_position_degrees -->
  2. Leave out position-only rows (ids starting `FIELD_J`).
  3. Count the pairs closer than 1, 2, 3, 5 and 10 arcsec. For the second setting, count only pairs where exactly one id starts with `Gaia DR3`.

```python
import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord

from astrometricslib import Astrometrics
from astrometricslib.pipelines.shared.star_kinds import stored_position_degrees

astrometrics = Astrometrics()
stars = astrometrics.stars.query()
positions = [stored_position_degrees(s) for s in stars if not s.id.startswith("FIELD_J")]
positions = np.array([p for p in positions if p is not None])
coords = SkyCoord(positions[:, 0] * u.deg, positions[:, 1] * u.deg)
for radius in (1, 2, 3, 5, 10):
    first, second, _, _ = coords.search_around_sky(coords, radius * u.arcsec)
    print(radius, "arcsec:", int(np.sum(first < second)), "pairs")
```

- **Acceptance criterion:** The radius is where the pair count levels off.
- **What to look at:** The pair count against the radius. Pairs of one star under two names pile up at small radii; real neighbors spread out evenly. Choose the radius where the count levels off.
- **Our result:** The library catalog (date not recorded): 678 pairs within 1 arcsec, 754 within 2 and 793 within 5. The library backup of 2026-11-24, pairs of one Gaia-keyed and one name-keyed row: 564 within 1 arcsec, 645 within 2, 709 within 2.5, 750 within 3, 772 within 3.5, 788 within 4 and 819 within 5; past 3.5 arcsec the count grows by about 10 to 15 pairs per half arcsec, the rate of real neighbors. Albireo's `* bet01 Cyg` and its Gaia row sit 2.9 arcsec apart.
- **Verdict:** Not judged.
- **Limits:** One catalog from one camera. The date of the count was not recorded. In a much more crowded field, real neighbors can sit inside 2 arcsec.
- **To tune for your setup:** Run the procedure on your catalog and set the tolerance where the count levels off. Then preview the merge with the script before applying it.
- **Regenerate with:** `astrometricslib/scripts/merge_duplicate_catalog_stars.py` lists the clusters it would merge at this tolerance (`python -m astrometricslib.scripts.merge_duplicate_catalog_stars`; add `--apply` to write). No script records the pair counts.
- **Guarded by tests:** None.
- **Raw record:** None kept.

### AST-12

**The variable-star catalog match radius of 3 arcsec**

- **Claim:** At a 10 arcsec radius, the VSX and Gaia DR3 cross-matches (run through the CDS XMatch service in 2026-10; the library now asks VSX through VizieR and matches on this computer, and asks Gaia DR3's variability classification by source number) paired bright stars with faint neighbors. At 3 arcsec, the cases seen matched correctly.
- **Settings it supports:**
  - code constants `FIELD_RADIUS_DEGREES` = 1.5 (stars within this distance of a field's first star share one VizieR request), `FIELD_ROW_LIMIT` = 100,000 (an answer that reaches it is refused, never used as complete) and `FIELD_QUERY_TIMEOUT_SECONDS` = 120; method choices sized from the M 52 count above, not tuned. Relation: sanity check only (one field, M 52).
  - code constants `MATCH_RADIUS_ARCSEC` = 3.0 in `astrometricslib/pipelines/shared/variable_star_catalogs.py` (changing it means editing the code; it applies to VSX and to the stored SIMBAD answers in `stored_variability.py`, not to Gaia, which is matched by source number). Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.shared.variable_star_catalogs.MATCH_RADIUS_ARCSEC -->
- **Status:** Partly measured. Individual cases from the live services, not a count. The change to VizieR keeps the radius and the matching rules; it was checked on 2026-11-22 for the M 52 field (2,543 VSX entries within 1.1 degrees, one request, under 2 seconds; the Gaia classification table gave 2,020 variables in the same circle).
- **Data you need:** A star catalog that includes bright stars with faint neighbors and some close pairs.
- **Procedure:**
  1. Preview the variable-star lookup for a set of stars with the script below (it makes no changes without `--apply`).
  2. Ask VizieR for the VSX entries in a circle around the stars, then match the stars to the entries at the library's radius and at a wider one (internal functions, not part of the public API; may change). <!-- impl: astrometricslib.pipelines.shared.variable_star_catalogs.build_position_table --> <!-- impl: astrometricslib.pipelines.shared.variable_star_catalogs.query_vizier_field --> <!-- impl: astrometricslib.pipelines.shared.variable_star_catalogs.match_to_catalog_rows --> <!-- impl: astrometricslib.pipelines.shared.variable_star_catalogs.vsx_types_from_matches -->
  3. Compare which stars change their answer, and look at the distance (`angDist`, arcseconds) and type of what they matched.

```python
import astropy.units as u
from astropy.coordinates import SkyCoord

from astrometricslib.pipelines.shared.variable_star_catalogs import (
    VSX_CATALOG,
    VSX_COLUMNS,
    build_position_table,
    match_to_catalog_rows,
    query_vizier_field,
    vsx_types_from_matches,
)

stars = [("Sirius", 101.2872, -16.7161), ("Mira", 34.8366, -2.9776)]  # (id, RA deg, Dec deg)
positions = build_position_table(stars)
# One circle around Mira holds the VSX entries near Mira; ask once per field of sky.
entries = query_vizier_field(VSX_CATALOG, VSX_COLUMNS, 34.8366, -2.9776, 0.05)
at_library_radius = match_to_catalog_rows(positions[1:], entries, "RAJ2000", "DEJ2000")
print(vsx_types_from_matches(["Mira"], at_library_radius))
star_sky = SkyCoord(34.8366, -2.9776, unit="deg")
entry_sky = SkyCoord(entries["RAJ2000"], entries["DEJ2000"], unit="deg")
wider = entries[star_sky.separation(entry_sky) < 10 * u.arcsec]
print(wider["Name", "Type"])
```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** For each star whose answer changes with the radius, the distance and magnitude of the matched entry. A match several magnitudes fainter than the star is a neighbor, not the star.
- **Our result:** At a wider radius, Sirius matched a magnitude-8 entry 4 arcsec away, and the blended pair Mira and VZ Cet matched twice. Dates not recorded.
- **Verdict:** Not judged.
- **Limits:** Individual cases, not a measured rate of wrong matches.
- **To tune for your setup:** At a coarse pixel scale, a real match can sit more than 3 arcsec from the stored position; raise the radius and check the type and name of what matched.
- **Regenerate with:** `astrometricslib/scripts/backfill_variable_star_flags.py` (`python -m astrometricslib.scripts.backfill_variable_star_flags --limit 2000`; add `--apply` to write).
- **Guarded by tests:** None.
- **Raw record:** None kept.

### AST-14

**Library-wide plate-solve run**

- **Claim:** The plate solve succeeded on the stacks tried and named stars from SIMBAD.
- **Settings it supports:** None directly; it is a check that the whole stage runs. The entry point is `processing.astrometry.run`. <!-- impl: astrometricslib.pipelines.pipeline_runs.run_astrometry -->
- **Status:** Partly measured. It records only success and a SIMBAD match count, and it predates the current gates (`catalog_matches`, `astrometric_residual`) and the Gaia refit.
- **Data you need:** Stacked images of a few targets, including an open cluster and a bright cluster.
- **Procedure:**
  1. Run astrometry on each target's stack through the public API.
  2. Record whether a solution was found and how many stars were identified.

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
for name in ["NGC 1893", "M 45", "NGC 2403", "M 81"]:
    target = astrometrics.targets.get(name)
    if target and target.stacks:
        answer = astrometrics.processing.astrometry.run(target, target.stacks[-1])
        result = answer.results["astrometry"]
        print(name, result.get("wcs") is not None, len(result.get("stellar_objects", [])))
        astrometrics.targets.update(target)
```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** Whether each stack solved, and the number of catalog-named stars. Today, also read the gates of the quality summary (see [AST-04](#ast-04) and [AST-05](#ast-05)).
- **Our result:** ASI 533MM stacks (date not recorded): NGC 1893 (DS-NGC1893) solved with 10 SIMBAD matches; M 45 (DS-M45) solved with 12 SIMBAD matches.
- **Verdict:** Not judged.
- **Limits:** Two results, measured with earlier code. Neither has been judged against the matched-star minimum or the residual gate. The M 45 frame count was not recorded.
- **To tune for your setup:** Run the script on your own targets with `--camera` set to your camera.
- **Regenerate with:** `astrometricslib/scripts/run_empirical_validation.py` (`python -m astrometricslib.scripts.run_empirical_validation --camera "ZWO ASI 533MM Pro"`); it runs all five pipelines, astrometry fourth. It prints success and the star count; it does not record SIMBAD matches separately.
- **Guarded by tests:** None.
- **Raw record:** None kept.

### AST-15

**Writing the solution back into the FITS header**

- **Claim:** A solution written into a FITS header and read back gives the same corner positions as the original to 0.01 arcsec, SIP terms included.
- **Settings it supports:** None; it checks `write_wcs_to_fits_header` in `astrometricslib/pipelines/shared/session_identification.py`. <!-- impl: astrometricslib.pipelines.shared.session_identification.write_wcs_to_fits_header -->
- **Status:** Partly measured. Synthetic test only.
- **Data you need:** None; the test builds a header.
- **Procedure:**
  1. Write a solution with SIP terms into a copy of a FITS file (internal function, not part of the public API; may change).
  2. Read it back with astropy and compare the sky positions of the four corners.

```python
import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

from astrometricslib.pipelines.shared.session_identification import write_wcs_to_fits_header

path = "/path/to/copy_of_a_stack.fits"  # the header of this file is rewritten
write_wcs_to_fits_header(path, wcs)  # wcs: a solved astropy WCS with SIP terms
with fits.open(path, memmap=False) as hdul:
    back = WCS(hdul[0].header, naxis=2)
corners = np.array([[0, 0], [3007, 0], [0, 3007], [3007, 3007]], dtype=float)
print(np.abs(back.all_pix2world(corners, 0) - wcs.all_pix2world(corners, 0)).max() * 3600, "arcsec")
```

- **Acceptance criterion:** The largest corner difference is far below a pixel.
- **What to look at:** The largest corner difference in arcseconds; it should be far below a pixel.
- **Our result:** Measured value not recorded.
- **Verdict:** Not judged.
- **Limits:** A synthetic solution only.
- **To tune for your setup:** Nothing to tune.
- **Regenerate with:** `.venv/bin/pytest astrometricslib/pipelines/astrometry/test/test_runner_wcs_write_back.py` runs the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/test_runner_wcs_write_back.py`. It passes with a tolerance of 0.01 arcsec.
- **Raw record:** None kept.

### AST-16

**A local background map for star detection**

- **Claim:** A sky background that varies across the frame keeps nebula glow from being detected as stars (the detections that remain are then tested for being point sources, [AST-26](#ast-26)). When the frame is too small for that map, a random sample of 1/16 of the pixels gives the same background statistics as the whole frame.
- **Settings it supports:**
  - code constant `_BACKGROUND_2D_BOX_FRACTION` = 1/20 of the shorter side (clamped to 20 to 200 px) in `astrometricslib/pipelines/astrometry/pre_processing/source_detection.py` (changing it means editing the code). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection._BACKGROUND_2D_BOX_FRACTION -->
  - code constant `_BACKGROUND_STATS_SAMPLE_FRACTION` = 1/16 in the same file (changing it means editing the code). Relation: confirmed by this entry. <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection._BACKGROUND_STATS_SAMPLE_FRACTION -->
  - code constants `_BACKGROUND_2D_BOX_MIN_PX` = 20, `_BACKGROUND_2D_BOX_MAX_PX` = 200 and `_BACKGROUND_2D_MIN_BOXES_PER_AXIS` = 3 in the same file (the limits of the box size above, and the fewest boxes per axis before one global value is used; changing them means editing the code). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection._BACKGROUND_2D_BOX_MIN_PX --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection._BACKGROUND_2D_BOX_MAX_PX --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection._BACKGROUND_2D_MIN_BOXES_PER_AXIS -->
  - code constants `STAR_FINDER_BOX_FRACTION` = 1/20, `STAR_FINDER_BOX_MINIMUM_PX` = 20, `STAR_FINDER_BOX_MAXIMUM_PX` = 200 and `STAR_FINDER_MINIMUM_BOXES_PER_AXIS` = 3 in `astrometricslib/pipelines/shared/quality/star_profile_fitting.py` (the frame measurement's star finder copies the numbers of the source detector above; changing them means editing the code). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.STAR_FINDER_BOX_FRACTION --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.STAR_FINDER_BOX_MINIMUM_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.STAR_FINDER_BOX_MAXIMUM_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.STAR_FINDER_MINIMUM_BOXES_PER_AXIS -->
- **Status:** Partly measured. One nebula frame and one set of galaxy subframes; dates not recorded.
- **Data you need:** A frame with bright nebulosity and a plate solution, and a large frame (several thousand pixels on a side) of an ordinary field.
- **Procedure:**
  1. Detect the stars in the nebula frame (public API) and solve it.
  2. Count the detections with no SIMBAD or Gaia match within the match radius.
  3. For the sample check, compare `sigma_clipped_stats` of the whole frame and of a random 1/16 sample (internal function, not part of the public API; may change). <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection.background_sample_indices -->

```python
import numpy as np
from astropy.io import fits
from astropy.stats import sigma_clipped_stats

from astrometricslib.pipelines.astrometry.pre_processing.source_detection import background_sample_indices

with fits.open("/path/to/large_frame.fits", memmap=False) as hdul:
    data = np.asarray(hdul[0].data, dtype=float)
full = sigma_clipped_stats(data, sigma=3.0)
sample = sigma_clipped_stats(data.ravel()[background_sample_indices(data.size)], sigma=3.0)
print([abs(a - b) / abs(a) for a, b in zip(full, sample)])
```

- **Acceptance criterion:** The share of detections with no catalog match is near zero, and the relative difference of the sample statistics is well under 0.1%.
- **What to look at:** For the nebula frame, the share of detections with no catalog match (near zero is good). For the sample, the relative difference of mean, median and standard deviation (well under 0.1% is good).
- **Our result:** NGC 6992 (Veil Nebula) frame: with a single global background, 194 of 196 detections had no SIMBAD or Gaia match. M 81 subframes of 4000 by 6000 pixels: a random 1/16 sample matched the whole-frame mean, median and standard deviation within 0.05% at about 20 times lower cost; a strided sample (every fourth pixel in each direction) was 77% off in standard deviation.
- **Verdict:** Not judged.
- **Limits:** One nebula frame; the count with the local map was not recorded. The sample check used one target.
- **To tune for your setup:** If small nebulae or galaxy cores are still detected as stars, lower `_BACKGROUND_2D_BOX_FRACTION`; if faint extended stars are lost, raise it. Re-run steps 1 and 2.
- **Regenerate with:** No script.
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/pre_processing/test_source_detection_background_sample.py` and `astrometricslib/pipelines/astrometry/test/pre_processing/test_fast_background_map.py` check the mechanics, not the values.
- **Raw record:** None kept.

### AST-17

**Frame star width, elongation and angle from many stars (Moffat fit)**

- **Claim:** The frame measurement recovers the width of known synthetic stars to within 0.5 percent, and their elongation to within 4 percent (low for strongly stretched stars), using a Moffat fit to up to about 196 isolated stars spread over the frame. A frame of trailed stars reads wide and elongated, not sharp. The stack image gets the same elongation, angle and angle coherence (`stacking.star_elongation`, `stacking.star_elongation_angle_deg`, `stacking.star_elongation_coherence`) from the same code, so one definition holds for a frame and a stack. The viewer's star card measures one star with the same fit and moments (`measure_single_star_shape`); it is checked on synthetic stars of known stretch and angle only, not on real stars. The synthetic check ran on frame pixels only; no real stack has been compared yet.
- **Settings it supports:**
  - code constant `FRAME_MEASUREMENT_TIME_BUDGET_SECONDS` = 60 in `pipelines/shared/quality/frame_measurement.py` (changing it means editing the code). Relation: derived from this entry and from [STK-D22](stacking.md). The budget counts the CPU time of the measuring thread. One golden M 13 frame used 13.1 to 15.1 s of CPU time alone and 20 to 27.5 s with four running at once; 60 s is 4 times the first and 2.2 times the worst of the second. (A wall-clock budget of 60 s cut 46 of 61 real frames short on a busy machine.) <!-- impl: astrometricslib.pipelines.shared.quality.time_budget.FRAME_MEASUREMENT_TIME_BUDGET_SECONDS -->
  - code constants `MOFFAT_GRID_CELL_COUNT` = 196, `MOFFAT_CANDIDATES_PER_CELL` = 3 and `MOFFAT_MINIMUM_STAR_COUNT` = 5 in the same file. Relation: sanity check only. The synthetic runs kept about 150 stars of 300. <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_GRID_CELL_COUNT --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_CANDIDATES_PER_CELL --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_MINIMUM_STAR_COUNT -->
  - code constants `MOFFAT_FIT_BOX_HALF_WIDTH_PX` = 10 and `MOFFAT_SUBPIXEL_FACTOR` = 3 in the same file. Relation: sanity check only. Widths from 2 to 6 px came back within 0.5 percent. <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_FIT_BOX_HALF_WIDTH_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_SUBPIXEL_FACTOR -->
  - code constants `MOFFAT_ISOLATION_RADIUS_PX` = 14, `MOFFAT_SATURATION_MARGIN_FRACTION` = 0.9, `MOFFAT_MINIMUM_R_SQUARED` = 0.8 `MOFFAT_MAXIMUM_CENTER_SHIFT_PX` = 2.5, `MOFFAT_MINIMUM_FWHM_PX` = 0.8 and `MOFFAT_MAXIMUM_FWHM_PX` = 25.0 in the same file. Relation: sanity check only. They are not tested apart from the synthetic runs. <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_ISOLATION_RADIUS_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_SATURATION_MARGIN_FRACTION --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_MINIMUM_R_SQUARED --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_MAXIMUM_CENTER_SHIFT_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_MINIMUM_FWHM_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_MAXIMUM_FWHM_PX -->
  - code constants `MOFFAT_BETA_MINIMUM` = 1.2 and `MOFFAT_BETA_MAXIMUM` = 8.0 in the same file (the limits of the shared Moffat power index; changing them means editing the code). Relation: sanity check only. The shared beta came back within 2 percent of true values from 2.0 to 5.0; the limits themselves are a design choice. <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_BETA_MINIMUM --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOFFAT_BETA_MAXIMUM -->
  - code constants `MOMENT_APERTURE_FWHM_MULTIPLE` = 1.5 and `MOMENT_APERTURE_MINIMUM_RADIUS_PX` = 3 in the same file. Relation: sanity check only. The window biases strongly stretched stars low (4 percent at an elongation of 2.5). <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOMENT_APERTURE_FWHM_MULTIPLE --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.MOMENT_APERTURE_MINIMUM_RADIUS_PX -->
  - code constants `STAR_PROFILE_RADIUS_PX` = 14, `STAR_CUT_HALF_LENGTH_PX` = 19, `STAR_CENTROID_BOX_HALF_WIDTH_PX` = 3.5, `STAR_SKY_ANNULUS_WIDTH_PX` = 7, `STAR_CLIPPED_PEAK_FRACTION` = 0.95 and `STAR_CUT_STEP_PX` = 0.5, `STAR_SNAP_RADIUS_LIMIT_PX` = 50, `STAR_SNAP_SMOOTHING_SIGMA_PX` = 1, `STAR_MINIMUM_SIGNAL_TO_NOISE` = 5, `STAR_MINIMUM_FWHM_PX` = 1 and `STAR_MAXIMUM_FWHM_PX` = 18.6 and `STAR_MAXIMUM_EXTENT_PX` = 100 in `pipelines/shared/quality/star_profile.py` (the single star profile that the viewer asks for). Relation: sanity check only. A synthetic Gaussian star of known width was recovered to within 3 percent by both fits, and a pair 5 px apart showed two peaks in a cut along its line; the sizes were not tuned on real stars. <!-- impl: astrometricslib.pipelines.shared.quality.star_profile.STAR_PROFILE_RADIUS_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile.STAR_CUT_HALF_LENGTH_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile.STAR_CENTROID_BOX_HALF_WIDTH_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile.STAR_SKY_ANNULUS_WIDTH_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile.STAR_CLIPPED_PEAK_FRACTION --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile.STAR_CUT_STEP_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile.STAR_SNAP_RADIUS_LIMIT_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile.STAR_SNAP_SMOOTHING_SIGMA_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile.STAR_MINIMUM_SIGNAL_TO_NOISE --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile.STAR_MINIMUM_FWHM_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile.STAR_MAXIMUM_FWHM_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile.STAR_MAXIMUM_EXTENT_PX -->
  - code constants `STAR_RING_MAXIMUM_RADIUS_PX` = 60, `STAR_RING_INNER_PEAK_FRACTION` = 0.01, `STAR_RING_OUTER_NOISE_MULTIPLE` = 2, `STAR_RING_OUTER_MARGIN_FACTOR` = 1.5, `STAR_RING_SKY_INNER_FRACTION` = 0.5, `STAR_RING_MINIMUM_WIDTH_PX` = 4, `STAR_RING_MINIMUM_INNER_PX` = 2, `STAR_RING_TARGET_MATCH_RADIUS_PX` = 3, `STAR_RING_NEIGHBOR_MASK_NOISE_MULTIPLE` = 1, `STAR_RING_NEIGHBOR_SEARCH_MARGIN_PX` = 40, `STAR_RING_NORMALIZER_FLOOR_NOISE` = 2, `STAR_RING_HARMONIC_COUNT` = 8, `STAR_RING_SIGNIFICANCE_THRESHOLD` = 3, `STAR_RING_BIN_DEGREES` = 5, `STAR_RING_NEIGHBOR_MINIMUM_SIGNAL_TO_NOISE` = 5, `STAR_RING_MINIMUM_PIXELS_PER_FITTED_NUMBER` = 3, `STAR_RING_ANNULUS_MINIMUM_SHARE` = 0.5 and `STAR_RING_NEIGHBOR_PEAK_SEARCH_PX` = 1 in `pipelines/shared/quality/star_ring.py` (the ring analysis of the single star profile: ring radii, own sky, neighbor mask and Fourier fit). Relation: sanity check only. Synthetic stars gave no significant term for a round star, a significant order 1 at the injected angle for a one-sided ray, a significant order 2 for an elongated star, and no order 1 once a neighbor was masked; the values were not tuned on real stars. <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_MAXIMUM_RADIUS_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_INNER_PEAK_FRACTION --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_OUTER_NOISE_MULTIPLE --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_OUTER_MARGIN_FACTOR --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_SKY_INNER_FRACTION --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_MINIMUM_WIDTH_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_MINIMUM_INNER_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_TARGET_MATCH_RADIUS_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_NEIGHBOR_MASK_NOISE_MULTIPLE --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_NEIGHBOR_SEARCH_MARGIN_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_NORMALIZER_FLOOR_NOISE --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_HARMONIC_COUNT --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_SIGNIFICANCE_THRESHOLD --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_BIN_DEGREES --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_NEIGHBOR_MINIMUM_SIGNAL_TO_NOISE --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_MINIMUM_PIXELS_PER_FITTED_NUMBER --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_ANNULUS_MINIMUM_SHARE --> <!-- impl: astrometricslib.pipelines.shared.quality.star_ring.STAR_RING_NEIGHBOR_PEAK_SEARCH_PX -->
- **Status:** Design estimate. The fit recovers known widths on synthetic frames. It has not yet been compared with real data. The stack rows are not measured on real stacks yet.
- **Data you need:** Light frames of one camera setting with a known gain and read noise in the camera profile, ideally a session with round stars and a session with trailed stars, and bias frames at the same setting in the calibration library (for the sky metrics).
- **Procedure:**
  1. Measure the frames with the frame measurement job. It stores the rows and skips a frame it has already measured.
  2. Read the rows for the Moffat width, the Gaussian width of the brightest stars and the elongation, and compare the two widths frame by frame.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  target = astro.targets.get("M 13", required=True)
  frames = list(astro.targets.frames.query(target, order_by="newest"))[:20]
  summary = astro.quality.frames.record(target, frames=frames)
  print(summary.frames_measured, summary.rows_written, summary.frames_failed)
  for metric in (
      "frame.star_width_moffat_px",
      "frame.star_width_gaussian_brightest_px",
      "frame.star_elongation",
  ):
      for row in astro.quality.records.query(metric=metric, target=astro.targets.get("M 13")):
          print(metric, row.subject.subject_id, row.value, row.status.value, row.reason)
  ```

  `QualityFrames.record` <!-- impl: astrometricslib.api._quality_frames.QualityFrames.record --> calls `measure_frame` <!-- impl: astrometricslib.pipelines.shared.quality.frame_measurement.measure_frame --> for each light frame.
- **Acceptance criterion:** Not recorded (set after the real-data check).
- **What to look at:** The Moffat width and the Gaussian width of the brightest stars on round frames (the Moffat width is expected to be 0.83 to 0.91 of the Gaussian width: see the synthetic ratios below), and on trailed frames the Gaussian width reading sharp (it keeps the narrow axis of a star stretched by more than 1.5) while the Moffat width and the elongation rise.
- **Our result:** Synthetic runs on 2026-10-22: Moffat stars of known width, stretch and angle, drawn with 5 by 5 sub-sampling on a 1500 by 1500 px frame (300 stars, sky 500 ADU, gain 0.5 e-/ADU, read noise 2 e-, fixed seeds), through `measure_star_profiles`. About 150 stars survived the isolation and fit cuts in each case.

  | True width (px) | beta | True elongation, angle | Width found (px) | Elongation found | Angle found (deg) |
  | --- | --- | --- | --- | --- | --- |
  | 3.0 | 3 | 1.0 | 3.013 | 1.017 | not meaningful (coherence 0.04) |
  | 2.0 | 3 | 1.0 | 2.012 | 1.024 | not meaningful |
  | 5.0 | 3 | 1.0 | 5.005 | 1.016 | not meaningful |
  | 6.0 | 3 | 1.0 | 6.012 | 1.020 | not meaningful |
  | 3.0 | 2 | 1.0 | 3.006 | 1.025 | not meaningful |
  | 3.0 | 5 | 1.0 | 3.005 | 1.015 | not meaningful |
  | 3.0 | 3 (faint stars, 94 stars) | 1.0 | 2.998 | 1.054 | not meaningful |
  | 3.0 | 3 | 1.3 | 3.01 | 1.29 | |
  | 3.0 | 3 | 1.5, 28.65 | 3.010 | 1.487 | 28.57 |
  | 3.0 | 3 | 1.6 | 3.01 | 1.58 | |
  | 3.0 | 3 | 2.0 | 3.01 | 1.96 | |
  | 3.0 | 3 | 2.2 | 3.01 | 2.15 | |
  | 3.0 | 3 | 2.5, 57.3 | 3.005 | 2.40 | 57.2 |
  | 4.0 | 3 | 1.2, 114.6 | 4.00 | 1.196 | 114.6 |

  The shared beta came back within 2 percent of the true value (2.0, 3.05, 5.03). The width is within 0.5 percent of the truth in every case. The elongation of round stars reads 1.02 to 1.05 (noise pushes it above 1), and that of stretched stars reads 1 to 4 percent low because the window cuts the faint ends. The detector of the cloud and target alignment check and the source detector cut stars by roundness, so they lose stretched stars (at an elongation of 1.6 the source detector returned 4 sources where 294 exist); `detect_stars_without_shape_cut` <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.detect_stars_without_shape_cut --> keeps the sharpness window and drops the roundness window, and finds 150 or more stars at every elongation up to 2.5.

  Run time: the full `measure_frame` took 11.6 s (`M_13_Light_Luminance_019`) and 13.5 s (`M_13_Light_Luminance_020`) on 3008 by 3008 px ASI533MM frames, serial, on a 12-core machine, with 179 and 175 stars. The Moffat width read 1.92 and 2.14 px, the Gaussian width of the brightest stars 2.33 and 2.48 px, and the elongation 1.05 and 1.19 (angle 149 and 0.1 degrees, coherence 0.59 and 0.97). These are run-through numbers, not a validation: the gain and read noise used were test values.
  Ratio of the two widths on the same synthetic frames (`measure_star_profiles` against `measure_fwhm_from_data`, 700 by 700 px, 90 stars, run 2026-10-22): the Moffat width over the Gaussian width is 0.874 for 3 px stars of beta 3, 0.838 for 2 px, 0.907 for 5 px, 0.825 for beta 2 and 0.914 for beta 5. The Gaussian fit reads wider because it has no wings to absorb, so a ratio near 0.85 to 0.9 is expected, not 1. On a frame stretched to 2 the Gaussian function returns no width.

  Real data (ZWO ASI 533MM Pro, gain 0, offset 10, 60 s, M 57, night of 2026-10-03, 61 frames, run 2026-10-22 on copies of the databases): 61 of 61 frames were measured (793 rows) and a second run measured nothing. The median Moffat width over the 47 round frames (elongation below 1.15) was 1.90 px against a Gaussian 2.26 px (ratio 0.834, inside the synthetic range). For the 8 frames at elongation 1.15 to 1.30 it was 2.37 against 2.62 px (0.902), and for the one frame at 1.30 or more 2.54 against 2.79 (0.911). The median was 196 stars per frame and the elongation ranged from 1.03 to 1.30. The ratio rises with the elongation because the Gaussian estimator falls back to the narrow axis of a stretched star. The set-aside step had already set the worst frames aside, so badly trailed frames are not in this sample. A width of 1.92 px is just under Nyquist sampling (2 px per FWHM), so the fits there rest on pixel-integrated models and are less certain than on wider stars. To repeat: `astro.quality.frames.record(astro.targets.get("M 57"))`, then query `frame.star_width_moffat_px` and `frame.star_width_gaussian_brightest_px` and the ratio per frame.

  Ring analysis (the "Around the star" view), real data, run 2026-11-15 read-only on the ASI 533MM Pro M 31 stack (`M_31_L_Stacked_ZWO_ASI_533MM_Pro_405mm.fits`, peak 1 and sky noise about 5e-5 in stack units), through `QualityDetections.measure_profile`. Each measurement took 0.07 to 0.09 s (the star finder runs on a box of about 130 by 130 px only). Positions are 1-based; "sig" is amplitude over its 1σ uncertainty; direction is from +y toward +x, with 180 degrees toward lower y.

  | Star (x, y) | Clipped | Ring (px) | Neighbors left out (masked share) | Significant terms (amplitude, sig, direction) |
  | --- | --- | --- | --- | --- |
  | BD+41 112 (1659, 2808), FWHM 2.25 px | yes | 5 to 22 | 1 (2%) | order 1: 26% (11.4σ, 166°); 2: 12% (5.4, 179°); 3: 8% (3.7, 10°); 5: 11% (4.6, 10°); 8: 15% (6.7, 5°) |
  | (1858.7, 175.6), FWHM 2.14 px | no | 5 to 22 | 1 (0%) | order 2: 21% (7.9, 16°); 3: 9% (3.7, 27°) |
  | (1111.7, 1804.0), FWHM 2.37 px | no | 4 to 21 | 2 (4%) | order 1: 29% (10.7, 89°); 2: 22% (8.1, 16°); 5: 9% (3.3, 15°); 8: 12% (4.6, 4°) |
  | (2114.6, 2528.4), FWHM 2.16 px | no | 5 to 26 | 3 (6%) | order 1: 29% (10.4, 160°); 2: 22% (8.3, 163°); 3: 20% (7.7, 112°); 8: 9% (3.2, 44°) |

  The ring of BD+41 112 reaches 22 px; the fitted Moffat of the clipped core would have given 4 to 10 px. Order 1 on BD+41 112 points toward 166°, where a faint ray below the star is visible in the stack. The same two or three terms recur at similar directions on all four stars (order 2 near 16°, order 8 near 5°), so they are not flares of one star: they come from the stack (the pixel grid, the point spread function or a tilted background) and any one-sided ray has to be told apart from that common pattern. The sky of the profile (taken at 14 to 21 px, inside the glow) reads 6.4e-5 (1.2σ) above the sky far from the star. With that sky the ring of BD+41 112 ended at 20 px and order 1 read 44%; with a flat sky from 30 to 60 px it read 30%; the tilted plane gives the 26% above.

  Synthetic checks (`test_star_ring.py`, noise 5e-5, Moffat stars of FWHM 2.25 px and beta 2.5): three seeds of a round star gave no significant term; a 3e-4 ray at 150° gave order 1 within 15° of 150° at more than 5σ; a star squeezed by 1.25 along x gave order 2 along y; a neighbor 3% as bright at 15 px gave a significant order 1 that fell below 3σ and under a fifth of its size once masked; a clipped star of peak 3 times the clip level got a ring outer radius more than 1.5 times the radius from its fitted Moffat. The noise-only false alarm rate follows from the Rayleigh law: a 3σ threshold flags about 1.1% of orders, about 9% of round stars show at least one of eight.
- **Verdict:** Not judged.
- **Limits:** Synthetic stars only, plus two real frames that were run but not compared, and for the ring analysis four stars of one stack with no known flare to recover. The ring amplitude is biased high at low signal (the debiased value corrects the mean, not each value), its uncertainty assumes independent pixels, and a small star elongation or center error shows strongly at the inner edge, where the profile is steep. The fit box (21 by 21 px) is validated for widths up to about 7 px; wider stars read a little narrow because the box cuts their wings. The moment window biases elongation low for strongly stretched stars. The pixel scale comes from the frame record and is treated as exact.
- **To tune for your setup:** If your stars are wider than 7 px, raise `MOFFAT_FIT_BOX_HALF_WIDTH_PX`. If few frames reach 5 stars, lower `MOFFAT_MINIMUM_STAR_COUNT` or raise `MOFFAT_CANDIDATES_PER_CELL`. Re-run the procedure on a round session and a trailed one after any change. One star-width scale (issue #175): the per-frame Gaussian width of the brightest stars, 2.33 px on the reference setup (median of 1,008 frames). Other estimators are put on that scale before a run records its star width: × 1.192 for the frame Moffat width, × 0.997 for the frame-quality Gaussian, × 0.938 for a stack's Gaussian width (medians over 14 to 15 targets, 2026-11-16). Tuner `foundation.typical_star_width` derives each setup's typical width from its stored frames.
- **Regenerate with:** The call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/shared/quality/test/test_star_ring.py` checks the ring analysis on synthetic stars (round, ray, elongated, neighbor, clipped, edge). `astrometricslib/pipelines/shared/quality/test/test_frame_measurement.py` checks the recovered widths, elongations and angles on synthetic frames, and `astrometricslib/pipelines/stacking/test/test_frame_measurement_run.py` checks the job around it.
- **Raw record:** None kept.

### AST-18

**Effective star width, and star width in the center and the corners of the field**

- **Claim:** The effective star width adds the blur of one square pixel to the fitted Moffat width, with a fixed theoretical term (`FWHM_eff^2 = FWHM^2 + c p^2`, `c` = 2 ln 2 / 3 = 0.4621). The width of the stars in the center and in each corner of the field comes from the same fits as the frame's width, with no second fit. The same five widths are stored for the stack image (`stacking.star_width_center_px` and four corner rows). Neither has been checked against a known tilt or against a known seeing. The 61 frames of the night are not 61 independent results: they are undithered, so each region holds the same 16 stars in every frame.
- **Settings it supports:**
  - code constant `PIXEL_BLUR_FWHM_SQUARED_FACTOR` (the exact value 2 ln 2 / 3, about 0.462) in `pipelines/shared/quality/frame_measurement.py`. Relation: sanity check only. It is theory (the user's decision of 2026-10-23: no fitted value), not a tuned number. The check below shows what the Gaussian-core assumption leaves out. <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.PIXEL_BLUR_FWHM_SQUARED_FACTOR -->
  - code constants `FIELD_GRID_CELLS_PER_SIDE` = 14 and `FIELD_REGION_CELLS_PER_SIDE` = 4 in the same file. Relation: sanity check only. A block of 4 by 4 of the 14 by 14 cells is 8 percent of the frame and holds 16 stars when every cell has one, which is more than the 5 a median needs. <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.FIELD_GRID_CELLS_PER_SIDE --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.FIELD_REGION_CELLS_PER_SIDE -->
- **Status:** Design estimate. The blur term is theory, checked on a computed star only. The region widths are measured on one night and have no known tilt to compare with.
- **Data you need:** Light frames of one camera setting, and for the tilt question a session where the camera plane is known to be tilted or square (no such session is held).
- **Procedure:**
  1. Measure the frames with the frame measurement job.
  2. Read the effective width rows and the five region rows, and compare each corner with the center, frame by frame, using the bootstrap errors.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  for metric in (
      "frame.star_width_moffat_px",
      "frame.star_width_effective_px",
      "frame.star_width_center_px",
      "frame.star_width_corner_xhigh_ylow_px",
  ):
      for row in astro.quality.records.query(metric=metric, target=astro.targets.get("M 57")):
          print(metric, row.subject.subject_id, row.value, row.uncertainty, row.sample_count)
  ```

  `measure_frame` <!-- impl: astrometricslib.pipelines.shared.quality.frame_measurement.measure_frame --> stores the rows. A frame measured before the rows existed is measured again by the job, because the job stores a fingerprint of the frame metrics (`frame_metric_set_fingerprint`) on every frame it measures and compares it with the current one; `measure_star_profiles` <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.measure_star_profiles --> and `measure_field_region_widths` <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.measure_field_region_widths --> give the same numbers on one plane.
- **Acceptance criterion:** Not recorded. A tilt claim needs a session with a known tilt, or a session before and after the camera plane was changed, which the observatory does not hold.
- **What to look at:** The size of each corner minus the center against the bootstrap errors, the same sign in the same corner in most frames of a night, and the same pattern on another night. A pattern that follows the seeing and not the corner is not a tilt.
- **Our result:** 2026-10-23, M 57, night of 2026-10-03, 61 frames of 60 s (ASI533MM Pro, 1.915 arcsec/px), read only.

  The pixel blur term. A Moffat star was sampled finely, smeared over a 1 px square, and its FWHM read. The formula reads low when the star has wings (smeared width, formula, difference):

  | Moffat beta | FWHM 1.6 px | 2.0 px | 3.0 px | 4.5 px |
  | --- | --- | --- | --- | --- |
  | 2 | 1.853, 1.738, -6.2% | 2.207, 2.112, -4.3% | 3.141, 3.076, -2.1% | 4.595, 4.551, -1.0% |
  | 3 | 1.818, 1.738, -4.4% | 2.177, 2.112, -3.0% | 3.119, 3.076, -1.4% | 4.580, 4.551, -0.6% |
  | 5 | 1.791, 1.738, -2.9% | 2.153, 2.112, -1.9% | 3.103, 3.076, -0.9% | 4.569, 4.551, -0.4% |
  | 20 | 1.760, 1.738, -1.2% | 2.127, 2.112, -0.7% | 3.084, 3.076, -0.3% | 4.556, 4.551, -0.1% |

  For the real frames the fitted width had a median of 1.953 px (range 1.62 to 2.87, bootstrap error 0.004 px), and the effective width a median of 2.068 px (3.96 arcsec); the effective width is 1.059 times the fitted one at the median. At this width the formula is about 3 percent below a computed beta 3 star, so the effective width is a little low, by 0.06 px.

  The center and the corners, over the 61 frames (every region held 16 stars in every frame; the median bootstrap error of a region is 0.008 to 0.014 px; the corner is named by the low or high end of x, the columns, and of y, the rows):

  | Region | Median width (px) | Corner minus center (median) | Frames where the corner is wider | Median of corner minus center over its error |
  | --- | --- | --- | --- | --- |
  | center | 1.946 | | | |
  | x low, y low | 1.960 | +0.007 px (+0.3%) | 39 of 61 | 1.1 |
  | x high, y low | 1.995 | +0.061 px (+3.3%) | 61 of 61 | 4.4 |
  | x low, y high | 1.963 | +0.028 px (+1.4%) | 50 of 61 | 2.0 |
  | x high, y high | 2.003 | +0.041 px (+2.0%) | 59 of 61 | 2.4 |

  The 16 stars of a region are the same stars in every frame. The pointing was dithered every 10 frames by about 1.7 px or more and otherwise drifted about 13 px an hour ([STK-44](stacking.md#stk-44)). The grid takes the brightest star in each cell, so a region's 16 stars are 16 grid cells' brightest stars each frame. Siril's transform for each frame was used to put every frame's stars on the reference frame's grid and match them to the reference frame's 196 stars (within 3 px). A reference star was found in a median of 59 of the 61 frames; each of the five regions holds 16 stars in the reference frame. So a corner's median rests on 16 stars measured 61 times, not on 61 independent samples, and the bootstrap errors in the table above (which resample stars within a frame) do not cover the fact that the frames repeat.

  Leaving out one star. With the matched stars, the median corner minus center over the frames is +0.006 px (x low, y low), +0.054 px (x high, y low), +0.025 px (x low, y high) and +0.043 px (x high, y high). Dropping each one of the 16 stars of a corner in turn, and then each of the 16 center stars in turn, the corner minus center moved by at most 0.005 px in every corner. The sign did not change for any single star. The x low, y low corner is the weakest: +0.004 to +0.008 px, 38 percent of its value for the worst single star. The x high, y low corner is the firmest: +0.047 to +0.056 px, 5 percent. So no one star makes the pattern, but 16 stars per region is a small set and the same stars stand behind every frame.

  The causes of the pattern the data cannot separate: a tilt, field curvature, coma, the coarse sampling, the choice of stars (one brightest star in each of the 4 by 4 cells of a region, the same ones every frame), and the brightness of the stars (the corners of a vignetted field hold fainter stars, and a fit to a fainter star is noisier and can be wider). A second field or a second night is needed before any tilt reading.

  The largest corner over the center had a median of 1.035 (range 1.005 to 1.082). The difference of the x high, y high corner from the center does not follow the frame's width (correlation -0.08). The pattern is steady through the night, but a width 3 percent larger in one corner could be a small tilt, field curvature, coma or the coarse sampling (the stars are 1.95 px wide, near Nyquist); the data cannot tell them apart.

  To repeat: `python science/s3/evidence_frames.py` then `science/s3/analyse_regions.py`, `science/s3/check_pixel_blur.py` and `science/s3/leave_one_star_out.py` in the session's scratch folder, or the call in the procedure.
- **Verdict:** Not judged.
- **Limits:** The blur term is theory with a Gaussian core and reads about 3 percent low for beta 3 at 2 px (the effective width's uncertainty method states this bias: about -3 percent at 2 px for beta 3, up to -6 percent at 1.6 px for beta 2). The regions are measured on one night and one camera, and on one field: in these frames (dithered every 10 frames by a few pixels, otherwise drifting about 13 px an hour) each region's stars are the same 16 in every frame, because the dither and the drift move the stars by only a few pixels, so the number of frames is not the number of independent results. A corner is named by x (the column) and y (the array row, row 0 first); a viewer that draws row 0 at the bottom shows the same corner on the other side. A raw color mosaic is fitted on 2 by 2 super-pixels and its blur term still uses the original pixel. The stars must lie 10 px from the edge, so the corners are not the extreme corners. A frame measured before the rows existed has none until the job measures it again, which it does on its next run.
- **To tune for your setup:** None for the blur term (it is theory; a fitted value was not chosen). A smaller or larger region block means changing `FIELD_REGION_CELLS_PER_SIDE`.
- **Regenerate with:** The call in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/shared/quality/test/test_frame_measurement.py` checks the constant, the formula and its error, a wider corner on a drawn lattice of stars, the minimum count and the mosaic positions. `astrometricslib/pipelines/stacking/test/test_frame_measurement_run.py` checks that a frame measured before the metric set changed is measured again.
- **Raw record:** `science/s3/frames.pkl` in the session's scratch folder holds each frame's widths, regions and star positions; not kept in the repository.

### AST-19

**Share of the target's own pixels at the clip ceiling or the linearity limit, frame by frame**

- **Claim:** The target is found on each raw frame through this run's plate solution of the stack and Siril's registration transforms, and the share of the pixels of a 30 arcsecond disc around it that reach the clip level or the linearity limit is stored. The mount's commanded pointing is not a usable solution for this. A source must stand in the disc on the stack, which finds a target record placed on blank sky but not a wrong star in a crowded field.
- **Settings it supports:**
  - code constant `TARGET_REGION_RADIUS_ARCSEC` = 30 in `pipelines/astrometry/post_processing/target_clipping.py`. Relation: sanity check only. The commanded pointing of the M 57 night was 157 arcsec from the plate solution, so the disc would have to be many times larger to cover that error. <!-- impl: astrometricslib.pipelines.astrometry.post_processing.target_clipping.TARGET_REGION_RADIUS_ARCSEC -->
  - code constants `MAXIMUM_FRAMES_READ` = 200 and `MAXIMUM_READ_SECONDS` = 120 in the same file. Relation: sanity check only. One real run read a frame in 0.014 s, so 200 frames take about 3 s on a local disk; the time limit allows 40 times that for a network mount. <!-- impl: astrometricslib.pipelines.astrometry.post_processing.target_clipping.MAXIMUM_FRAMES_READ --> <!-- impl: astrometricslib.pipelines.astrometry.post_processing.target_clipping.MAXIMUM_READ_SECONDS -->
  - code constant `MINIMUM_PEAK_SIGMA` = 5 in the same file. Relation: sanity check only. On the M 57 stack the blank discs sat at 1.5 to 4.5σ, so 5 lies above blank sky. <!-- impl: astrometricslib.pipelines.astrometry.post_processing.target_clipping.MINIMUM_PEAK_SIGMA -->
- **Status:** Partly measured. The chain was checked end to end on one clipped star of the M 57 frames; the Ring Nebula itself never clips on this night. The source check was measured on one crowded field.
- **Data you need:** A stack whose registration record the stacking run wrote (a stack made before the record existed has none and gets no rows), the stack's plate solution from the astrometry run, its raw frames and the target's catalog position.
- **Procedure:**
  1. Stack the target. The stacking run writes `<stack name>_registration_frames.json` beside the stack (Siril's transform for each frame, the frame list in Siril's order and the trimmed columns and rows).
  2. Run the astrometry pipeline on the stack. After a successful solve it stores `astrometry.frame_target_clipped_fraction` and `astrometry.frame_target_nonlinear_fraction` for each frame read. The row's sample count is the number of disc pixels inside the frame, so a count is the share times it.

  ```python
  from astrometricslib import Astrometrics

  astro = Astrometrics()
  for metric in (
      "astrometry.frame_target_clipped_fraction",
      "astrometry.frame_target_nonlinear_fraction",
  ):
      for row in astro.quality.records.query(metric=metric, target=astro.targets.get("M 57")):
          print(metric, row.subject.subject_id, row.value, row.sample_count, row.status.value, row.reason[:80])
  ```

  `target_clipping_measurements` <!-- impl: astrometricslib.pipelines.astrometry.post_processing.target_clipping.target_clipping_measurements --> builds the rows and `record_target_clipping_quality` <!-- impl: astrometricslib.pipelines.astrometry.post_processing.record_quality.record_target_clipping_quality --> stores them.
- **Acceptance criterion:** Not recorded.
- **What to look at:** A frame where the share is not zero, and the reason on a not-measured row (no plate solution of this run, no source at the position, a frame not sampled or not read in time).
- **Our result:** 2026-10-23, M 57, night of 2026-10-03 to 04, 61 frames of 60 s (ASI533MM Pro, clip ceiling 65532 ADU), read only. The scratch stack has no coordinate solution of its own and no registration record, so the local solver (then `solve-field`) solved it (1.919 arcsec/px) and the record was written from the stack's `_inputs.json` and `_Registration.seq` (the trimmed columns and rows are 0).

  Pointing: the reference frame's header holds the commanded pointing (18 53 29.33, +33 05 00.43). Through it, the SIMBAD position of M 57 (18 53 35.08, +33 01 45) fell at stack pixel (row 1608, column 1496); through the plate solution it fell at (row 1534, column 1528). The difference is 81.6 px, 156.5 arcseconds. The brightest smoothed spot of the reference frame lay 9 px from the plate-solved position (the ring is brighter than its center), so the plate solution places the nebula to about 10 px. A disc of 30 arcseconds around the commanded position would have missed the nebula, so the step uses only this run's own solution (rows are not measured without one).

  Counts: with the plate solution and the SIMBAD position, 0 clipped and 0 nonlinear pixels in the 769 px disc in all 61 frames (the camera profile's linearity limit applies). The nebula's brightest smoothed value is about 1,800 ADU against a sky of 800 ADU, far from the ceiling.

  The source check. At the SIMBAD position the disc's brightest pixel stood 421.8σ above the local sky on the stack. At 2,000 random positions of the stack, 0.4 percent of the discs stood under 3σ, 1.2 percent under 4, 2.2 percent under 5, 5.2 percent under 8 and 20 percent under 20; the lowest was 1.47σ and the 1st percentile 3.7. So blank discs sit at about 1.5 to 4.5σ and the bar of 5 lies above them. But 97.8 percent of all discs passed, because M 57 lies in the Milky Way and nearly every disc holds a star. The target record in the copy database holds 18 55 54.17, +32 37 45.85 for M 57, which is 38 arcminutes from the Ring Nebula; at that position the disc holds a star (324.7σ) and the step measured it (0 clipped pixels). The check does not catch that wrong record; it catches a record that points at blank sky. Fixing the record is the remedy.

  Check of the chain on real pixels: the step was pointed at the clipped star in the reference frame (65532 ADU, at row 9, column 2772; 11,055σ), placed through the plate solution and moved onto each frame by the inverse of Siril's transform. All 61 frames showed clipped pixels (share 0.0030 to 0.0159, median 0.0107, of 543 disc pixels inside the frame) and nonlinear pixels (up to 0.0175). The transform convention was checked separately: with the inverse transform and y = height - 1 - row (the frames are stored top-down), all 60 reference stars landed on detected stars in every frame tested; the other three choices landed 0 or 1 of 60 in the four frames tested whose shifts exceeded 2 px in both axes (they agree with it when the shift is small).

  Time: 61 frames took 0.86 s in all (0.014 s a frame, the stack read and 9 progress messages included) on the local disk of the scratch copy. 200 frames would take about 3 s.

  To repeat: `science/s3/real_target_clipping.py` and `science/s3/peak_sigma_tail.py` in the session's scratch folder (run through `realrun.sh`).
- **Verdict:** Not judged.
- **Limits:** The disc is the larger of 30 arcseconds and the target's semi-major axis; no size is stored today, so a larger target is examined in its core only. Every pixel of the disc counts as a target pixel, so in a crowded field the clipped pixels of field stars in the disc are counted too. The source check does not tell the target from a field star in a crowded field. The step needs the stack's registration record (a stack made before it existed gets no rows until it is stacked again) and a plate solution found by this run (not the header's own). The target record's position is trusted. The step reads at most 200 frames, spread evenly, and for at most 120 seconds; the others get not-measured rows that say so. A color frame clips when any plane clips.
- **To tune for your setup:** If your targets are larger than 30 arcseconds, change `TARGET_REGION_RADIUS_ARCSEC`; with a stored target size the step uses it. Slow storage may need a longer `MAXIMUM_READ_SECONDS`.
- **Regenerate with:** The scripts in the procedure.
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/post_processing/test_target_clipping.py` checks the transform, the counts in the disc, the source check on noise and on a star, the crop offset, the assumed and not-measured cases, the cap, the time limit and the shared frame subject; `test_runner_target_clipping.py` checks that the runner hands over the target's position from before the run and this run's own solution; `astrometricslib/pipelines/shared/test/test_registration_record.py` checks the record.
- **Raw record:** None kept.

### AST-20

**A target's stored position against its catalog position**

- **Claim:** A target's RA/Dec should come from the catalog position of its name, not from the center of a solved frame. Copying the first solved frame's center left many targets tens of arcminutes from the object.
- **Settings it supports:**
  - code constant `POSITION_TOLERANCE_FLOOR_ARCMIN` = 15 arcmin in `astrometricslib/pipelines/shared/target_position.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.shared.target_position.POSITION_TOLERANCE_FLOOR_ARCMIN -->
  - code constant `EXTENT_TOLERANCE_FACTOR` = 1.0 in the same file (changing it means editing the code). Relation: sanity check only. <!-- impl: astrometricslib.pipelines.shared.target_position.EXTENT_TOLERANCE_FACTOR -->
- **Status:** Partly measured. One library (56 targets), one day, and SIMBAD gave a size for few of the objects, so the extent factor was not exercised.
- **Data you need:** A library database of targets with stored RA/Dec, and a network connection to SIMBAD.
- **Procedure:**
  1. Run the audit on a copy of the database. It opens the database read-only and creates no file.
  2. For each listed target, decide by eye whether the framing or the stored position is wrong.

```bash
.venv/bin/python -m astrometricslib.scripts.audit_target_positions /path/to/astrometrics.db
```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The separation in arcminutes between the stored and the SIMBAD position. The camera's field is 96 arcmin (1.60 degrees) across, so the floor of 15 arcmin is about one sixth of the field.
- **Our result:** 2026-10-23, the user's library (56 targets), audited read-only. 21 targets were more than 15 arcmin from their SIMBAD position: M 57 (37.8 arcmin), corrected first, and NGC 2024 (103.1), NGC 6823 (89.1), NGC 6888 (70.8), NGC 1499 (60.7), NGC 7023 (57.4), M 27 (53.2), M 106 (51.0), IC 1805 (49.1), IC 1396 (47.5), NGC 2403 (42.3), M 51 (41.9), M 31 (41.3), M 101 (34.6), NGC 7000 (31.2), Altair (29.4), M 1 (26.9), NGC 2903 (21.4), M 16 (18.1), Albireo (16.8) and Algol (16.7). All 21 were set to their SIMBAD positions by the user's decision the same day, after a backup. The audit ran before the newer checks: on a scratch copy that still holds the old values, the current audit lists 18 of them and not IC 1396, M 31 or M 16; why it leaves those three out was not checked.
- **Verdict:** Not judged.
- **Limits:** One library. Albireo is a double star, and SIMBAD gives its primary. The extended objects NGC 7000 and IC 1805 are framed away from their center on purpose, so some listed targets may be correct.
- **To tune for your setup:** Set the floor to about one sixth of your camera's field across. Run the audit again.
- **Regenerate with:** `astrometricslib/scripts/audit_target_positions.py`.
- **Guarded by tests:** `astrometricslib/scripts/test/test_audit_target_positions.py` and `astrometricslib/pipelines/shared/test/test_target_position.py` check the mechanics, not the values.
- **Raw record:** None kept. The audit prints its list; the 2026-10-23 list is in "Our result" above.

### AST-21

**Expected position residual: centroid noise, pixel phase and the Gaia epoch gap**

- **Claim:** After the Gaia match, part of the distance between a star and its Gaia position is noise the star finder cannot avoid. The centroid part is the Cramér-Rao bound for a Gaussian star, `sqrt(2/pi) n / A` pixels along each axis for a peak `A` over a sky noise `n`, which equals `sqrt(2) FWHM / (2.355 SNR)`. On noisy injected stars the project's star finder scatters 1.04 to 1.27 times that bound at peak over noise 8 to 60 (widths 2, 3 and 4 px), so the bound is a floor about 20 percent low. The pixel-phase part is a table found by injection: 0.092, 0.050, 0.033, 0.027, 0.026, 0.022, 0.014 and 0.008 px per axis at widths 1.5, 1.75, 2, 2.25, 2.5, 3, 4 and 5 px. The Gaia epoch part is never measured, because the cached Gaia stars hold no error columns. On the M 57 stack the Gaia RMS (from the old refit) was 0.200 arcsec over 8,115 stars, and the two parts add in quadrature to 0.115 arcsec (centroid noise 0.090, pixel phase 0.071), so noise alone explains about a third of the squared residual; the rest, 0.163 arcsec in quadrature, is not noise the model knows. The centroid part is a lower bound (the Cramér-Rao limit), and the stack's noise is correlated, which lowers the per-pixel sky noise the bound uses, so the "not noise" remainder is provisional.
- **Settings it supports:**
  - code constant `CRAMER_RAO_PEAK_FACTOR` = sqrt(2/pi) in `astrometricslib/pipelines/astrometry/post_processing/expected_residual.py`. Relation: confirmed by this entry (a theory value; the injection puts the finder at 1.04 to 1.27 times it). <!-- impl: astrometricslib.pipelines.astrometry.post_processing.expected_residual.CRAMER_RAO_PEAK_FACTOR -->
  - code table `PIXEL_PHASE_RMS_PX_BY_FWHM_PX` in the same file. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.astrometry.post_processing.expected_residual.PIXEL_PHASE_RMS_PX_BY_FWHM_PX -->
- **Status:** Partly measured. The bound and the table were checked on injected stars only (a Gaussian star, white noise, a star finder kernel matched to the star). On real data there is one stack (M 57), so the comparison with the measured residual has no replicate.
- **Data you need:** For the injection, nothing. For the comparison with the measured residual, a solved stack with at least 40 Gaia-matched stars.
- **Procedure:**
  1. Inject pixel-integrated Gaussian stars at random positions, with and without noise, and find them with `find_sources_above_background`. <!-- impl: astrometricslib.pipelines.shared.star_finding.find_sources_above_background -->
  2. Compare the scatter of the found centroids with `centroid_error_per_axis_px` <!-- impl: astrometricslib.pipelines.astrometry.post_processing.expected_residual.centroid_error_per_axis_px --> after removing the pixel-phase part in quadrature.
  3. Run the astrometry stage on a stack and read the four `astrometry.expected_*` rows beside `astrometry.gaia_match_rms_arcsec`.

```python
from astrometricslib import Astrometrics

astrometrics = Astrometrics()
astrometrics.processing.astrometry.run(astrometrics.targets.get("M 57"))
for metric in (
    "astrometry.gaia_match_rms_arcsec",
    "astrometry.expected_centroid_noise_rms_arcsec",
    "astrometry.expected_pixel_phase_rms_arcsec",
    "astrometry.expected_gaia_epoch_error_rms_arcsec",
):
    for row in astrometrics.quality.records.query(metric=metric, target=astrometrics.targets.get("M 57")):
        print(metric, row.status, row.value, row.reason)
```

- **Acceptance criterion:** Not recorded (set after the result).
- **What to look at:** The measured Gaia RMS against the quadrature sum of the two parts. A measured value several times larger is distortion, tilt or a bad match, not noise. The Gaia epoch part is missing, so the sum is a lower bound.
- **Our result:** 2026-10-23, injection (`science/s5/pixel_phase.py` and `science/s5/centroid_noise.py` in the session's scratch folder). Pixel phase, noise-free, 800 stars per width, rms per axis (x, y): 1.5 px 0.090, 0.094; 1.75 px 0.049, 0.051; 2 px 0.033, 0.034; 2.25 px 0.027, 0.028; 2.5 px 0.026, 0.026; 3 px 0.022, 0.021; 4 px 0.014, 0.015; 5 px 0.009, 0.008; the means were within 0.006 px of zero. Noisy stars, rms centroid error with the pixel part removed, over the bound (ratio): width 2 px, peak over noise 8, 15, 30, 60: 1.14, 1.09, 1.04, 1.08; width 3 px: 1.20, 1.17, 1.10, 1.09; width 4 px: 1.27, 1.26, 1.26, 1.19. At peak over noise 120 the pixel part dominates and the ratio is not meaningful. Real stack: the M 57 library stack of the scratch copy (star width 2.44 px, 1.9185 arcsec per pixel), rerun on 2026-10-24 with the table that includes 1.75 and 2.25 px (`science/s5/run_astrometry_stage.py`): Gaia refit RMS 0.1998 arcsec before 0.2530, 8,115 stars; expected centroid noise 0.0905 arcsec over the same stars; expected pixel phase 0.0713 arcsec; the Gaia epoch part not measured. Quadrature sum of the two parts 0.115 arcsec, 0.58 of the measured RMS (0.33 of its square). Sample: 8,115 stars; one stack.
- **Verdict:** Not judged.
- **Limits:** A Gaussian star and white noise; real stars have wings, a field varies in width, and the stack's noise is correlated (see STK-38), which lowers the per-pixel sky sigma and makes the noise term too small, so the part of the residual called "not noise" is provisional. The centroid part is a lower bound by construction (the Cramér-Rao limit). The noise is the sky's only, so a star bright enough for its own photon noise to matter is placed worse than the bound. Faint stars use the star finder's peak, which is biased up by noise. The pixel-phase table was found with a finder kernel equal to the star width. One-shot-color frames are searched on a binned copy and get no value. The Gaia epoch part is never measured.
- **To tune for your setup:** Rebuild the pixel-phase table with `science/s5/pixel_phase.py` if the star finder or its kernel changes. Nothing else needs tuning.
- **Regenerate with:** The scripts named above, run through the session's real-run wrapper; no script in `astrometricslib/scripts/`.
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/post_processing/test_expected_residual.py` (the bound by hand, the finder against the bound on noisy stars, the table against the finder on noise-free stars, missing inputs, the rows), `astrometricslib/pipelines/astrometry/test/processing/test_gaia_match.py` (the matched stars and their peak over noise) and `astrometricslib/pipelines/astrometry/test/pre_processing/test_background_noise_report.py`.
- **Raw record:** None kept.

### AST-22

**The same-star radius of 3 arcsec for a star known only by position**

- **Claim:** A position-only row (a star saved as `FIELD_J...` because no catalog named it) within 3 arcsec of a Gaia DR3 star, or of another star, is the same star. Of 247,678 position-only rows, 99,103 lie within 3 arcsec of a cached Gaia star, against 4,218 when every position is moved 30 arcsec north (the chance count). Beyond 3 arcsec the chance count grows faster than the real one. Pairs of position-only rows level off at the same radius.
- **Settings it supports:**
  - code constant `POSITION_ONLY_SAME_STAR_RADIUS_ARCSEC` = 3.0 in `astrometricslib/pipelines/shared/catalog_star_identity.py` (changing it means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.shared.catalog_star_identity.POSITION_ONLY_SAME_STAR_RADIUS_ARCSEC -->
  - The 1 arcsec radius at which the cleanup script gives a named row without a stored Gaia number the number of the nearest cached Gaia star (`NAMED_STAR_GAIA_RADIUS_ARCSEC` in `astrometricslib/scripts/reconcile_position_only_star_catalog.py`). Relation: derived from this entry. <!-- impl: astrometricslib.scripts.reconcile_position_only_star_catalog.NAMED_STAR_GAIA_RADIUS_ARCSEC -->
  - The factor of 2 in flux beyond which two rows with light-curve points at the same times are two stars, so the cleanup script does not merge them (`SAME_FRAME_FLUX_RATIO_LIMIT` in the same script). Relation: derived from this entry. <!-- impl: astrometricslib.scripts.reconcile_position_only_star_catalog.SAME_FRAME_FLUX_RATIO_LIMIT -->
- **Status:** Measured. On a copy of our star catalog and our Gaia cache.
- **Data you need:** A star catalog with position-only rows, and a Gaia cache (downloaded tiles) covering the same fields.
- **Procedure:**
  1. Read the position of every position-only row from the star table, and every cached Gaia star with its proper motion (internal functions, not part of the public API; may change). <!-- impl: astrometricslib._internal.drivers.catalog_store.stars_in_tiles -->
  2. Move each Gaia position from epoch 2016.0 to 2026.0 by its proper motion.
  3. Count the rows whose nearest Gaia star is within 1, 2, 3, 4, 5 and 10 arcsec. Repeat with every row moved 30 arcsec north; that count is the chance matches.
  4. Count the pairs of position-only rows within 1, 2, 3 and 5 arcsec of each other.

```python
import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord

from astrometricslib import Astrometrics
from astrometricslib._internal.drivers.catalog_store import stars_in_tiles
from astrometricslib._internal.drivers.sky_tiles import healpix_pixels_of_points

astrometrics = Astrometrics()
rows = [s for s in astrometrics.stars.query(text="FIELD_J") if s.id.startswith("FIELD_J")]
ra = np.array([s.right_ascension for s in rows])
dec = np.array([s.declination for s in rows])
tiles = sorted(set(healpix_pixels_of_points(7, ra, dec).tolist()))
gaia = stars_in_tiles(astrometrics.config, tiles, 99.0, include_proper_motion=True)
g_ra = np.array([g[1] for g in gaia]) + np.nan_to_num(
    np.array([g[5] or 0.0 for g in gaia])
) * 10 / 3.6e6 / np.cos(np.radians([g[2] for g in gaia]))
g_dec = np.array([g[2] for g in gaia]) + np.nan_to_num(np.array([g[6] or 0.0 for g in gaia])) * 10 / 3.6e6
catalog = SkyCoord(g_ra * u.deg, g_dec * u.deg)
for shift in (0.0, 30.0):
    _, separation, _ = SkyCoord(ra * u.deg, (dec + shift / 3600) * u.deg).match_to_catalog_sky(catalog)
    print(shift, [int(np.sum(separation.arcsec <= r)) for r in (1, 2, 3, 4, 5, 10)])
```

- **Acceptance criterion:** The radius keeps most real matches (the count minus the chance count) while the chance count stays a small share of the matches.
- **What to look at:** The real-minus-chance count against the radius, and the chance share.
- **Our result:** 2026-11-20, a copy of the library catalog (292,287 rows, 247,678 position-only) and the Gaia cache (1,212,451 stars). Within 1, 2, 3, 4, 5 and 10 arcsec of a cached Gaia star: 44,079, 80,899, 99,103, 107,959, 112,888 and 123,215 rows; chance counts 502, 1,949, 4,218, 7,155, 10,620 and 35,382. Real minus chance: 43,577, 78,950, 94,885, 100,804, 102,268 and 87,833. At 3 arcsec the chance share is 4.3 percent and 93 percent of the real matches at 5 arcsec are kept; at 5 arcsec the chance share is 9.4 percent. In 5,028 rows a second Gaia star is also within 3 arcsec; the cleanup takes the nearest only when the next is at least twice as far. Pairs of position-only rows within 1, 2, 3 and 5 arcsec: 44,927, 74,496, 83,762 and 88,185. For a named row, the chance count at 1 arcsec is 0.2 percent of rows. Of the rows the cleanup would merge, 3,371 groups hold two light curves with points at the same times (102,488 such points). The median flux ratio there had its middle half from 0.82 to 0.99 (two runs that measured one star) and its 5th percentile at 0.22 (a neighbor). Rows already named by a Gaia number lie a median 0.92 arcsec from their own Gaia star (90th percentile 6.2 arcsec), because their saved position is the one measured on an image. The star table is the only place that refers to star ids: the quality rows name frames, stacks and runs, and no target record holds a star id (searched on the same copy).
- **Verdict:** Pass.
- **Limits:** One catalog from one camera at about 1.9 arcsec per pixel. The chance count assumes the sky 30 arcsec away is as crowded. In a crowded field (a globular cluster core) a 3 arcsec radius can join two real stars. A position-only row more than 3 arcsec from its Gaia star (a poor plate solution) is not matched.
- **To tune for your setup:** Run the procedure and choose the radius where the chance count starts to grow faster than the real one, about 1.5 times your pixel scale.
- **Regenerate with:** The procedure above. `astrometricslib/scripts/reconcile_position_only_star_catalog.py` (dry run by default) lists the merges this radius makes.
- **Guarded by tests:** `astrometricslib/test/test_reconcile_position_only_star_catalog.py` and `astrometricslib/pipelines/shared/test/test_star_recording_identified_reconciliation.py` check the merges at this radius, not the radius.
- **Raw record:** None kept.

### AST-23

**Choosing the local plate solver: solve-field against Siril's own solver**

- **Claim:** On 28 frames and stacks of M 13 and M 31 from two cameras, Siril's own plate solver solved every frame that carried a position hint, also with the hint 2° or 5° off. Its solutions lie closer to Gaia DR3 than those of solve-field (the local solver of astrometry.net that the app runs), and it solves in about a fifth of the time. It cannot solve a frame with no position, which solve-field can. ASTAP was not tested. On these results the user chose Siril's own solver as the local solver.
- **Settings it supports:**
  - The removal of solve-field and of its settings (`index_path`, `autoindex` and `cpulimit` in `[Processing.Astrometry.Local Solver]`), of its blind retry and time-limit cut-off, of its widening of the scale window and of the minimum of 10 stars for a local solve (AST-13, a removed register entry). Relation: derived from this entry. A settings file that still holds the old keys loads; nothing reads them.
  - The search radius of 2° around the header position that the pipeline passes to the solver (a literal in `StarIdentifier`, `astrometricslib/pipelines/astrometry/processing/star_identifier.py`; changing it means editing the code). Relation: sanity check only. Hints 2° off still solved with both solvers; solve-field cannot solve a hint 5° off within it. <!-- impl: astrometricslib.pipelines.astrometry.processing.star_identifier.StarIdentifier -->
  - The retry focal lengths of the app's Siril solve (0.8, 1.25, 0.64 and 1.5625 of the header's, after the header's own, in that order) and its 60 s limit for one run, `FOCAL_LENGTH_RETRY_FACTORS` and `SOLVE_TIMEOUT_SECONDS` in `astrometricslib/_internal/drivers/siril/astrometry/plate_solve.py`. The attempts together share one time limit, the caller's (60 s when it names none), and only a run in which Siril found no match is retried; the 60 s cut of one run is the same value. Relation: sanity check only. The extra Siril cases below (10% too long and 20% too short solved, 20% too long failed) and the app check after them agree with the steps of 0.8 and, in the other direction, 1.25 (the inverse of 0.8), but no step size was tuned. The longer factors 1.25 and 1.5625 were added on 2026-11-28, after the app check showed that a header focal length 26% too short failed; they have not been run on a real frame. The order puts each shorter factor before its longer twin, because a header that is too long (a zoom lens's longest value) is the case seen most. <!-- impl: astrometricslib._internal.drivers.siril.astrometry.plate_solve.FOCAL_LENGTH_RETRY_FACTORS --> <!-- impl: astrometricslib._internal.drivers.siril.astrometry.plate_solve.SOLVE_TIMEOUT_SECONDS -->
  - The 60 s limit for the photometry batch's solve of a session's reference frame, the literal `solve_timeout` in `astrometricslib/pipelines/photometry/batch.py`. It is the total for the five focal-length tries above. Relation: sanity check only. A frame that fails every try costs about 5 s per failed try in the app check below, about 25 s for five, so 60 s leaves more than twice that. A solve that fails is skipped, so the limit only decides how long the batch waits.
- **Status:** Partly measured. Two targets, 28 frames and stacks from two cameras, one Linux computer, one run per frame and mode; ASTAP and Windows were not tested, and Siril ran from the study scripts. The app's own Siril solve (`SirilPlateSolveDriver`) was run on one real frame and the retry on four header focal lengths; see the app check below.
- **Data you need:** Light frames whose headers carry a pointing hint (`RA`, `DEC`, `FOCALLEN`, `XPIXSZ`), from each camera and optic you use. Include the poor frames a night gives (trailed, short, through a grating, off target) and a stack or two. To rerun the solve-field half you need solve-field with its index files, and the commit before it was removed (62906cee). You also need Siril 1.4 with its local Gaia astrometry catalog, and a Gaia tile cache that covers the fields to G = 16 with proper motions.
- **Procedure:** The scripts are in `build/agent_tools/plate_solver_study/`; its README gives the commands. solve-field and the project's Gaia refit are no longer in the app, so the scripts that call them need the commit before their removal (62906cee). Each script writes only inside a study folder given on the command line and refuses a folder inside the library.
  1. Copy the frames out of the library and remove their plate solutions (the sky map and SIP distortion cards), keeping the hint cards (`prep_frames.py`).
  2. Run solve-field once per frame with the command line the app's driver builds: `--downsample 2 --uniformize 0`, the pipeline's scale window (5% each side of the header scale) widened by 0.8 and 1.2, `--radius 2` around the hint, `autoindex` and `cpulimit 300`. A blind run passes no position and no scale. The app's blind retry is not run, so each mode is one attempt (`run_solvers.py`). The driver's fit statistics come from an internal function.
  3. Run Siril 1.4 headless and offline, `siril-cli -o -i <private settings file> -s <script>`, with the script `load <frame>`, `platesolve <ra>,<dec> -focal=<FOCALLEN> -pixelsize=<XPIXSZ> -force -noflip` and `save`. The private settings file is a copy of the user's Siril settings with `update_default_scale=false`. Siril's other astrometry settings stay as the user had them: SIP order 3, a near-search radius of 10°, a scale range of 20% and a 30 s limit. A blind run gets a copy of the frame with no `RA`, `DEC`, `OBJCTRA` or `OBJCTDEC` card (`run_solvers.py`).
  4. Judge every solution with the project's own code (`judge.py`). Detect the stars with `SourceDetector`, refine each center with photutils' `centroid_2dg` and measure the star width with `measure_fwhm_from_data`. Read the Gaia DR3 stars brighter than G = 16 from a copy of the Gaia tile cache and move them to `DATE-OBS`. Then run the AST-01 check (stars matched within 2 arcsec, the constant shift and the scatter about it) and the Gaia refit of [AST-02](#ast-02), `refine_wcs_with_gaia`, which reports the solution's RMS against Gaia before and after the refit. Divide that RMS by the star width and compare it with the [AST-04](#ast-04) limit of half the star width. These are internal functions, not part of the public API, and may change. <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection.SourceDetector --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.measure_fwhm_from_data --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_field_matching.propagate_gaia_positions --> <!-- impl: astrometricslib._internal.drivers.catalog_store.stars_in_tiles -->
  5. Compare the two solutions of each frame: the center, the local scale, rotation and parity (taken from the full mapping, SIP terms included, by finite differences 50 pixels each side of the image center) and the largest sky difference over a 5 by 5 grid of pixels (`judge.py`).
  6. Time ten hinted solves in a row on ten M 31 frames, as mount centering runs them: Siril in one session, Siril in ten separate runs and solve-field in ten separate runs (`centering_timing.py`).
  7. Run the extra Siril cases on one ZWO frame and one Nikon frame (`extras.py`), and join everything into one table (`summarize.py`).

```bash
cd build/agent_tools/plate_solver_study
python prep_frames.py --library <library folder> --study <study folder>
python run_solvers.py --study <study folder> solve-field
python run_solvers.py --study <study folder> siril --siril-settings-source <the user's Siril settings file>
python judge.py --study <study folder> --gaia-cache <the app's catalog_cache.db>
python centering_timing.py --study <study folder>
python extras.py --study <study folder>
python summarize.py --study <study folder>
```

- **Acceptance criterion:** Not recorded (set after the result). The study compared the two solvers side by side and set no limit in advance.
- **What to look at:** The solve rate in each hint mode. The RMS of each solver's own solution against Gaia before any refit, in arcseconds, and that RMS as a fraction of the star width; lower is better. The constant shift in pixels; above about a tenth of a pixel the solution is offset as a whole (AST-01). The Siril minus solve-field differences of center, scale, rotation and parity. The wall-clock time of one solve and of ten solves in a row, and the disk space of each solver's star data.
- **Our result:** 2026-11-27. Code version: commit 1257e980 for the project's measuring code and the app's solve-field command line. solve-field 0.98 (the Ubuntu `astrometry.net` package) with the 4200-series and Tycho-2 index files; Siril 1.4.5 (Flatpak) in offline mode with its Gaia DR3 astrometry catalog `siril_cat_healpix8_astro.dat`. Sample size: 28 frames and stacks.

  - M 13, ZWO ASI 533MM Pro on the 405 mm Apertura 75Q, 10 frames of 30 s: 6 luminance frames of 2026-05-24 (one of them trailed and set aside), 2 grating frames of the same night and 2 frames of 2026-01-11.
  - M 31, the same camera and optic, 10 frames of 2026-11-05: one each of 20 s, 30 s and 120 s, six of 60 s, and one 60 s frame set aside as off target.
  - M 13, Nikon D5300 color camera (raw, with its RGGB color filter pattern), 5 frames of 30 s: 2 of 2023-04-28 and 3 of 2023-05-14. The lens is a Nikkor 75 to 300 mm zoom, which the headers record as 300 mm.
  - Three stacks: the ZWO luminance stacks of M 13 and M 31 and the Nikon color stack of M 13.

  Uncertainty: each number is a median over frames, with the smallest and largest value; no confidence interval was estimated. Data split: no value was tuned on these frames, so the in-sample or held-out question does not arise.

  **Table A.** Solve rate by hint mode, solved of tried.

  | Hint | solve-field | Siril |
  | --- | --- | --- |
  | The header position and scale | 28 of 28 | 28 of 28 |
  | None (blind) | 28 of 28 | 0 of 28 |
  | Position 2° north of the header's | 28 of 28 | 28 of 28 |
  | Position 5° north of the header's | 0 of 4 tried | 28 of 28 |

  Siril's solver needs a position: with none it stops with "no target coordinates passed". solve-field searches 2° around the hint, so a hint 5° off lies outside its search by construction. The four such runs took 60 to 270 s each before failing; only four were tried, because each takes minutes. In the app the blind retry follows such a failure; the blind runs here took a median of 6.7 s (4.5 to 14.2 s). Siril found every 5° error with its near search, which moved the solution 294 to 308 arcmin from the hint.

  **Table B.** Position accuracy of the hinted solutions against Gaia DR3, median (smallest to largest). The RMS is that of the solver's own solution, before any refit.

  | Frames | Solver | RMS against Gaia | Constant shift | Scatter about the shift | RMS / star width |
  | --- | --- | --- | --- | --- | --- |
  | ZWO frames (20) | solve-field | 0.67 arcsec (0.53 to 1.92) | 0.16 px (0.09 to 0.51) | 0.41 arcsec | 0.16 (0.11 to 0.48) |
  | ZWO frames (20) | Siril | 0.24 arcsec (0.12 to 0.31) | 0.026 px (0.019 to 0.034) | 0.15 arcsec | 0.053 (0.033 to 0.074) |
  | Nikon frames (5) | solve-field | 4.85 arcsec (4.71 to 6.85) | 0.11 px (0.03 to 0.20) | 1.33 arcsec | 0.43 (0.28 to 0.63) |
  | Nikon frames (5) | Siril | 1.44 arcsec (1.40 to 1.75) | 0.038 px (0.021 to 0.132) | 0.70 arcsec | 0.12 (0.09 to 0.13) |
  | ZWO stacks, M 13 and M 31 | solve-field | 0.54 and 0.71 arcsec | 0.10 and 0.26 px | 0.33 and 0.37 arcsec | 0.13 and 0.18 |
  | ZWO stacks, M 13 and M 31 | Siril | 0.096 and 0.077 arcsec | 0.026 and 0.022 px | 0.048 and 0.035 arcsec | 0.022 and 0.020 |
  | Nikon stack | solve-field | 5.82 arcsec | 0.15 px | 1.09 arcsec | 0.47 |
  | Nikon stack | Siril | 0.95 arcsec | 0.055 px | 0.33 arcsec | 0.076 |

  Siril fits a third-order SIP distortion to a median of 458 matched stars (102 to 1018) on the ZWO frames; solve-field fits a second-order one to a median of 20.5 (11 to 45). The Gaia refit brought solve-field's ZWO solutions to a median of 0.28 arcsec (0.17 to 0.35) and was applied to all 20. On Siril's ZWO solutions it was never applied, because its result (median 0.28 arcsec) did not fit Gaia better than Siril's own. On the Nikon frames and stack the refit was refused for both solvers, because it would have moved the field by more than its 30 arcsec limit. Two of the five Nikon solutions of solve-field sit above half the star width before the refit (0.63 and 0.51); Siril's largest is 0.13.

  The poor frames solved with both solvers with the header hint and the 2° hint, and with Siril also with the 5° hint: the trailed frame, both grating frames, the 20 s frame and the off-target frame. Siril's RMS against Gaia on them was 0.14 to 0.31 arcsec, solve-field's 0.53 to 0.73 arcsec.

  **Table C.** Siril minus solve-field, hinted solutions: median size of the difference (largest).

  | Frames | Center | Scale | Rotation | Parity | Largest sky difference on a 5 by 5 grid |
  | --- | --- | --- | --- | --- | --- |
  | ZWO frames (20) | 0.46 arcsec (0.94) | 0.021% (0.030%) | 0.008° (0.012°) | Same on all | 2.8 arcsec (5.3), 1.5 px (2.7) |
  | ZWO stacks, M 13 and M 31 | 0.29 and 0.73 arcsec | 0.021% and 0.007% | 0.010° and 0.008° | Same | 3.1 and 2.7 arcsec |
  | Nikon frames (5) | 4.5 arcsec (5.3) | 0.28% (0.40%) | 0.017° (0.026°) | Same on all | 238 arcsec (248), 87 px (91) |
  | Nikon stack | 4.2 arcsec | 0.39% | 0.003° | Same | 164 arcsec, 60 px |

  On the ZWO frames the two solutions agree to well under a pixel at the center and to under 3 px everywhere. On the Nikon field they part near the edges by up to 91 px. Table B shows which one fits there: under solve-field's solution 39 to 89 stars per Nikon frame lie within 2 arcsec of a Gaia star, under Siril's 367 to 709. The Nikon scale solved at 2.737 arcsec/pixel (solve-field) and 2.747 arcsec/pixel (Siril), against 2.675 from the header, which is a focal length of 292 to 293 mm. That is expected of the zoom lens, not an error.

  **Table D.** Wall-clock time, median (smallest to largest). Siril's times include starting its Flatpak; Siril's own reported run time on the ZWO frames was a median of 0.32 s.

  | Case | solve-field | Siril |
  | --- | --- | --- |
  | One hinted solve, ZWO frame | 2.8 s (2.0 to 4.3) | 0.56 s (0.52 to 0.84) |
  | One hinted solve, Nikon frame | 3.9 s (3.8 to 4.2) | 1.30 s (1.26 to 1.31) |
  | One solve, hint 2° off, all 28 | 3.9 s (2.0 to 5.4) | 1.56 s (1.34 to 1.79) |
  | One solve, hint 5° off, all 28 | Failed after 60 to 270 s (4 tried) | 1.59 s (1.50 to 2.57) |
  | Ten centering solves, separate runs | 39.7 s, 10 solved | 6.0 s, 10 solved |
  | Ten centering solves, one Siril session | Not applicable | 3.1 s, 10 solved |

  Disk space: the installed solve-field index files take 458 MB (the 4200 series 160 MB, the Tycho-2 series 298 MB), and the app points solve-field at the whole folder. These runs solved with Tycho-2 indexes 08 to 12 and index 4211. Siril's Gaia astrometry catalog takes 1,521 MB.

  The extra Siril cases, on one M 31 ZWO frame and one M 13 Nikon frame: a focal length 20% too long failed on both (the near search over 10° found nothing); 20% too short and 10% too long solved on both. With the near search turned off (`-radius=0`), positions 0.5° and 1° off solved on both and 2° off only on the wider Nikon field. A position about 20° off solved with `-radius=30` in 5.9 s (ZWO) and 2.7 s (Nikon); radii of 50° and more were rejected as invalid arguments (tried on the ZWO frame only). `-downscale` solved on both. The same command run twice gave identical solution cards on both frames.

  Before the study the user's own Siril settings held a focal length of 292.6 mm and a pixel size of 3.89 µm, the values of a Nikon solve. Siril writes each solve's focal length and pixel size into those settings when `update_default_scale` is true, which is why the study gave Siril a private copy.

  **App check, 2026-11-28.** The app's own Siril solve (`solve_image` in `astrometricslib/_internal/drivers/siril/astrometry/plate_solve.py`, run through a private settings file in a scratch folder, offline, with the local Gaia catalog) on one copy of the M 13 frame `M_13_Light_Luminance_019` (ZWO ASI 533MM Pro, 405 mm). With the header focal length it solved in 2.4 s in all: Siril detected 454 stars and matched 381, with spreads of 0.164 and 0.183 arcsec on the two axes. Their combination, 0.246 arcsec, is what the app reports as the fit residual; it is close to the study's 0.24 arcsec median against Gaia on the ZWO frames, but this is one frame and the two numbers were not compared star by star. With the header focal length set to 500 mm (23% too long) the first attempt failed and the second, at 400 mm, solved to the same solution (5 s). At 700 mm (73% too long) the first two attempts (700 and 560 mm) failed and the third (448 mm) solved (15 s), each failed attempt taking about 5 s. At 300 mm (26% too short) it failed after all three attempts (300, 240 and 192 mm), as the retry then only shortened the focal length. The longer retries (1.25 and 1.5625) were added after this check. The user's own Siril settings were not read as the scratch folder held a made-up settings file.

  **Decisions.** The user made these on 2026-11-27, on these results:

  1. Siril's own plate solver is the local solver for image astrometry and for mount centering.
  2. A frame with no usable position, which Siril cannot solve, goes to the online astrometry.net service.
  3. The app always runs Siril with a private settings file and `update_default_scale=false`, so the user's own Siril settings never change.
  4. The app always passes `-noflip`, so Siril does not flip the image to match the sky.
  5. ASTAP was not tested, because the user chose not to install it. This is a decision, not a measurement.
- **Verdict:** Not judged.
- **Limits:** Two targets, both in the northern sky near declination +36° and +41°, and one computer running Linux; Windows was not tested. Siril ran from the study scripts, so the app's own Siril driver has been checked on one frame only (the app check above), not on the M 31 frames, the Nikon frames or Windows, and not on a frame sent online. The longer retry factors were not run on a real frame, and a frame with a header position that Siril fails is reported as not solved: nothing else is tried. Each frame and mode ran once; only the extra cases repeated a solve, on two frames. solve-field's 5° case ran on 4 frames, and the app's blind retry and online fallback were not run. The Gaia check reads the cached stars to G = 16, so an error common to Gaia and both solvers would not show. The centering times cover the solve only, not the slew or the exposure. The study's star-width fraction after the refit uses the refit's RMS even where the refit was not applied, so Table B gives the fraction before the refit. The frame copies were deleted after the study, so a rerun starts at step 1.
- **To tune for your setup:** Run the study on your own frames, one camera and optic at a time. If Siril fails on a frame whose hint is right, check `FOCALLEN` and `XPIXSZ` in its header: Siril accepts a scale error up to its scale range (`percent_scale_range` in its astrometry settings, 20% here), and a focal length 20% too long failed here. If your pointing errors exceed Siril's near-search radius (`radius`, 10° here), raise it. For a wide field with strong distortion, compare the Nikon rows of Tables B and C.
- **Regenerate with:** The scripts in `build/agent_tools/plate_solver_study/`, in the order of the procedure; their README gives each command. `summarize.py` prints every number above from the study folder's `out/` files.
- **Guarded by tests:** `astrometricslib/_internal/drivers/siril/test/test_siril_plate_solve.py` (the command, the inputs read from header and hints, the fit numbers, the retry order, a blind frame never started in Siril, and one real solve of the M 13 sample frame, marked `golden`) and `test_siril_plate_solve_driver.py` (Siril tried first, the online path for what Siril cannot solve, the choice of driver).
- **Raw record:** Not in the repository. The study folder's `out/` folder on the observatory computer (`~/.cache/astrometrics/solver-study/out/`) holds `results.csv`, `results.json`, `runs.jsonl`, `judge.jsonl`, `compare.jsonl`, `centering_timing.json`, `extras.json`, `manifest.json`, the saved solutions and every run's log.

### AST-24

**Plate solutions for spectral stacks**

- **Claim:** Spectroscopy names a star only with a plate solution, and 15 of the 17 spectral stacks in the user's library get one without the mount's position. 11 borrow the solution of the target's solved normal stack of the same camera and optic. 4 solve on their own with Siril (Alhena, Alcor, Aldebaran and Mars). Sirius and Arcturus get neither, so spectroscopy skips them with a status ("needs astrometry"), not an error, until the user takes a normal stack of them. A planet gets no star name by design. The user chose this on 2026-11-28 over keeping the mount-position naming of [AST-09](#ast-09).
- **Settings it supports:** None. The entry backs the removal of the center-star naming and its limits (retired [AST-09](#ast-09) and [AST-D14](#design-estimates)); no value is tuned from it.
- **Status:** Partly measured. One day, 17 stacks of one camera and optic, run on a copy of the library.
- **Data you need:** The spectral stacks of your targets and, for each, the target's normal (non-spectral) stack from the same camera and optic, solved by astrometry. The stacks must carry `INSTRUME` and `FOCALLEN` in their headers.
- **Procedure:**
  1. For each spectral stack, ask which solution it would be read with. The first source is the solved normal stack of the same camera and focal length, the second the spectral stack's own header solution when it is marked plate solved. <!-- impl: astrometricslib.pipelines.shared.target_center_hint.resolve_spectral_stack_solution -->
  2. For a stack that has neither, run astrometry on the spectral stack itself (`processing.astrometry.run(target, path)`) and note whether Siril solves it, its matched-star count and its fit residual, and the RMS against Gaia from the run's quality summary.
  3. Run spectroscopy (`processing.spectroscopy.run`) and read which star came out first and whether the target's own star is named. A stack with no solution must come back skipped.
- **Acceptance criterion:** Every spectral stack ends with a solution, or is skipped with a stated reason and one job warning.
- **What to look at:** The solution source of each stack (borrowed, own, none). For an own solve, the matched-star count and the residual in arcseconds. The reason Siril gives for each failure. Whether the target's own star is named.
- **Our result:** 2026-11-28, on a copy of the library, branch `182-plate-solver-trade-study` (commit ec546f39). ZWO ASI 533MM Pro on the 405 mm Apertura 75Q, 17 spectral stacks. Siril ran only through the app's driver.

  | Source | Stacks |
  | --- | --- |
  | Borrowed from the solved normal stack | Navi, Alnath, Deneb, Mirach, Schedar, Mirfak, Albireo, Vega, M 13, M 27, M 57 |
  | Own solve with Siril | Alhena (372 stars matched, fit 0.20 arcsec, Gaia RMS 0.38 arcsec), Alcor (179; 0.31; 0.45), Aldebaran (118; 0.29; 0.41), Mars (71; 0.23; 0.54, flag `gaia_depth_exceeded`) |
  | None | Sirius, Arcturus |

  Sirius and Arcturus have no normal stack and Siril fails on their own stacks, and on single grating frames of each, with the same reasons. Sirius: no solution from the header position, which was right to within 25 arcsec, or at 4 other focal lengths (64% to 156%); the stack holds 20 frames of 2 s, 32% of its pixels are zero, and it has almost no stars besides the bright trails. Arcturus: fewer than the 6 stars Siril needs, because the frame is dominated by the star's trail and glare. Each failure took 14 to 17 s. Own solves took 216 to 282 s on a loaded computer. In the 11 borrowed cases and for Alhena and Alcor the target's own star came out first in spectroscopy; the three extended targets (M 13, M 27, M 57) are named through the extended-source path. Aldebaran solved, but its zero order, the target's own star, was not detected and so not named. Mizar, in the field of Alcor, was not named either. Both had one cause, fixed on the same day ([AST-25](#ast-25)); after the fix both are named. The mount-position naming that existed on that day named Sirius (at pixel 1352, 1529 of the stack) and nothing on Arcturus.
- **Verdict:** Fail. 15 of 17 stacks get a solution; Sirius and Arcturus do not. The user accepted the two skips on 2026-11-28.
- **Limits:** One camera and optic, one day, a copy of the library. The borrowed stacks' own fit was not measured again. The Gaia archive was down for maintenance during the run; the Gaia RMS came from cached tiles. A longer exposure of a bright star, or a normal stack, may let Siril solve it; that was not tried.
- **To tune for your setup:** Nothing is tuned. Take a normal stack of every spectral target, or a spectral stack with more faint stars, so that a solution exists.
- **Regenerate with:** The scripts in `~/.cache/astrometrics/phase_e_copy/spectral_scripts/` on the observatory computer (not in the repository): `prepare_copy.py`, `list_stacks.py`, `solve_one.py` and `name_check.py`, run through `build/agent_tools/realrun.sh` on a copy of the library.
- **Guarded by tests:** `astrometricslib/pipelines/test/test_stage_prerequisites.py` checks the borrowed, own and missing solution and the skip with its reason, one job warning and one log line, including a spectral stack that carries only the mount's position.
- **Raw record:** Not in the repository. `~/.cache/astrometrics/solver-study/spectral_solve_check/` on the observatory computer holds `REPORT.md`, `stage1.json`, `solve_<target>.json` and `names_<target>.json`.

### AST-25

**Bright sources too wide for the star finder's kernel**

- **Claim:** The star finder drops a very bright source that is wider than its kernel, because the finder reads the wide, flat top as lopsided and the source fails the roundness window. The zero order of a bright star in a spectral stack is such a source. Looking again at twice the kernel width, for sources whose peak reaches 0.3 of the frame's brightest pixel, finds these sources, and on the 28 stacks measured it added only bright stars.
- **Settings it supports:**
  - code constant `WIDE_SOURCE_KERNEL_FACTOR` = 2.0 times the kernel width, in `astrometricslib/pipelines/astrometry/pre_processing/source_detection.py` (changing it means editing the code). Relation: sanity check only. The Aldebaran zero order passed the finder at 2, 3 and 4 times the 4 px kernel and failed at 1; no other factor was compared on other stacks. <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection.WIDE_SOURCE_KERNEL_FACTOR -->
  - code constant `WIDE_SOURCE_MINIMUM_PEAK_FRACTION` = 0.3 of the frame's brightest pixel, same file. Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection.WIDE_SOURCE_MINIMUM_PEAK_FRACTION -->
- **Status:** Partly measured. 28 stacks of one camera and optic, one day; only the cases below were seen.
- **Data you need:** Stacks with a bright star whose star the finder misses: the spectral stacks of bright stars, or normal stacks of a bright star. At least the stack the finder misses and a set of other stacks to show the second look adds nothing else.
- **Procedure:**
  1. Run the finder as the astrometry run does (`find_unique_stars`) and note the sources near the star that is missing. <!-- impl: astrometricslib.pipelines.astrometry.processing.star_detection.find_unique_stars -->
  2. Run the star finder (photutils `DAOStarFinder`) on the same background-subtracted picture with no sharpness or roundness window, at the frame's kernel and at 2, 3 and 4 times it, and read the sharpness and the two roundness values of the missing source.
  3. On every stack, run the second look (`SourceDetector.detect_bright_wide_sources`) and list the sources it adds with each one's peak as a fraction of the frame's brightest pixel. <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection.SourceDetector.detect_bright_wide_sources -->
  4. Run spectroscopy on the stacks where it added a source and on a sample of the others, and compare the stars named with those before.
- **Acceptance criterion:** The missing source is found; every added source with a peak of 0.3 or more of the brightest pixel is a bright star; no stack gains a source that is not a bright star.
- **What to look at:** The roundness of the missing source at each kernel width against the window of -0.6 to 0.6. The peak fraction of each added source. The names the spectroscopy stage gives, before and after.
- **Our result:** 2026-11-28, on a copy of the library, ZWO ASI 533MM Pro on the 405 mm Apertura 75Q. The Aldebaran spectral stack's zero order (pixel 1507, 1481; peak 0.9 of a frame whose median is 0.0003; half of its peak out to about 6 px; 21 pixels at 0.95 of the maximum) is found by the finder with no window at the 4 px kernel, with roundness 0.64 and 0.56, outside the window of -0.6 to 0.6. At 8, 12 and 16 px it passes with roundness 0.06 or less and sharpness 0.26, 0.42 and 0.62. With the second look the spectroscopy stage names it first: `* alf Tau` (Aldebaran), 63 stars named in all.

  | Stack | Sources the second look added with a peak of 0.3 or more of the brightest pixel |
  | --- | --- |
  | Aldebaran spectral | the zero order, 1.00 |
  | Alcor spectral | Mizar, 0.53 (named `Mizar A` now) |
  | Arcturus spectral | the zero order, 1.00 |
  | M 57 spectral | one bright star, 1.00 |
  | Alnath, Mirach and M 57 normal stacks | one, one and two bright stars, 0.85 to 1.00 |
  | The other 20 stacks | none (the largest added peak was 0.10, the globular cluster core of M 13) |

  Names on 12 other spectral stacks (Alhena, Navi, Alnath, Deneb, Mirach, Schedar, Mirfak, Albireo, Vega, M 13, M 27, M 57) were read again after the change, 5 stars each: the target's own star came out first as before, and the first five names of Alhena, Navi, Alnath, Deneb, Schedar, Mirfak, Albireo and Vega are the same. M 57 gained one star named from its position (`FIELD_J282.5198+33.3620`), the bright star the second look added. Mirach, M 13 and M 27 listed other position-named stars than the first run, though the second look added nothing there. That came from the copy's star table, not the code: run on one snapshot of the table, the code before the second look, the code after it, and the code after it a second time named identical stars (5, 26 and 56) on all three. The second look only adds sources, and the survey lists every stack where it added one at 0.3 or more. Mizar had the same cause as Aldebaran.

  Siril's own star finder (`findstar`, Siril 1.4.5 headless, offline, with the private settings file) was run on the Aldebaran and Alcor spectral stacks and the Alnath, Mirach and M 57 normal stacks, to see whether Siril could replace the second look. With its default settings it found the Aldebaran zero order, the Alnath and Mirach stars, the M 57 spectral star and one of the two M 57 normal-stack stars (within 1.3 px of ours, flagged saturated), but not Mizar (the nearest detection was 155 px away) and not the second M 57 star (25 px away). With `setfindstar -relax=on -sigma=0.5 -roundness=0.3` it found Mizar and the second star too, within 1.2 px, but returned 1,765 stars on the Alcor stack (202 by default) and 13,754 on the M 57 normal stack (7,648 by default). Its saturated flag marks 49 stars on the M 57 normal stack, against the 2 that the second look added, so a rule such as a peak fraction would still be needed to pick the bright wide ones. Each run needs a Siril start (a few seconds) on top of ours.
- **Verdict:** Pass. The missing zero orders are found, and no added source on the 28 stacks is anything but a bright star.
- **Limits:** One camera and optic. A blob wider still (a bloated, saturated star in a long normal exposure) may need a larger factor; the point-source test ([AST-26](#ast-26)) runs after the second look, so an added source must also score as a point source to stay (a saturated one is exempt unless its flat top is wider than 4 star widths), and spectroscopy no longer finds zero orders with the finder; a source wider than the 2 times kernel and flatter than sharpness 0.2 is still missed (a made-up flat blob of 5 px width was). The 0.3 limit lies between 0.10 (a cluster core) and 0.53 (Mizar); nothing was seen in between. The second look adds sources to a normal stack's list when it is re-run (Alnath, Mirach, M 57), so a re-run astrometry of those stacks names one more bright star each.
- **To tune for your setup:** If a bright star is still missed, run steps 1 and 2 on it and raise `WIDE_SOURCE_KERNEL_FACTOR` until it passes. If a cluster core or a galaxy nucleus is taken for a star, raise `WIDE_SOURCE_MINIMUM_PEAK_FRACTION`.
- **Regenerate with:** The scripts in `~/.cache/astrometrics/phase_e_copy/spectral_scripts/` on the observatory computer (not in the repository): `ald_detect.py` (steps 1 and 2), `ald_rescue.py` (step 3) and `fix_name_check.py` (step 4), run through `build/agent_tools/realrun.sh` on a copy of the library.
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/pre_processing/test_bright_wide_sources.py` checks, on a made-up frame, that the plain pass misses a wide bright source, that the second look finds only it, and that a faint wide source is left out. It does not check the two values.
- **Raw record:** Not in the repository. `~/.cache/astrometrics/solver-study/spectral_solve_check/aldebaran/` on the observatory computer holds `ald_detect.json`, `rescue_survey.json`, `rescue_survey2.json` and the `fix_names_<target>.json` files.

### AST-26

**Telling stars from galaxy cores and knots (the point-source test)**

- **Claim:** The star finder reports galaxy cores and knots as stars, and its sharpness and roundness windows cannot tell them apart. Fitting each detection with the image's own star shape, which changes across the image, and scoring the fit residual (`qfit`) and the central-pixel residual (`cfit`) against what a star and a small galaxy give at the detection's signal-to-noise ratio separates them: of detections given probability P, a fraction near P are stars. Dropping detections below P = 0.05 (prior 0.5) removes the listed cores and knots and about 1 percent of the clean stars. A faint detection keeps a probability near 0.5, so there is no signal-to-noise floor.
- **Settings it supports:**
  - code constant `POINT_SOURCE_DROP_PROBABILITY` = 0.05 and `POINT_SOURCE_PRIOR` = 0.5, in `astrometricslib/pipelines/astrometry/processing/point_source_test.py` (changing them means editing the code). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_DROP_PROBABILITY --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_PRIOR -->
  - code constants `POINT_SOURCE_GRID_CELLS_PER_SIDE` = 3, `POINT_SOURCE_MINIMUM_STARS_PER_CELL` = 25, `POINT_SOURCE_MAXIMUM_STARS_PER_CELL` = 40, `POINT_SOURCE_MINIMUM_STARS_FOR_SINGLE_SHAPE` = 40 and `POINT_SOURCE_MAXIMUM_STARS_FOR_SINGLE_SHAPE` = 150, same file. Relation: confirmed by this entry for the 3 by 3 grid and the 40 to 80 stars per cell (4 by 4 was no better); the minimums are not tested. <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_GRID_CELLS_PER_SIDE --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_MINIMUM_STARS_PER_CELL --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_MAXIMUM_STARS_PER_CELL --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_MINIMUM_STARS_FOR_SINGLE_SHAPE --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_MAXIMUM_STARS_FOR_SINGLE_SHAPE -->
  - code constants `POINT_SOURCE_CLEAN_MINIMUM_SIGNAL_TO_NOISE` = 40, `POINT_SOURCE_CLEAN_ISOLATION_FWHM` = 5.5, `POINT_SOURCE_CLEAN_MAXIMUM_PEAK_FRACTION` = 0.5 and `POINT_SOURCE_CLEAN_CONCENTRATION_SIGMA` = 3 (which stars build the shape), same file. Relation: sanity check only; the study chose bright, unsaturated stars at least 15 px (5.5 star widths) from any other detection. <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_CLEAN_MINIMUM_SIGNAL_TO_NOISE --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_CLEAN_ISOLATION_FWHM --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_CLEAN_MAXIMUM_PEAK_FRACTION --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_CLEAN_CONCENTRATION_SIGMA -->
  - code constants `POINT_SOURCE_APERTURE_FWHM` = 2.5, `POINT_SOURCE_RING_FWHM_RANGE` = (3.5, 5.5), `POINT_SOURCE_FIT_BOX_FWHM` = 3.3, `POINT_SOURCE_FIT_APERTURE_FWHM` = 1.1, `POINT_SOURCE_GROUPING_FWHM` = 2.6, `POINT_SOURCE_SHAPE_STAMP_FWHM` = 9.3, `POINT_SOURCE_SHAPE_OVERSAMPLING` = 4 and `POINT_SOURCE_SHAPE_MAXIMUM_ITERATIONS` = 12, same file (sizes in star widths; the study used a 9 by 9 box and a 3 px aperture at a star width of 2.7 px). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_APERTURE_FWHM --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_RING_FWHM_RANGE --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_FIT_BOX_FWHM --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_FIT_APERTURE_FWHM --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_GROUPING_FWHM --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_SHAPE_STAMP_FWHM --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_SHAPE_OVERSAMPLING --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_SHAPE_MAXIMUM_ITERATIONS -->
  - code constants `POINT_SOURCE_LOCAL_BACKGROUND_FWHM_RANGE` = (2.5, 4.5) star widths, `POINT_SOURCE_RESIDUAL_MAXIMUM_ITERATIONS` = 2 and `POINT_SOURCE_RESIDUAL_DETECTION_SIGMA` = 5, same file (the local background of each fit is the median of a ring of that size, and the fit is photutils `IterativePSFPhotometry` in mode `all`: after the first round, sources the residual shows above 5 times the pixel noise are fitted with the detections and are not returned). Relation: derived from this entry (the M 13 study of 2026-11-29 compared these with no local background, background estimators of other kinds, other ring sizes and other group separations; this one kept M 13's loss at 2.25 percent with the cores still dropped). <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_LOCAL_BACKGROUND_FWHM_RANGE --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_RESIDUAL_MAXIMUM_ITERATIONS --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_RESIDUAL_DETECTION_SIGMA -->
  - code constants `POINT_SOURCE_NOISE_QFIT_COEFFICIENT` = 4.4, `POINT_SOURCE_NOISE_LOG_QFIT_SCATTER` = 0.10 dex and `POINT_SOURCE_NOISE_CFIT_COEFFICIENT` = 0.058, same file (what noise alone gives a star: `qfit` times the signal-to-noise ratio about 4.4, `cfit` scatter 0.058 over the signal-to-noise ratio). Relation: derived from this entry (injected stars on the NGC 4438 and M 81 stacks). <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_NOISE_QFIT_COEFFICIENT --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_NOISE_LOG_QFIT_SCATTER --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_NOISE_CFIT_COEFFICIENT -->
  - code constants `POINT_SOURCE_DISK_HALF_LIGHT_RADIUS_RANGE` = (0.1, 1.2) star widths, `POINT_SOURCE_DISK_MINIMUM_AXIS_RATIO` = 0.3 and `POINT_SOURCE_SYNTHETIC_DISK_COUNT` = 1500, same file (the synthetic small galaxies of the extended likelihood). Relation: derived from this entry (the study used 0.1 to 1.1 star widths). <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_DISK_HALF_LIGHT_RADIUS_RANGE --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_DISK_MINIMUM_AXIS_RATIO --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_SYNTHETIC_DISK_COUNT -->
  - code constants `POINT_SOURCE_STUDENT_DEGREES_OF_FREEDOM` = 5, `POINT_SOURCE_SNR_KERNEL_WIDTH_DEX` = 0.13, `POINT_SOURCE_MISMATCH_WINDOW_DEX` = 0.12, `POINT_SOURCE_MISMATCH_MINIMUM_SAMPLES` = 8, `POINT_SOURCE_MISMATCH_NEAREST_SAMPLES` = 30 and `POINT_SOURCE_MINIMUM_NOISE_FRACTION` = 0.5, same file (the Student-t tails, the smoothing of the likelihood tables over signal-to-noise, how the clean stars' shape mismatch is sampled, and the floor of the local noise). Relation: derived from this entry. <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_STUDENT_DEGREES_OF_FREEDOM --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_SNR_KERNEL_WIDTH_DEX --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_MISMATCH_WINDOW_DEX --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_MISMATCH_MINIMUM_SAMPLES --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_MISMATCH_NEAREST_SAMPLES --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_MINIMUM_NOISE_FRACTION -->
  - code constants `POINT_SOURCE_SATURATED_PLATEAU_FWHM_LIMIT` = 4 star widths, `POINT_SOURCE_STAR_WIDTH_STAR_COUNT` = 40 and `POINT_SOURCE_STAR_WIDTH_ISOLATION_KERNELS` = 3.5, same file. Relation: sanity check only. <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_SATURATED_PLATEAU_FWHM_LIMIT --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_STAR_WIDTH_STAR_COUNT --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.POINT_SOURCE_STAR_WIDTH_ISOLATION_KERNELS -->
- **Status:** Partly measured. Three stacks of one camera and optic (the crowded cluster M 13 among them), measured 2026-11-29. A single 60 s frame is checked on the one-shape fallback only, and the Nikon D5300 is not measured.
- **Data you need:** A deep stack with galaxies and its Gaia stars: stars matched to Gaia that lie outside every galaxy outline are the clean stars, and detections inside a galaxy outline that Gaia does not list as stars are the extended sources. NGC 4438 (Markarian's Chain) and M 81, ZWO ASI 533MM Pro on the 405 mm Apertura 75Q.
- **Procedure:**
  1. Run the finder (`find_unique_stars` with `test_point_sources=False`), keep its background-subtracted image (`SourceDetector.last_background_subtracted`) and noise. <!-- impl: astrometricslib.pipelines.astrometry.processing.star_detection.find_unique_stars -->
  2. Call `score_point_sources(image, sources, noise, star_width_px)` with the star width from `measure_star_width`. <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.score_point_sources --> <!-- impl: astrometricslib.pipelines.astrometry.processing.point_source_test.measure_star_width -->
  3. Label the detections with Gaia and the galaxy outlines, and count, at P below 0.05, the clean stars lost (on stars that did not build the shape) and the extended sources removed. Check the listed cores and knots one by one. Check that of detections given P near x, a fraction near x are stars (class-balanced).
  4. Time the call on a 3000 by 3000 image.
- **Acceptance criterion:** Every listed core and knot of NGC 4438 (NGC 4438, NGC 4435, NGC 4388, M 84, M 86, M 87, NGC 4473) is dropped; at most about 1 percent of the clean Gaia stars are lost on NGC 4438 and M 81; the reliability follows the diagonal; the test adds seconds, not minutes, per image.
- **What to look at:** P of each core and knot, the share of clean stars below 0.05 at signal-to-noise ratios from 0 and from 8, the reliability table, and how the star-shape mismatch changes with the grid (single shape, 3 by 3, 4 by 4).
- **Our result:** 2026-11-29. Studies on the NGC 4438 and M 81 stacks (study scripts, not in the repository): a Gaussian width fit and the photutils ePSF fit both caught all nine NGC 4438 cores and knots and lost about 1 percent of clean Gaia stars; `IRAFStarFinder` sharpness and the PSF-to-aperture flux ratio did not separate them. The 3 by 3 grid (`GriddedPSFModel`, 40 to 80 stars per cell) cut the star-shape mismatch by 35 to 40 percent and did not raise the star loss; 4 by 4 was no better out of sample. The fast star model (noise plus the image's own clean stars, no injection) matched the injection-based one within a few points at signal-to-noise ratios of 8 and above. Separation fails below an aperture signal-to-noise ratio of about 8 to 12.

  The library implementation (`point_source_test.py`, local noise from neighboring-pixel differences, extended case from 1500 synthetic disks, correlation between the two variables set to zero) was run on the same two stacks, read-only:

  | Stack | Clean stars below P 0.05 (all S/N, S/N 8 and up) | Extended sources removed (all, S/N 8 and up) | Star shape | Time |
  | --- | --- | --- | --- | --- |
  | NGC 4438 | 0.7 percent, 1.2 percent (of 1896 and 1123) | 63 percent, 77 percent | 3 by 3 grid | about 37 s |
  | M 81 | 0.4 percent, 0.6 percent (of 2493 and 1575) | 49 percent, 75 percent | 3 by 3 grid | about 47 s |

  The clean stars include those that built the shape. All nine NGC 4438 cores and knots have P of 0.003 or less. On M 81 the nucleus, the M 82 core and the NGC 3077 core have P of 0.010 to 0.014 here; the study's fast model had them at 0.06 to 0.09, above the limit. M 81's stack has a patchy star width (2.3 to 3.1 px, an HDR stack; issue #213), so a core on a patch of narrow stars can come out above the limit: this stays a known limit. Of M 81's 51 H II knots at signal-to-noise 8 and up, 88 percent are below 0.05.

  Crowded-field refit, 2026-11-29, on the library copy (`check_a_point_source.py`, the variant that keeps close pairs; `build/agent_tools/realrun.sh`). The first fit (no local background, one round) lost 7.9 percent of M 13's held-out stars and dropped 62 percent of its close pairs, from the cluster's unmodeled light. The study picked a local background (median of a 2.5 to 4.5 star-width ring) and a second round that fits the sources the residual shows (the three settings above). Held-out stars are Gaia stars outside the galaxy outlines that did not build the star shape.

  | Stack | Held-out Gaia stars lost, before and after | Stars with a neighbor within 2 star widths lost | Cores | Dropped inside the galaxy outlines | Time of the tested run |
  | --- | --- | --- | --- | --- | --- |
  | M 13 | 7.9 percent (398 of 5014) to 2.25 percent (113 of 5014) | 62 percent (53 of 85) to 18 percent (15 of 83) | none | none | 39 s to 94 s |
  | NGC 4438 | 1.26 percent (17 of 1345) to 0.82 percent (11 of 1345) | none close | all seven dropped (P 0.000) | 31 to 22 | 37 s to 55 s |
  | M 81 | 1.33 percent (28 of 2102) to 0.90 percent (19 of 2102) | 14 percent (1 of 7), unchanged | M 81, M 82 and both NGC 3077 detections dropped (P 0.018 to 0.028, before 0.012 to 0.021) | 100 to 54 | 48 s to 76 s |

  Fewer stars are dropped in total (M 13 463 to 157, NGC 4438 162 to 145, M 81 146 to 90), so some extended detections that the first fit dropped now stay: the second round can fit a compact extended source as a star plus a neighbor. The cores stay below 0.05 with a smaller margin on M 81. The time is about 1.4 to 2.4 times the first fit. Noise constants: stars made from the image's own star shape (NGC 4438 and M 13 ePSFs, 1500 injected at signal-to-noise 10 to 300 on noise, refitted by the old and by the new fit) gave `qfit` times the signal-to-noise ratio of 3.96 and 4.00 (NGC 4438) and 2.87 and 2.91 (M 13), a log10 `qfit` scatter of 0.063 and 0.061 (NGC 4438) and 0.073 and 0.071 (M 13), and `cfit` times the signal-to-noise ratio scatter of 0.049 and 0.050 (NGC 4438) and 0.059 and 0.059 (M 13). The new fit moved the three noise constants by 1 to 2 percent, so `POINT_SOURCE_NOISE_QFIT_COEFFICIENT`, `POINT_SOURCE_NOISE_LOG_QFIT_SCATTER` and `POINT_SOURCE_NOISE_CFIT_COEFFICIENT` are unchanged. (This injection on white noise gives a lower `qfit` coefficient than the 4.4 of the real stacks, whose noise is correlated; only the change between the fits is used.)
- **Verdict:** Pass for NGC 4438 and M 81. M 13 passes outside its innermost 100 px (2.25 percent of the held-out stars lost, not the 1 percent of the other two stacks); its close pairs and dense core stay a known limit. Not yet measured on the Nikon D5300.
- **Limits:** One camera and optic. The extended sources that remain at P above 0.05 are faint or knot-like; below an aperture signal-to-noise ratio of about 8 to 12 no test separates them. A saturated star is not tested; a saturated source whose flat top is wider than 4 star widths is taken as an extended core and given probability 0. A color frame (searched on a binned copy) is not tested. Asteroid detection, frame measurement, star-width measurement, stacking alignment and live centering use the raw finder. In a crowded field the unresolved light of the cluster is not modeled: the fit uses a local background and fits the sources its residual shows, and still loses 2.25 percent of the held-out stars of M 13, 18 percent of the stars with a neighbor within 2 star widths there, and 8 to 13 percent in the innermost 100 px of the core (a known limit). A barely extended disk (half-light radius near 0.35 star widths) can be fitted as a star plus a residual source, so a few compact galaxies stay (2 of 12 synthetic disks in the unit test). When the test cannot run (too few clean stars, a failed fit), every detection is kept at 0.5 and a notice says so. The star shape is built from the stars in the image, so a field of only a few bright stars is not tested.
- **To tune for your setup:** Check the table above on a stack of your camera and optic: the clean stars lost and the cores removed. If clean stars are lost, raise `POINT_SOURCE_NOISE_QFIT_COEFFICIENT` or lower `POINT_SOURCE_DROP_PROBABILITY`; if cores stay, raise it.
- **Regenerate with:** `score_point_sources` on the background-subtracted image of the finder, as in the procedure, on a copy of the library (`build/agent_tools/realrun.sh`); the labels need a Gaia cone and the galaxy outlines of your field.
- **Guarded by tests:** `astrometricslib/pipelines/astrometry/test/processing/test_point_source_test.py` checks, on made-up images with a fixed seed, that disks are dropped and stars kept above a signal-to-noise ratio of about 10, that both stay near 0.5 at very low signal-to-noise, the saturation rules, each step of the fallback ladder, the failure path, the saved list (version 5) with its dropped detections, and the merged `measure_stars`. It does not check the two stacks above.
- **Raw record:** Not in the repository. The study scripts and tables of 2026-11-29 were written in a temporary working folder and were not saved, so the numbers in this entry are the record. The library table above can be repeated with the procedure; the comparison with a Gaussian width fit, the photutils ePSF fit and `IRAFStarFinder` sharpness cannot be repeated from the repository.

### AST-27

**A catalog position is not replaced by a measured centroid**

- **Claim:** A saved star that a catalog identified (SIMBAD or Gaia) keeps the catalog's position. Before 2026-12-08 every astrometry, photometry and spectroscopy run replaced a saved star's position with the centroid it measured on its own image, which can be several arcseconds off (a saturated star most of all). `_take_position` now keeps the catalog position when the saved star is catalog-identified and the update is not; an update that is itself catalog-identified, or a star with no catalog position, still takes the new position. After the change every matched star in a spectroscopy run sits 0.0 arcsec from its Gaia identification, and before it 28 percent of the saved positions in the library were more than 2 arcsec from their catalog position.
- **Settings it supports:** No tuned value. <!-- impl: astrometricslib.pipelines.shared.star_recording.merge_astrometry_stellar_object -->
- **Status:** Measured. One library on one telescope and camera, six targets after the change.
- **Data you need:** A library with saved stars from earlier runs, and the Gaia DR3 cache for the field. For the check after the change: a spectroscopy run on a target whose stars were identified by the astrometry run.
- **Procedure:**
  1. Make a copy of the library (`build/agent_tools/realrun.sh` refuses any other).
  2. Read each saved catalog-identified star's position and its catalog position (Gaia DR3 moved to the date of the frames, or the SIMBAD answer for a star with no Gaia number), and take the separation of the two.
  3. Count the stars more than 2 arcsec and more than 10 arcsec apart.
  4. Run the spectroscopy of a target on the copy with the new code and repeat steps 2 and 3 on the stars of that run.
- **Acceptance criterion:** Not recorded (set after the result). The regression tests need a measured position to leave a catalog star where it is.
- **What to look at:** The separation between a saved position and the catalog position, in arcseconds, for each identified star. A value near 0 means the catalog position was kept.
- **Our result:** 2026-12-08, copy of the library, code of the branch before its commit. Before the fix (dry run of the repair script on the library copy): 34,824 identified stars, 28 percent more than 2 arcsec from their catalog position, 144 more than 10 arcsec away. After the fix (the spectroscopy runs of `final3`, online): every matched star was 0.0 arcsec from its Gaia identification, as median and as maximum, with 110 stars on Navi, 252 on M 27, 167 on M 13, 171 on M 57, 37 on Vega and 14 on Alnath. Stars with no match (SIMBAD entries on Vega, nebula and cluster objects on M 13 and M 57) are not counted.
- **Verdict:** Not judged. The entry states no limit; the offsets fell from arcseconds to zero.
- **Limits:** One library and six targets, one run each, no uncertainty estimated. A zero offset means the saved position is the catalog position, not that the catalog position is right. The 144 stars beyond 10 arcsec (a proper motion SIMBAD's epoch-2000 position lacks, or a wrong match) were looked at one by one only in the repair script's list. Old rows were not repaired by this change.
- **To tune for your setup:** Nothing to tune. To repair a library whose positions were overwritten, run the repair script's dry run first.
- **Regenerate with:** No script in the repository. The runs were made with the scripts in `~/.cache/astrometrics/realcheck230/final3` and the dry run with `repair_star_positions.py` in `~/.cache/astrometrics/realcheck230/merge234`.
- **Guarded by tests:** `astrometricslib/pipelines/shared/test/test_star_recording_measured_only.py` (`test_a_measured_position_does_not_move_a_catalog_star`, `test_a_catalog_position_replaces_a_drifted_one`, `test_a_star_with_no_catalog_position_takes_the_measured_one`).
- **Raw record:** `~/.cache/astrometrics/realcheck230/final3/summary.md`. Not in the repository.

### AST-28

**Every new saved row names the job that made it**

- **Claim:** The runners now put the job id on each star before the star is saved, so the spectrum row and the star record carry `generated_by_job_id` and the job lineage can list them. Before 2026-12-08 the id was set after the save, so the stored column was empty: it was empty on all 388 spectrum rows and on 62,713 star records of the library. Rows saved before the change cannot be filled in afterward, because the job that made them is not recorded anywhere else.
- **Settings it supports:** No tuned value. <!-- impl: astrometricslib.pipelines.shared.provenance_recording.stamp_generated_by_job_id -->
- **Status:** Measured. One library, two comparison runs, six targets.
- **Data you need:** A copy of the library and a spectroscopy run of a target with a job id (a run started through the app or with `job_id` in the run options).
- **Procedure:**
  1. Make a copy of the library.
  2. Run the spectroscopy of each target on the copy.
  3. Count the rows of the target's spectra that have a `generated_by_job_id`, against all rows of the run.
- **Acceptance criterion:** Every new row has a job id.
- **What to look at:** The share of new rows with a job id. 1 means every new row can be traced to its job.
- **Our result:** 2026-12-08, copy of the library. Run `final2` (offline): 678 of 678 spectrum rows carried a job id. Run `final3` (online): 115 of 115 on Navi, 287 of 287 on M 27, 168 of 168 on M 13, 176 of 176 on M 57, 46 of 46 on Vega and 28 of 28 on Alnath. On the library itself before the change: 0 of 388 spectrum rows and 0 of 62,713 star records.
- **Verdict:** Pass. Every new row has a job id.
- **Limits:** The check counts spectrum rows. The astrometry and photometry stamps are checked by unit tests only, not on real data. Old rows stay without a job id. A row that a later run changes takes the later job's id.
- **To tune for your setup:** Nothing to tune.
- **Regenerate with:** No script in the repository. The counts were made with `check.py` in `~/.cache/astrometrics/realcheck230/final3`.
- **Guarded by tests:** `astrometricslib/pipelines/spectroscopy/test/test_runner_solution_source.py` (`test_the_run_stamps_its_job_id_on_the_stars_before_they_are_saved`), `astrometricslib/pipelines/photometry/test/test_wrong_plate_solution.py` and `astrometricslib/pipelines/astrometry/test/test_runner_stack_naming.py` (a test of the same name in each).
- **Raw record:** `~/.cache/astrometrics/realcheck230/final3/summary.md`. Not in the repository.

## Design estimates

These values have not been measured. Each is a code constant unless the table says otherwise; changing a code constant means editing the code. Paths are relative to `astrometricslib/`.

| ID | Setting | Value | Where | Risk if wrong | How you could measure it on your data |
| --- | --- | --- | --- | --- | --- |
| AST-D01 | Detection threshold; sharpness range; roundness range; expected star width of the frame measurement's finder | 5σ; 0.2 to 1.0; −0.6 to 0.6; 4 px | `SourceDetector` defaults (the 4 px fallback kernel, 1.7 star widths, is `SOURCE_DETECTOR_KERNEL_FWHM_PX` <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection.SOURCE_DETECTOR_KERNEL_FWHM_PX -->) and `DAOStarFinder` arguments, and `SOURCE_DETECTOR_ROUNDNESS_RANGE`, in `pipelines/astrometry/pre_processing/source_detection.py`; `STAR_SHARPNESS_RANGE` in `pipelines/shared/star_finding.py`; `STAR_FINDER_EXPECTED_FWHM_PX` and `STAR_FINDER_THRESHOLD_SIGMA` in `pipelines/shared/quality/star_profile_fitting.py` <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection.SourceDetector.detect --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection.SOURCE_DETECTOR_ROUNDNESS_RANGE --> <!-- impl: astrometricslib.pipelines.shared.star_finding.STAR_SHARPNESS_RANGE --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.STAR_FINDER_EXPECTED_FWHM_PX --> <!-- impl: astrometricslib.pipelines.shared.quality.star_profile_fitting.STAR_FINDER_THRESHOLD_SIGMA --> | Missed stars or false detections. | Run `astrometrics.processing.detect_point_sources(data, threshold_sigma=k)` for several `k` on solved frames and count the detections with and without a catalog match. |
| AST-D02 | Merge distance for duplicate detections | 1 kernel width, at the brightest detection's position (was 15 px at the average position, which on the M 31 stack of 2026-11-15 merged 2,038 of 11,134 detections, all separate stars, and left 143 of the 500 named stars between two real ones; with the new merge none, and the plate solve still succeeds) | `SOURCE_DETECTOR_MERGE_KERNEL_WIDTHS` <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection.SOURCE_DETECTOR_MERGE_KERNEL_WIDTHS -->, used by `SourceDetector.deduplicate` <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection.SourceDetector.deduplicate --> | One star counted twice, or two stars merged. | Count close pairs among detections of a solved frame and check against Gaia whether they are one star or two. |
| AST-D03 | Color-frame block averaging before detection | 2 by 2 | `COLOR_DETECTION_BIN_FACTOR` in `pipelines/astrometry/processing/star_detection.py` <!-- impl: astrometricslib.pipelines.astrometry.processing.star_detection.COLOR_DETECTION_BIN_FACTOR --> | Fewer catalog matches on color frames. | The false-detection effect is checked on a synthetic demosaiced background only (`test_color_frame_detection.py`); on a real color stack, compare catalog matches with factors 1, 2 and 3. The scaling of the found positions back to full size was checked on the IC 1805 stack (3,957 by 5,936 pixels, 2026-11-23): 379 Gaia stars brighter than G 12 lie in the image, and 87.3% have a detection within 2 px (median distance 0.26 px). Before the fix scaled each single-star position twice, 7,913 of the 11,050 detections lay outside the image and none was within 2 px (median 37.7 px). |
| AST-D04 | Fewest detections to try a solve | 4 | inline in `StarIdentifier.process_image` <!-- impl: astrometricslib.pipelines.astrometry.processing.star_identifier.StarIdentifier.process_image --> | Solves tried that cannot work, or solvable frames skipped. | Solve frames with 4 to 10 detections with `astrometrics.processing.plate_solve` and record which solve. |
| AST-D05 | Brightest stars sent to the online solver | 100 | `MAXIMUM_PLATE_SOLVE_SOURCES` in `pipelines/astrometry/processing/star_identifier.py` <!-- impl: astrometricslib.pipelines.astrometry.processing.star_identifier.MAXIMUM_PLATE_SOLVE_SOURCES --> | Slow or failed online solves. | Time online solves of a few frames with 50, 100 and 200 stars sent. |
| AST-D06 | Pixel-scale window | ±5% | `StarIdentifier._calculate_scale_hints` <!-- impl: astrometricslib.pipelines.astrometry.processing.plate_solution_steps.PlateSolutionSteps._calculate_scale_hints --> | Solver search too wide (slow) or too narrow (no solve). | Compare the solved plate scale with the hint across your library (`report_gate_limits.py` lists stored values) to see how much window you need. No tuner: the time of each hinted solve is not stored. |
| AST-D07 | Catalog match radius | 10 arcsec | `CATALOG_MATCH_RADIUS_ARCSEC` in `pipelines/shared/catalog_star_identity.py` <!-- impl: astrometricslib.pipelines.shared.catalog_star_identity.CATALOG_MATCH_RADIUS_ARCSEC --> | True matches missed or wrong stars matched. | After a Gaia refit, histogram the detected-to-catalog distances from `StarIdentifier.catalog_match_separations_arcsec` and set the radius where true matches end. |
| AST-D08 | Most stars identified per image | 500 | config key `[Processing.Astrometry] maximum_identified_stars` (default 500; 0 means no limit) <!-- impl: astrometricslib.AppConfiguration.get_maximum_identified_stars --> | Long run time and high memory use. The cap limits the image-level identification of the astrometry stage. It no longer limits photometry: since issue 230 photometry measures the stars of the stack's identification file (34,647 matched stars on M 27), which the cap does not shorten, plus the Gaia stars outside the stack's area ([PHO-28](photometry.md#pho-28)). | Time a run and watch memory with 500, 1000 and 0 on your densest field. |
| AST-D09 | Failed catalog lookups allowed | under 50% | `MAXIMUM_FAILED_LOOKUP_FRACTION` in `pipelines/astrometry/post_processing/record_quality.py` <!-- impl: astrometricslib.pipelines.astrometry.post_processing.record_quality.MAXIMUM_FAILED_LOOKUP_FRACTION --> | Network outages pass the gate, or normal runs fail it. | `report_gate_limits.py` prints the failed / attempted share of every stored run; compare it with runs you know had a network outage. |
| AST-D10 | Failures in a row before the gateway pauses a service | 2 (refused connections or server errors; a timeout, 429, 503, 404 or 410 pauses at once) | `FAILURES_BEFORE_BACKOFF` in `_internal/drivers/outside_services/services.py` <!-- impl: astrometricslib._internal.drivers.outside_services.services.FAILURES_BEFORE_BACKOFF --> | Pauses start too late, so runs wait out many timeouts, or too early, so one network hiccup silences a service. Before 2026-11-22 the Gaia tile fetcher used 3 failures in a row per run; the gateway now keeps the count for every process (see AST-D27). | Read `get_gaia_query_statistics()` after batch runs and `CatalogUseLog.summary()` per job, and count how often a run recovered after 1 failure. |
| AST-D11 | Gaia depth when the header gives no prediction; fewest Gaia-matched stars for the depth check | G 18; 5 | `GAIA_DEFAULT_MAGNITUDE_LIMIT` in `pipelines/astrometry/processing/gaia_tile_queries.py`, `MINIMUM_STARS_FOR_DEPTH_ESTIMATE` in `pipelines/astrometry/processing/star_detection.py` <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_tile_queries.GAIA_DEFAULT_MAGNITUDE_LIMIT --> <!-- impl: astrometricslib.pipelines.astrometry.processing.star_detection.MINIMUM_STARS_FOR_DEPTH_ESTIMATE --> | Too few Gaia stars to match on a frame with no camera profile or exposure, or a depth check that rests on too few stars. The frame's own estimate of its faint end (`estimate_faintest_detected_magnitude`, the flux 99 percent of detections exceed, on a zero point from Gaia G magnitudes only, not SIMBAD's V) no longer sets the depth; it only checks the prediction and records `gaia_depth_exceeded`. | Count how often runs record `gaia_depth_exceeded`, and compare the estimate with the faintest Gaia-matched G over several frames. |
| AST-D12 | Gaia rows per tile download | 50,000 | `GAIA_ROW_LIMIT` in `pipelines/astrometry/processing/gaia_tile_queries.py` <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_tile_queries.GAIA_ROW_LIMIT --> | A tile at the limit is fetched again as four smaller tiles; a smaller tile at the limit stays incomplete and its stars go unmatched. | Count how often runs record `gaia_tiles_missing` in `astrometry_flags` on dense fields (see AST-D22 for the measured row counts). |
| AST-D14 | Retired: the warning distance between the center star and the position hint (30 arcsec) went with the center-star naming on 2026-11-28 ([AST-09](#ast-09), retired; [AST-24](#ast-24)). A spectral stack with no plate solution is now skipped, so no center star is named from a hint | None | None | None: no value remains. | None. |
| AST-D15 | Margin around the solved frame for a catalog position | 15 arcmin | `FOOTPRINT_MARGIN_ARCMIN` in `pipelines/shared/target_position.py` <!-- impl: astrometricslib.pipelines.shared.target_position.FOOTPRINT_MARGIN_ARCMIN --> | A catalog answer for the wrong object is accepted, or a right one (a mosaic panel, an offset spectral frame) is rejected. | Log the distance from each solved frame's center to its target's catalog position and look at the largest ones by eye. |
| AST-D16 | Target clipping check: disc inside the image, sky ring around the disc, fewest ring pixels | At least 0.5 of the disc inside the image; ring from 1.5 to 2.5 disc radii; at least 100 ring pixels | `MINIMUM_DISC_SHARE_INSIDE`, `SKY_RING_INNER_FACTOR`, `SKY_RING_OUTER_FACTOR` and `SKY_RING_MINIMUM_PIXELS` in `pipelines/astrometry/post_processing/target_clipping.py` <!-- impl: astrometricslib.pipelines.astrometry.post_processing.target_clipping.MINIMUM_DISC_SHARE_INSIDE --> <!-- impl: astrometricslib.pipelines.astrometry.post_processing.target_clipping.SKY_RING_INNER_FACTOR --> <!-- impl: astrometricslib.pipelines.astrometry.post_processing.target_clipping.SKY_RING_OUTER_FACTOR --> <!-- impl: astrometricslib.pipelines.astrometry.post_processing.target_clipping.SKY_RING_MINIMUM_PIXELS --> | A frame with a cut disc is measured on too few pixels, or a good frame is left out. A ring that touches the target's wings or lies too far away gives a wrong sky level, and a ring with too few pixels gives a noisy sky bar. | Repeat the [AST-19](#ast-19) run with the ring edges and the pixel minimum changed, and see whether the share of frames with a measured disc, the sky level and the sky scatter change. |
| AST-D17 | Star-width estimator: candidates, fit refinements and what is skipped | 400 unsaturated candidates (a saturated star is passed over without counting, so a crowded frame whose brightest several hundred stars are saturated still reaches stars it can fit: NGC 6888, Nikon D5300, 180 s at ISO 800, 2026-11-24, first unsaturated star the 717th brightest; 57 of 60 frames had no width before); a fit that moves the center over 2.5 px is dropped; stars over 1.5 times as long as wide are dropped; candidates under 5% of the brightest flux are skipped; a refit in a 15 px box when the fitted sigma is over 3 px; 3 or more pixels at the top value mark saturation | `FWHM_MEASUREMENT_CANDIDATE_COUNT`, `FWHM_MAXIMUM_CENTRE_SHIFT_PX`, `FWHM_MEASUREMENT_MAX_ELONGATION`, `FWHM_MEASUREMENT_MIN_RELATIVE_FLUX`, `FWHM_REFIT_SIGMA_PX`, `FWHM_REFIT_BOX_RADIUS_PX` and `FWHM_SATURATED_PLATEAU_PX` in `pipelines/astrometry/pre_processing/fwhm.py` <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.FWHM_MEASUREMENT_CANDIDATE_COUNT --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.FWHM_MAXIMUM_CENTRE_SHIFT_PX --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.FWHM_MEASUREMENT_MAX_ELONGATION --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.FWHM_MEASUREMENT_MIN_RELATIVE_FLUX --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.FWHM_REFIT_SIGMA_PX --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.FWHM_REFIT_BOX_RADIUS_PX --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.fwhm.FWHM_SATURATED_PLATEAU_PX --> | The median star width reads too wide (trails, neighbors, noise peaks or clipped cores are kept) or too narrow, or too few stars are left. Soft stars are fitted in a box that cuts their wings. | Measure the width of a sparse field, a crowded field and a grating frame with each limit changed in turn, and see which limit changes the median by more than its spread (see [AST-07](#ast-07)). |
| AST-D18 | Star radius stored with each detection (for the star overlay) | Radius where the star falls to 10% of its peak; window of 30 px around the star | `_STAR_RADIUS_PEAK_FRACTION` and `_STAR_RADIUS_WINDOW_HALF_WIDTH_PX` in `pipelines/astrometry/pre_processing/source_detection.py` <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection._STAR_RADIUS_PEAK_FRACTION --> <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection._STAR_RADIUS_WINDOW_HALF_WIDTH_PX --> | Overlay circles look too big or too small, or a neighbor is counted as part of the star. No measurement uses the radius. | Compare the stored radius with the visible disc of bright and faint stars on a few frames. |
| AST-D19 | Check of a reused plate solution: share of stars that must match the catalog, fewest stars to judge, search circle, and share of stars with a catalog entry in that circle whose entry lies within the match radius | At least 10% of the identified stars match a catalog; at least 20 identified stars; a search circle of 2 match radii (20 arcsec on the ZWO ASI533MM with the 405 mm refractor, about 28 arcsec on the Nikon D5300 with a 300 mm lens); of the n stars with a catalog entry in the circle, the share with it within the match radius must reach the chance share s0 plus 3 binomial standard errors, sqrt(s0 (1 - s0) / n), and at least 0.35; judged only when n is at least 20 and that limit is at most 0.5. s0 = (1 - exp(-lam)) / (1 - exp(-lam (W/R)^2)), with lam the field's catalog density times pi R^2; with no density, s0 = (R/W)^2 | `MIN_CATALOG_MATCH_FRACTION_FOR_REUSED_WCS`, `MIN_STARS_TO_VERIFY_REUSED_WCS`, `SOLUTION_CHECK_RADIUS_FACTOR`, `MATCH_CONCENTRATION_SIGMAS` (3) and `MIN_MATCH_CONCENTRATION` (the 0.35 floor) in `pipelines/shared/session_identification.py`, with `chance_concentration` and `match_concentration_limit`; the distances come from `StarIdentifier.nearest_catalog_separations_arcsec`, the density (Gaia stars per square degree over the image footprint, unknown when a tile is missing) from `field_catalog_density` via `SessionIdentificationResult.catalog_density_per_square_degree` <!-- impl: astrometricslib.pipelines.shared.session_identification.MIN_CATALOG_MATCH_FRACTION_FOR_REUSED_WCS --> <!-- impl: astrometricslib.pipelines.shared.session_identification.MIN_STARS_TO_VERIFY_REUSED_WCS --> <!-- impl: astrometricslib.pipelines.shared.session_identification.SOLUTION_CHECK_RADIUS_FACTOR --> <!-- impl: astrometricslib.pipelines.shared.session_identification.MIN_MATCH_CONCENTRATION --> <!-- impl: astrometricslib.pipelines.shared.session_identification.MATCH_CONCENTRATION_SIGMAS --> <!-- impl: astrometricslib.pipelines.shared.session_identification.MAX_DECIDABLE_CONCENTRATION_LIMIT --> <!-- impl: astrometricslib.pipelines.shared.session_identification.chance_concentration --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_field_stars.field_catalog_density --> | A wrong header solution is trusted, or a wrong session saves false position-only stars (limits too loose), or a right solution is thrown away (limits too strict, or too few stars to judge by). Its callers outside photometry are the ones exposed to these. | Status: Design estimate. History: until 2026-11-26 the check limited the median distance of matched stars from their catalog positions, first to a fixed 10 arcsec, which could not fire because no match lies beyond the match radius (`CATALOG_MATCH_RADIUS_ARCSEC`, 10 arcsec at 1.915 arcsec per pixel and larger at a coarser plate scale), then to 0.5 of the match radius. The median test was dropped on 2026-11-26 because right solutions have broad match distributions: on the library backup of 2026-11-24 the per-target median match distance was 6.5 arcsec for Algol (ZWO ASI533MM, limit 5 arcsec, so it would have been rejected) and 6.2 arcsec for M 67 (Nikon D5300, limit about 7 arcsec, a narrow pass); every other target with at least 20 matches was below 2.5 arcsec except the Moon field (3.8), and the 99th percentile of 9,965 match distances was 9.75 arcsec. A plain median over every nearest neighbor within a wider circle would not do either, because faint detections with no true catalog star take chance neighbors spread over the whole circle. Basis of the concentration test: under a wrong solution each star's nearest catalog entry is a chance neighbor. When chance neighbors are sparse it is equally likely anywhere in the circle, so the share inside the match radius is (R/W)^2 = 0.25 for W = 2R. In a dense field a star often has several entries within W and its nearest one is drawn inward: s0 is about 0.32 at 10 arcsec with 7,700 catalog stars per square degree and about 0.40 at 14 arcsec. Until 2026-11-26 the limit was a fixed 0.4, which a wrong solution in a dense Nikon field passed about half the time. The share of n stars under a wrong solution is binomial about s0, so 3 standard errors set a wrong solution aside except about once in 700; the limit is 0.64 at n = 20 and 0.46 at n = 100 on the ZWO in that field, 0.73 and 0.55 on the Nikon. The floor of 0.35 keeps a margin above the sparse value when n is large. A right solution puts true neighbors inside R; faint detections with no true star lower the share but, at 20% true matches in the 7,700 per square degree field, it stays near 0.55, which passes once about 40 (ZWO) or 100 (Nikon) stars have a catalog entry in the circle; with fewer the limit would rise above 0.5 (`MAX_DECIDABLE_CONCENTRATION_LIMIT`), where the test cannot tell a right solution from chance, so it is skipped and only the 10% test judges the run (user decision, 2026-11-26). The match-share test alone does not catch a wrong solution in a dense field: chance matches reach about 17% at 10 arcsec and about 30% at 14 arcsec, above the 10% floor; the code comment cites about 28% for good and under 6% for bad alignment, which has no register record yet. The M 31 session of 2026-11-04, named through the pointing map INDI writes, was 56 arcsec off. Tested only on synthetic distances (`test_session_identification.py::TestPlateSolutionProblem`, at 1.915 and 2.675 arcsec per pixel): a right solution with 80% of 500 detections unmatched in the dense field and one with an Algol-like 6.5 arcsec median pass; 400 chance neighbors in the dense field fail for ten seeds at both scales; neighbors spread evenly over the circle with no density fail for five seeds. Photometry no longer uses this check (issue 230, 2026-12-06): it reads the stack's identification and judges its own reference-frame sky map ([PHO-D40](photometry.md#design-estimates)). The check had not caught the M 27 session of 2026-10-02, which the earlier photometry route misnamed: 234 of its 493 stars carried position-only names and the rest were named after stars 15 arcsec away ([PHO-28](photometry.md#pho-28)). The shifted-solution check on real frames is still to run. To check: run `build/agent_tools/validate_plate_solution_check.py` on a copy of the library. It shifts the reference sky position (`CRVAL1`, `CRVAL2`) of real plate-solved frames from both setups by 0, 0.5, 1, 2 and 5 match radii in memory, identifies the stars with `identify_session_stars` and `trust_image_wcs=True` inside the run's parameter context, and prints per frame and shift the camera, plate scale, catalog density, n, the share, s0, the limit and the verdict. Unshifted frames should pass and shifts of 2 match radii or more should fail, including a dense Milky Way field on the Nikon. |
| AST-D20 | Catalog seeding: field radius | 0.8 degree radius per field; each field is filled to the depth its frames' equipment predicts (AST-D21) | `DEFAULT_FIELD_RADIUS_DEGREES` in `pipelines/astrometry/utilities/catalog_seeding.py` <!-- impl: astrometricslib.pipelines.astrometry.utilities.catalog_seeding.DEFAULT_FIELD_RADIUS_DEGREES --> | A smaller radius leaves the corners of a wide field without cached tiles. Seeding uses the frame header's pointing, which can be off by minutes of arc; a solved image fills the tiles under its own corners anyway. | Compare the field diagonal of your widest camera with twice the radius. |
| AST-D21 | Gaia query depth predicted from the equipment | 3.2e6 photons/s/cm² at G = 0 (Gaia G band: flux density 2.54e-9 erg/s/cm²/Å, effective width 4053 Å, wavelength 6218 Å); band 400 to 850 nm; optics throughput 0.62; default star width 5 arcsec; fallback sky 18.7 mag/arcsec²; detection signal-to-noise 11.6 in a one-FWHM circle; margin 1.0 mag; cap G 21.0 | `GAIA_BAND_PHOTON_RATE_G0`, `GAIA_BAND_LOWER_NM`, `GAIA_BAND_UPPER_NM`, `OPTICS_THROUGHPUT`, `DEFAULT_FWHM_ARCSEC`, `FALLBACK_SKY_MAG_PER_ARCSEC2`, `DETECTION_SIGNAL_TO_NOISE`, `GAIA_DEPTH_MARGIN`, `GAIA_DEPTH_CAP` in `pipelines/astrometry/processing/gaia_depth.py` <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_depth.GAIA_BAND_PHOTON_RATE_G0 --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_depth.GAIA_BAND_LOWER_NM --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_depth.GAIA_BAND_UPPER_NM --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_depth.OPTICS_THROUGHPUT --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_depth.DEFAULT_FWHM_ARCSEC --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_depth.FALLBACK_SKY_MAG_PER_ARCSEC2 --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_depth.DETECTION_SIGNAL_TO_NOISE --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_depth.GAIA_DEPTH_MARGIN --> <!-- impl: astrometricslib.pipelines.astrometry.processing.gaia_depth.GAIA_DEPTH_CAP --> | Too shallow leaves faint stars unmatched. Too deep slows the queries and grows the cache. | Status: Partly measured (one setup, three deep stacks). Measured 2026-11-20 on the library's plate-solved ASI 533MM stacks through the 75 mm refractor with the L filter, read-only: Gaia DR3 level-7 tiles to G 21 within 0.2 to 0.35 degrees of each center, matched to the star finder's detections within 3 arcsec at `DATE-OBS`, with edges and crowded stars (a neighbor within 20 arcsec) left out. The G where half of the isolated Gaia stars are detected: NGC 7331 19.14, M 31 18.93, M 101 17.70. The 99th percentile of matched G: 19.58, 20.65, 20.77 (the faintest single match is a chance match: 0.1 to 1.2 percent at 3 arcsec). The old constants (throughput 0.85, k = 5, star width 3 arcsec, sky 21.0) predicted 20.47, 20.11 and 18.98 with the measured sky and width (gap 1.18 to 1.32 mag). Causes: the zero point from matched G 13 to 16 stars is 5.5e7 electrons per second at G = 0 over 12 stacks (3.3e7 to 9.1e7), against 7.56e7, so throughput 0.62 (0.33 mag); the finder thresholds 5σ on a cut, zero-mean kernel, worth 0.66 times the circle's signal-to-noise (0.45 mag); the stack noise is 1.15 to 1.51 times the frame prediction (0.15 mag); the shape cuts take about 0.14 mag. The finder keeps no capped list. Fitted k: 10.8, 12.2 and 11.8, so 11.6. Star width: median 2.6 px (2.19 to 3.10) at 1.92 arcsec per pixel. Sky: median frame sky 6.5 electrons per second per pixel (G 18.7 per square arcsecond; 17.9 to 19.1). With the new constants and header inputs only (`predict_gaia_depth_from_header`) the predictions are 19.19, 18.80 and 18.27 (prediction minus measurement +0.05, -0.13, +0.57; M 101's sky is brighter than the fallback). The Nikon D5300 has no QE curve and is not predicted (isolated 50 percent points 15.3 to 18.1). Not held out; one camera and one telescope. Wiring check, 2026-11-20, NGC 7331 L stack (read-only, real cache): 25 level-7 tiles under the image all filled to G 20.19 (58,605 stars, none split, 75 s); 10,913 of 12,159 detections Gaia-named; the single faintest detection read G 20.2 and wrongly flagged the depth, so the check now uses the faint end of 99 percent. Repeat: `measure_detections_in_file`, `stars_in_tiles`, `propagate_gaia_positions` and `predict_gaia_depth_from_header` on a solved stack, then compare `depth_exceeded` over many runs. |
| AST-D22 | Gaia cache tile level | Level 7 (HEALPix nested): a tile covers about 0.21 square degrees, about 0.46° across; a tile whose download hits the 50,000-row `GAIA_ROW_LIMIT` is fetched as its four level-8 children | `GAIA_TILE_LEVEL` in `_internal/drivers/catalog_store.py` <!-- impl: astrometricslib._internal.drivers.catalog_store.GAIA_TILE_LEVEL -->; the split in `pipelines/astrometry/processing/gaia_field_stars.py` | Level 6 exceeds the row limit in most dense fields. A different level means rebuilding the cache. | Status: Partly measured. 2026-11-20, ESA Gaia archive, count-only queries (`build_pixel_query(..., count_only=True)`) of stars with G < 21 in the central tile of ten fields: level 6 held 12,445 (NGC 7331) to 168,274 (NGC 6888), six of ten over 50,000; level 7 held 3,143 to 44,150 (median 14,000), none over; level 8 held 788 to 12,218. All 23 level-7 tiles within 1° of NGC 6888: median 39,510, maximum 57,278, two over 50,000, hence the split. A 1° radius field needs 23 to 28 level-7 requests. Repeat: `pixel_source_id_range(7, tile)` and `build_pixel_query(low, high, 21, count_only=True)` for the tiles from `tiles_for_cone`, sent to the Gaia TAP sync endpoint. |
| AST-D23 | Closest two stars in the viewing and naming list | 1 kernel width (about one star width); plate solving keeps the finder's 2.5 kernel widths | `VIEWING_SEPARATION_KERNEL_WIDTHS` <!-- impl: astrometricslib.pipelines.astrometry.pre_processing.source_detection.VIEWING_SEPARATION_KERNEL_WIDTHS -->, used when `SourceDetector` is built with `keep_close_pairs` | Too large: the faint companion of a bright star is never detected or named. Too small: one star is split into two, or noise next to a bright star is marked as a star. | Status: Measured. 2026-11-20, NGC 7331 stack (L, 2958 by 2958 px, kernel 4.26 px): 12,159 detections with the separated list, 16,854 with close pairs kept. Star naming against Gaia: named 11,966 to 16,450, detections with no catalog star 193 to 404 (211 more; not yet checked one by one for false detections), catalog stars not detected 2,566 to 339. Repeat: `find_unique_stars(SourceDetector(keep_close_pairs=True), data)` against `SourceDetector()`, then `identify_stack_stars`. |
| AST-D24 | How long a stored catalog answer is reused | SIMBAD 180 days; VSX 90 days; Gaia DR3 variability 3,650 days (the release is frozen). Past its lifetime an answer is asked again; if the catalog cannot be reached the old answer is used with a warning | `SIMBAD_ANSWER_LIFETIME_DAYS` <!-- impl: astrometricslib._internal.drivers.catalog_cache.SIMBAD_ANSWER_LIFETIME_DAYS -->, `VSX_ANSWER_LIFETIME_DAYS` <!-- impl: astrometricslib._internal.drivers.catalog_cache.VSX_ANSWER_LIFETIME_DAYS -->, `GAIA_VARIABILITY_ANSWER_LIFETIME_DAYS` <!-- impl: astrometricslib._internal.drivers.catalog_cache.GAIA_VARIABILITY_ANSWER_LIFETIME_DAYS --> in `_internal/drivers/catalog_cache.py` | Too long: a variable star added to VSX or SIMBAD is not seen as a listed variable, so it may serve as a comparison star. Too short: more live questions, and more days when an outage hits. | Count, for the stars of a field, how many gained a VSX or SIMBAD variable listing between a stored answer and a fresh one (`catalog_use_scope(refresh=True)`), per month of age. |
| AST-D25 | Size of a stored catalog answer tile | SIMBAD: HEALPix level 6 (about 0.9° across); VSX and Gaia variability: level 5 (about 1.8° across) | `SIMBAD_ANSWER_TILE_LEVEL` <!-- impl: astrometricslib._internal.drivers.catalog_cache.SIMBAD_ANSWER_TILE_LEVEL -->, `VARIABLE_CATALOG_TILE_LEVEL` <!-- impl: astrometricslib._internal.drivers.catalog_cache.VARIABLE_CATALOG_TILE_LEVEL --> in `_internal/drivers/catalog_cache.py` | A tile at SIMBAD's row limit loses its faintest objects. Smaller tiles mean more first-time questions per field. A different level leaves the old stored answers unused. | Count the rows SIMBAD returns for a level 6 tile in the densest fields you image, and compare with the 5,000-row limit. |
| AST-D26 | Requests per second sent to one outside host | SIMBAD and VizieR 4 per host; the ESA Gaia archive, Gaia XP, SkyBoT, Astrometry.net, the server Siril asks for Gaia stars, and each download host 1 per host. Gaia XP is counted under its own host key (`gea.esac.esa.int/data-server`), apart from the ESA archive (`gea.esac.esa.int`), so the two have separate rates | `CDS_REQUESTS_PER_SECOND` <!-- impl: astrometricslib._internal.drivers.outside_services.services.CDS_REQUESTS_PER_SECOND -->, `DEFAULT_REQUESTS_PER_SECOND` <!-- impl: astrometricslib._internal.drivers.outside_services.services.DEFAULT_REQUESTS_PER_SECOND --> in `_internal/drivers/outside_services/services.py` | Too high: the service can blacklist this computer. Too low: lookups wait for no reason. | Status: Design estimate. SIMBAD's documentation says a client sending more than about 6 queries per second can be blacklisted; 4 leaves a margin for the extra request pyvo sends when it first reads a service's capabilities. VizieR is assumed to follow the same CDS policy; its own page was not read (the SIMBAD page could not be reached on 2026-11-22, so read both again). The ESA archive, SkyBoT and Astrometry.net publish no per-second figure; 1 per second is a cautious guess. Check: open `catalog_use_scope()` around a batch run and compare `requests_sent(service)` with the run time, and count 429 or 503 replies in the log. |
| AST-D27 | When a host is paused, and for how long | A pause starts after 2 failures in a row (`FAILURES_BEFORE_BACKOFF`) or at once after a timeout, a 429, a 404 or 410 from a query address, or a 503 that repeats after 2 repeats 2 s apart (`BUSY_RETRIES`, `BUSY_WAIT_SECONDS`). A pause lasts 60 s, doubling with each further failure up to 900 s (`BACKOFF_BASE_SECONDS`, `BACKOFF_CAP_SECONDS`), or the time in the host's `Retry-After` header, at most 3600 s (`RETRY_AFTER_CAP_SECONDS`). Request time limits: SIMBAD 30 s, VizieR 60 s, ESA Gaia archive 20 s, Gaia XP 60 s, SkyBoT 60 s, Astrometry.net 300 s, downloads 60 s. Gaia XP has its own host key (`gea.esac.esa.int/data-server`), so a pause of its host does not stop ESA archive queries, and the reverse | `BACKOFF_BASE_SECONDS` <!-- impl: astrometricslib._internal.drivers.outside_services.services.BACKOFF_BASE_SECONDS -->, `BACKOFF_CAP_SECONDS` <!-- impl: astrometricslib._internal.drivers.outside_services.services.BACKOFF_CAP_SECONDS -->, `RETRY_AFTER_CAP_SECONDS` <!-- impl: astrometricslib._internal.drivers.outside_services.services.RETRY_AFTER_CAP_SECONDS -->, `BUSY_RETRIES` <!-- impl: astrometricslib._internal.drivers.outside_services.services.BUSY_RETRIES -->, `BUSY_WAIT_SECONDS` <!-- impl: astrometricslib._internal.drivers.outside_services.services.BUSY_WAIT_SECONDS -->, `SIMBAD_TIMEOUT_SECONDS` <!-- impl: astrometricslib._internal.drivers.outside_services.services.SIMBAD_TIMEOUT_SECONDS -->, `VIZIER_TIMEOUT_SECONDS` <!-- impl: astrometricslib._internal.drivers.outside_services.services.VIZIER_TIMEOUT_SECONDS -->, `ESA_TIMEOUT_SECONDS` <!-- impl: astrometricslib._internal.drivers.outside_services.services.ESA_TIMEOUT_SECONDS --> in `_internal/drivers/outside_services/services.py` | Too short: a busy service is asked again before it recovers, and may blacklist this computer. Too long: a service that came back is left unused, and answers come from old stored results (with a warning). | Status: Design estimate. A host that sends `Retry-After` is obeyed. A timeout pauses at once because several jobs that start together each lost 35 to 130 s waiting on SIMBAD (analysis jobs, 2026-11-22 19:53). The 404 rule comes from 2026-11-23, when VizieR in Strasbourg answered 404 on its query address while the Harvard mirror answered it; a call for one object or file (Gaia XP, downloads, Astrometry.net) is exempt. The "too busy" repeat comes from 2026-11-22 on the real Harvard SIMBAD server, which shed load for a few seconds at a time. The other values are guesses of the same kind as the old 120 s SIMBAD pause. Check: list the pause lines in the log (`<service> host <host> is paused for`) after a night and compare each pause with how long the service stayed down. |
| AST-D28 | Gaia XP spectra: the download is off in a spectroscopy run | The run sends no XP request and compares only spectra already in the cache. The driver still has batch download code (50 sources per request, `BATCH_SIZE`) that nothing calls | `BATCH_SIZE` <!-- impl: astrometricslib._internal.drivers.gaia_xp_driver.BATCH_SIZE --> in `_internal/drivers/gaia_xp_driver.py`; `prefetch_spectra` in the same file; the cache-only read in `_gaia_xp_comparison` in `pipelines/spectroscopy/pipeline.py` | Off: stars not in the cache get no Gaia comparison. On with the current batches: every request times out and the archive keeps building spectra for nothing. | Status: Partly measured. 2026-12-08, live ESA archive (data link XP_SAMPLED): 1 id took 38 s and 5 ids 171 s, about 28 s per star on the server, so a 50-id request always passes the 60 s limit, and the server still builds the spectra while the helper thread keeps downloading. The downloads are therefore turned off on this branch, and the batch size of 50 is a design choice that did not work. A proper download fix is a separate piece of work. Check (for that work): open `catalog_use_scope()` around a cold run of a target and compare `requests_sent` for the Gaia XP service with the number of stars that have a Gaia id; repeat with sizes of 25, 50 and 100 and compare reply time and failures. |
