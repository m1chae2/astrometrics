import MeasurementEquations.CameraPixel.Moments
import MeasurementEquations.CameraPixel.Basic
import MeasurementEquations.CameraPixel.Consistency
import MeasurementEquations.EquivalentWidth.Basic
import MeasurementEquations.EquivalentWidth.Measurement
import MeasurementEquations.EquivalentWidth.Uncertainty
import MeasurementEquations.EquivalentWidth.Calculation
import MeasurementEquations.EquivalentWidth.CalculationProofs
import MeasurementEquations.Mathematics.PoissonMoments

/-!

# Measurement equations for camera images and spectra

## i. Overview

A camera pixel records light with noise, and a spectral line adds light to a spectrum or removes it.
This library proves how large the pixel noise is, and how the equivalent width of a line and its
error follow from the measured spectrum.

## ii. Key results

- `mean_pixelValue` and `variance_pixelValue` give the mean and variance of a pixel value.
- `measuredWidth_eq` shows that a measurement of the equivalent width without noise is exact.
- `variance_weighted_noise` gives the variance of the error of the equivalent width.

## iii. Table of contents

- A. Checking the proofs

## iv. References

None.

-/

/-!

## A. Checking the proofs

`lake build` checks every proof, and `AxiomCheck.lean` lists the axioms they use.

-/
