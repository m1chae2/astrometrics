/-!

# Mean and variance of a camera pixel value

## i. Overview

A camera pixel turns the electrons it collects into a number, and that number varies from frame to
frame. Calibration subtracts a master dark from it and divides by a flat. This file defines the mean
and the variance of the pixel value before and after calibration.

## ii. Key results

- `pixelMean` is the mean pixel value.
- `pixelVariance` is the variance of the pixel value.
- `calibratedMean` and `calibratedVariance` are the mean and variance after calibration.

## iii. Table of contents

- A. Raw pixel
- B. Calibrated pixel

## iv. References

* S. B. Howell, Handbook of CCD Astronomy, 2nd ed. (Cambridge University Press, 2006), section 4.4,
  Signal-to-noise ratio.
* J. Osborn, D. Föhring, V. S. Dhillon and R. W. Wilson, "Atmospheric scintillation in astronomical
  photometry", MNRAS 452, 1707 (2015). https://arxiv.org/abs/1506.06921

-/

universe u

namespace MeasurementEquations

/-!

## A. Raw pixel

-/

/-- The mean pixel value in analog-to-digital units (ADU), `electrons / gain + bias`. `gain` is in
electrons per ADU. -/
def pixelMean {α : Type u} [Add α] [Div α] (electrons gain bias : α) : α :=
  electrons / gain + bias

/-- The variance of the pixel value in ADU squared,
`(electrons + readNoise * readNoise + scintillation * scintillation) / (gain * gain)`. The term
`electrons` is the variance of the photon noise. `readNoise` and `scintillation` are the standard
deviations of the read noise and of scintillation (twinkling) in electrons. -/
def pixelVariance {α : Type u} [Add α] [Mul α] [Div α]
    (electrons readNoise scintillation gain : α) : α :=
  (electrons + readNoise * readNoise + scintillation * scintillation) / (gain * gain)

/-!

## B. Calibrated pixel

-/

/-- The mean calibrated pixel value in ADU. The raw pixel collects `transmission * telescopeLight`
electrons of light and `darkElectrons` dark electrons. The master dark `masterDark` in ADU is
subtracted and the result is divided by the normalized flat `flat`. -/
def calibratedMean {α : Type u} [Add α] [Sub α] [Mul α] [Div α]
    (telescopeLight transmission darkElectrons gain bias masterDark flat : α) : α :=
  (pixelMean (transmission * telescopeLight + darkElectrons) gain bias - masterDark) / flat

/-- The variance of the calibrated pixel value in ADU squared, for a master dark with variance
`masterDarkVariance` in ADU squared. -/
def calibratedVariance {α : Type u} [Add α] [Mul α] [Div α]
    (telescopeLight transmission darkElectrons readNoise scintillation gain flat
      masterDarkVariance : α) : α :=
  (pixelVariance (transmission * telescopeLight + darkElectrons) readNoise scintillation gain +
    masterDarkVariance) / (flat * flat)

end MeasurementEquations
