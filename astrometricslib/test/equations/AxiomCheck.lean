import MeasurementEquations

/-!

# Axioms used by the proofs

## i. Overview

The results on pixel noise and equivalent width are proofs only if they rest on Lean's standard
axioms, `propext`, `Classical.choice` and `Quot.sound`. This file lists the axioms of each theorem.

## ii. Key results

- `lake env lean AxiomCheck.lean`, after `lake build`, prints the axioms of each theorem.

## iii. Table of contents

- A. Camera pixel and equivalent width
- B. Consistency and small noise
- C. Calculation
- D. Gaussian line
- E. Calibrated pixel
- F. Aperture flux

## iv. References

None.

-/

/-!

## A. Camera pixel and equivalent width

-/

#print axioms MeasurementEquations.mean_pixelValue
#print axioms MeasurementEquations.variance_pixelValue
#print axioms MeasurementEquations.rounding_error
#print axioms MeasurementEquations.equivalentWidth_blur
#print axioms MeasurementEquations.measuredWidth_eq
#print axioms MeasurementEquations.measuredWidth_sub_sampledWidth
#print axioms MeasurementEquations.measuredWidth_hasFDerivAt
#print axioms MeasurementEquations.variance_weighted_noise

/-!

## B. Consistency and small noise

-/

#print axioms MeasurementEquations.pixelAssumptions_possible
#print axioms MeasurementEquations.measuredWidth_small_noise
#print axioms MeasurementEquations.variance_measuredWidth_small_noise

/-!

## C. Calculation

-/

#print axioms MeasurementEquations.fit_eq
#print axioms MeasurementEquations.fitted_eq
#print axioms MeasurementEquations.width_eq
#print axioms MeasurementEquations.windowWeight_eq
#print axioms MeasurementEquations.bandWeight_eq
#print axioms MeasurementEquations.windowPart_eq
#print axioms MeasurementEquations.bandPart_eq
#print axioms MeasurementEquations.crossPart_eq
#print axioms MeasurementEquations.variance_eq
#print axioms MeasurementEquations.lineResult_eq
#print axioms MeasurementEquations.blurSteps_eq

/-!

## D. Gaussian line

-/

#print axioms MeasurementEquations.equivalentWidth_gaussianLine
#print axioms MeasurementEquations.equivalentWidth_blur_gaussianLine
#print axioms MeasurementEquations.equivalentWidth_two_gaussianLines

/-!

## E. Calibrated pixel

-/

#print axioms MeasurementEquations.mean_calibratedValue
#print axioms MeasurementEquations.mean_calibratedValue_of_exact_masters
#print axioms MeasurementEquations.variance_calibratedValue
#print axioms MeasurementEquations.variance_calibratedValue_noisy_masterDark
#print axioms MeasurementEquations.covariance_calibratedValue_shared_masterDark
#print axioms MeasurementEquations.variance_mean_calibratedValue

/-!

## F. Aperture flux

-/

#print axioms MeasurementEquations.mean_netFlux
#print axioms MeasurementEquations.variance_netFlux
#print axioms MeasurementEquations.variance_netFlux_median_sky
#print axioms MeasurementEquations.variance_netFlux_mean_sky
#print axioms MeasurementEquations.sum_sq_weight_mul_le
