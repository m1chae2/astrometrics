# Stored data

The app stores its results in two objects, the target and the star. Frames, stacks and plate solutions are properties of a target. Light curves and spectra are properties of a star. Quality measurements are stored beside both objects. Frames and stacks stay as FITS files in the image library folder. The arrays of each spectrum are kept in a FITS file beside the stacks of the target. The library database holds the rest of both objects. This page explains the target, the star, the link between them, quality measurements, sessions and the order of processing.

## Target

A target is one object in the sky, such as a galaxy or a star cluster. It is made by the user, and every image result is a property of it.

| Property | What it holds |
| --- | --- |
| Name and position | The name, the sky position, and whether the position was confirmed by a catalog. |
| Description | The object type and size from the SIMBAD database, and the bright objects in the field. |
| Equipment | The main camera, telescope and field of view used for the target. |
| Frames | One record per frame: file, type (light, dark, bias or flat), filter, exposure, gain, offset, time, camera, telescope, pointing, sensor temperature and the frame's quality measurements. |
| Stacks | One record per equipment setup and filter: the stack file, the number of frames stacked and the quality of the stack. The plate solution is written into the header of the stack file. |
| Asteroid detection | The moving objects found in the frames, if the search was run. |

A target imaged with two filters and a grating has three stacks.

## Star

A star is one point source found in a stack and matched to the catalogs. Light curves and spectra are properties of the star.

| Property | What it holds |
| --- | --- |
| Name and position | The name, other names, and the sky position. |
| Brightness and color | The measured flux, the magnitude and the B−V color. |
| Catalog information | The Gaia source number, the SIMBAD object types, known variability from the VSX variable star catalog, and how well the star matched the catalogs. |
| Targets and sessions | The targets whose fields contain the star, and the sessions in which it was detected. |
| Photometry | The light curve: time, brightness and uncertainty of each point, the frame each point came from, the variability measures and the period search. |
| Spectroscopy | The spectrum: wavelength, intensity and uncertainty, the suggested spectral type, the features found and the comparison with catalogs. |

## Link between targets and stars

A star is linked to targets, not stored inside one. Each star lists the targets whose fields contain it, and the stars of a target are found through these lists. A star seen in the fields of two targets is stored once and lists both targets.

:::{admonition} In Python
:class: python-call

- `star.target_ids` lists the targets of a star.
- {py:meth}`astrometrics.stars.query(target=target) <astrometricslib.StellarCatalog.query>` lists the stars of a target.
:::

In the desktop app, the star summary card in the Astronomy Manager shows the targets of the selected star.

## Quality measurements

Every pipeline stores what it measures as quality measurements. A measurement records what was measured and how well. For a quality check, it also records the result and the limit used at the time.

| Part | Meaning |
| --- | --- |
| Subject | The frame, stack or pipeline run that the value describes, with its target and observing night. |
| Metric | What was measured, such as star width or sky brightness, with its unit. |
| Value | The number, its uncertainty, and the number of samples behind it, such as the number of stars. |
| Status | Measured, assumed or not measured. A value that was not measured is stored with no number and a reason, never with a default number. |
| Check result | For a quality check, whether it passed, failed or was not checked, and the limit used. |
| Action taken | For a processing decision, what the pipeline did, such as setting a frame aside. |
| Camera settings | The camera, telescope, filter, exposure, gain, offset and binning in use. |
| Source | The pipeline run that made the measurement, the pipeline version and the time. |

Measurements are never changed or replaced. A new run adds new measurements, and the app shows the newest value for each subject and metric. The earlier values remain, so the history of a frame or a stack can be compared.

## Sessions

A session is the set of frames of one target from one continuous run with the same setup. Image processing works on sessions and does not require the telescope.

An observing session is the planned, ordered list of observation packages for one night. The observatory controller runs it.

## Order of processing

1. Stacking reads the frames and produces a stack.
2. Astrometry reads the stack and produces a plate solution and matched stars.
3. Photometry reads the stars of ordinary stacks and produces light curves.
4. Spectroscopy reads the stars of grating stacks and produces spectra.

Each result names its source, so every light curve and spectrum can be traced back to its stack, its frames and its equipment setup.

## Summary

- The target holds frames, stacks and plate solutions, and the star holds light curves and spectra.
- A star is linked to the targets whose fields contain it and is stored once.
- Quality measurements are never changed, and a new run adds new values.
- Each result names its source, so it can be traced back to its frames.

## Related pages

- [Overview](overview.md)
- [Quality checks](judging_quality.md)
- [Stacking](../pipelines/stacking.md)
- [Astrometry](../pipelines/astrometry.md)
- [Glossary](../Glossary.md)
