# Spectroscopy processing

This folder reads a calibrated spectrum and works out what it shows: which lines are present, what type of star it resembles and what its color is. It uses the spectrum alone. No catalog value enters, so the later comparison with a catalog is a fair test.

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

## Steps

1. **Check for a signal.** A very faint star gives noise that still has a "best" match. Such a spectrum is not classified. The test for bright lines runs even on a faint spectrum, because a nebula has almost no light between its lines.
2. **Look for glowing gas.** Several bright lines, or one strong line of the right kind from an extended object, mean glowing gas such as a nebula. It gets a redshift (how far its lines have moved) and no star type. A star whose only bright lines are hydrogen stays a star.
3. **Test the named lines.** Each line is measured as a dip or a bump against the light beside it. The same test runs where there are no lines, to learn how strong a "line" this spectrum's own ripple makes. That gives the chance of noise and the verdict. The limits are measured again for each set of equipment. Each line is looked for near its known wavelength. A bump counts only when its middle lies that near, and when it is clearly taller than its own uncertainty and than the scatter of the spectrum around it. Only a very strong H-alpha bump is followed a little farther, because a star's wavelengths can be slightly off.
   The broad titanium oxide band of the coolest stars is much wider than a line. It is compared with two windows beside it, as a published index does.
4. **Find the type.** The spectrum is compared with blurred reference spectra of dwarf stars. The result is the closest type, a likely range and the chance that the letter is right. When the best match is poor or undecided, or a neighbor supplies much of the light, no type is stored. A type M without the titanium oxide band is marked as doubtful.
5. **Measure the color.** The blue-to-visual color is measured from the spectrum itself.
6. **Warn about the red end.** The pipeline marks where faint second-order light (blue light that the grating also sends to the red end) could add to the spectrum.

Dust makes a star look cooler. At this resolution a dusty star and a slightly cooler one look the same, so the type is not corrected for dust and its reason says so.

## Files

| File | Purpose |
| --- | --- |
| `spectrum_analysis.py` | Runs the steps in order, for the pipeline and for scripts that analyze stored spectra again |
| `spectrum_signal.py` | Measures the signal-to-noise ratio of the spectrum, which decides whether it gets a type |
| `emission_line_detector.py`, `emission_redshift.py` | Recognize glowing gas and measure its redshift |
| `spectral_feature_detector.py`, `ripple_significance.py` | Test the named lines against the spectrum's own ripple |
| `titanium_oxide_band.py` | Measures the titanium oxide band of cool stars |
| `side_band_continuum.py`, `equivalent_width.py` | Measure the light beside a line and the strength of the line |
| `detection_limit_measurement.py`, `detection_label_limits.py` | Measure the limits of the verdicts and record which were used |
| `spectral_classifier.py` | Finds the type, its range and its probability |
| `synthetic_colour.py` | Measures the color |
| `second_order_risk.py` | How much light the other orders of the grating can add |
| `star_reddening.py`, `interstellar_extinction.py` | Look up the dust in front of a star and model its effect, for the later comparison |
| `skiff_comparison_type.py` | Gives calibration scripts a catalog type to compare with |
| `feature_detection_tuning.py`, `detector_tuning_statistics.py` | Work out tuned values from stored spectra |
| `assess_processing_quality.py` | Records the quality of this stage |

## Related pages

- [Spectroscopy](../../../../documentation/pipelines/spectroscopy.md)
- [Spectroscopy pipeline](../README.md)
- [Pre-processing](../pre_processing/README.md) and [post-processing](../post_processing/README.md), the stages before and after
