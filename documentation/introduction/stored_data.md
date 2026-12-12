# Stored data

The app stores results as a chain of objects. A target has frames. Frames become a stack. A stack receives a plate solution and yields stars. Stars yield light curves and spectra. At every step the app also stores the quality of the result. For the functions that use these objects, see the [Overview](overview.md).

## Objects

| Object | What it holds | Made by |
| --- | --- | --- |
| Target | One object in the sky, with its frames, stacks and results. | The user. |
| Frame | One exposure and its header facts, such as time, exposure length, filter and camera. | The capture software writes the file. The app measures it. |
| Stack | One combined image of a target for one equipment setup and one filter. | [Stacking](../pipelines/stacking.md). |
| Plate solution | The mapping from pixel positions to sky positions. | [Astrometry](../pipelines/astrometry.md). |
| Star | One star in the field of a target: names, sky position, catalog match and measurements. | Star matching, then [Photometry](../pipelines/photometry.md) and [Spectroscopy](../pipelines/spectroscopy.md). |
| Light curve | A star's brightness over time, with an uncertainty for each point. | Photometry. |
| Spectrum | A star's light by wavelength, with its best-matching star type. | Spectroscopy. |
| Quality measurement | One measured fact about a frame, a stack or a pipeline run. See [Quality measurements](#quality-measurements). | Every pipeline. See [Quality checks](judging_quality.md). |
| Equipment setup | The telescope, camera, filter wheel and mount used together. A grating counts as a filter. | The user, once. |
| Observation package | The plan for one target: a field, framing and rows of exposures. | The user, in the Observation Manager. |

## Structure

The objects form a tree under each target:

- A *target* holds its frames, its stacks and its stars.
- Each *frame* records its equipment setup and filter.
- The frames of one equipment setup and one filter form one *stack*. A target imaged with two filters and a grating has three stacks.
- Each *star* belongs to the target. Its *light curve* is a list of points, and each point refers to the frame it was measured on. Its *spectrum* comes from the grating stack.

Frames stay as files in the image library folder, sorted by target, telescope and camera. Each stack is a FITS file in the folder of its target under the stacks folder, and the arrays of each spectrum are kept in a FITS file in the same place. The library database holds everything else.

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

Measurements are never changed or replaced. A new run adds new measurements, and the app shows the newest value for each subject and metric. The earlier values remain, so the history of a frame or a stack can be compared over time.

## Sessions

A session is the set of frames of one target from one continuous run with the same setup. Image processing works on sessions and does not require the telescope.

An observing session is the planned, ordered list of observation packages for one night. The observatory controller runs it.

## Order of processing

1. Stacking reads the frames and produces a stack.
2. Astrometry reads the stack and produces a plate solution and matched stars.
3. Photometry reads the stars of ordinary stacks and produces light curves.
4. Spectroscopy reads the stars of grating stacks and produces spectra.

Each result names its source, so every light curve and spectrum can be traced back to its stack, its frames and its equipment setup.

## Related pages

- [Overview](overview.md)
- [Quality checks](judging_quality.md)
- [Stacking](../pipelines/stacking.md)
- [Astrometry](../pipelines/astrometry.md)
- [Glossary](../Glossary.md)
