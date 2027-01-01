import Mathlib
import MeasurementEquations.CameraPixel.Basic
import MeasurementEquations.Mathematics.IndependentSums

/-!

# Calibration of a camera pixel

## i. Overview

Calibration subtracts a master dark from a raw pixel and divides by the normalized flat, so that the
result measures the light that reached the telescope. This file proves the mean and the variance of
the calibrated value. The noise of the flat is not covered.

## ii. Key results

- `mean_calibratedValue` gives the mean calibrated value for any master dark and flat.
- `mean_calibratedValue_of_exact_masters` shows that exact masters give back the light.
- `variance_calibratedValue` and `variance_calibratedValue_noisy_masterDark` give the variance.
- `covariance_calibratedValue_shared_masterDark` and `variance_mean_calibratedValue` show that the
  noise of a shared master dark does not average out.

## iii. Table of contents

- A. The calibrated value
- B. Mean
- C. Variance
- D. A shared master dark

## iv. References

* S. B. Howell, Handbook of CCD Astronomy, 2nd ed. (Cambridge University Press, 2006),
  section 4.4, Signal-to-noise ratio.

-/

open MeasureTheory ProbabilityTheory
open scoped NNReal ENNReal

namespace MeasurementEquations

/-!

## A. The calibrated value

-/

/-- The calibrated value of a pixel, `(raw - masterDark) / flat`, in ADU. -/
noncomputable def calibratedValue {Ω : Type*} (raw masterDark : Ω → ℝ) (flat : ℝ) (ω : Ω) : ℝ :=
  (raw ω - masterDark ω) / flat

variable {Ω : Type*} [MeasurableSpace Ω] {P : Measure Ω} [IsProbabilityMeasure P]
  {raw masterDark : Ω → ℝ} {flat : ℝ}

lemma calibratedValue_eq (raw masterDark : Ω → ℝ) (flat : ℝ) :
    calibratedValue raw masterDark flat = fun ω => flat⁻¹ * (raw ω - masterDark ω) := by
  funext ω
  exact div_eq_inv_mul _ _

lemma memLp_calibratedValue (raw_finite : MemLp raw 2 P) (dark_finite : MemLp masterDark 2 P) :
    MemLp (calibratedValue raw masterDark flat) 2 P := by
  rw [calibratedValue_eq]
  exact (raw_finite.sub dark_finite).const_mul _

lemma integral_calibratedValue (raw_integrable : Integrable raw P)
    (dark_integrable : Integrable masterDark P) :
    ∫ ω, calibratedValue raw masterDark flat ω ∂P =
      ((∫ ω, raw ω ∂P) - ∫ ω, masterDark ω ∂P) / flat := by
  rw [← integral_sub raw_integrable dark_integrable, ← integral_div]
  rfl

lemma variance_calibratedValue_uncorrelated (raw_finite : MemLp raw 2 P)
    (dark_finite : MemLp masterDark 2 P) (uncorrelated : cov[raw, masterDark; P] = 0) :
    Var[calibratedValue raw masterDark flat; P] =
      (Var[raw; P] + Var[masterDark; P]) / flat ^ 2 := by
  rw [calibratedValue_eq, variance_const_mul, variance_fun_sub raw_finite dark_finite,
    uncorrelated]
  ring

/-!

## B. Mean

-/

variable {light : Ω → ℝ≥0} {count : Ω → ℕ} {read : Ω → ℝ}
  {telescopeLight transmission darkElectrons readNoise scintillation gain bias darkLevel : ℝ}

/-- The mean calibrated value is the mean raw value minus the master dark, divided by the flat. Lean
sets division by zero to zero, so a zero gain or flat has no physical meaning. -/
theorem mean_calibratedValue
    (h : PixelAssumptions P light count read (transmission * telescopeLight + darkElectrons)
      readNoise scintillation) :
    ∫ ω, calibratedValue (pixelValue count read gain bias) (fun _ => darkLevel) flat ω ∂P =
      calibratedMean telescopeLight transmission darkElectrons gain bias darkLevel flat := by
  rw [integral_calibratedValue ((memLp_pixelValue h).integrable one_le_two) (integrable_const _),
    mean_pixelValue h, integral_const, probReal_univ, one_smul]
  rfl

lemma calibratedMean_exact_masters (transmission_nonzero : transmission ≠ 0) :
    calibratedMean telescopeLight transmission darkElectrons gain bias
      (bias + darkElectrons / gain) transmission = telescopeLight / gain := by
  have subtracted : (transmission * telescopeLight + darkElectrons) / gain + bias -
      (bias + darkElectrons / gain) = transmission * (telescopeLight / gain) := by
    ring
  rw [calibratedMean, pixelMean, subtracted, mul_div_cancel_left₀ _ transmission_nonzero]

/-- With a master dark equal to the mean dark level and the true flat, the mean calibrated value is
the light at the telescope divided by the gain. -/
theorem mean_calibratedValue_of_exact_masters (transmission_nonzero : transmission ≠ 0)
    (h : PixelAssumptions P light count read (transmission * telescopeLight + darkElectrons)
      readNoise scintillation) :
    ∫ ω, calibratedValue (pixelValue count read gain bias)
        (fun _ => bias + darkElectrons / gain) transmission ω ∂P = telescopeLight / gain := by
  rw [mean_calibratedValue h, calibratedMean_exact_masters transmission_nonzero]

/-!

## C. Variance

-/

/-- For given master frames, the variance of the calibrated value is the pixel variance divided by
the flat squared. -/
theorem variance_calibratedValue
    (h : PixelAssumptions P light count read (transmission * telescopeLight + darkElectrons)
      readNoise scintillation) :
    Var[calibratedValue (pixelValue count read gain bias) (fun _ => darkLevel) flat; P] =
      calibratedVariance telescopeLight transmission darkElectrons readNoise scintillation gain
        flat 0 := by
  rw [variance_calibratedValue_uncorrelated (memLp_pixelValue h) (memLp_const _)
      (covariance_const_right _), variance_pixelValue h, variance_const_fun, calibratedVariance, sq]

/-- A master dark with noise of its own, independent of the frame, adds its variance divided by the
flat squared. -/
theorem variance_calibratedValue_noisy_masterDark
    (h : PixelAssumptions P light count read (transmission * telescopeLight + darkElectrons)
      readNoise scintillation)
    (dark_finite : MemLp masterDark 2 P)
    (dark_independent : IndepFun (fun ω => ((count ω : ℝ), read ω)) masterDark P) :
    Var[calibratedValue (pixelValue count read gain bias) masterDark flat; P] =
      calibratedVariance telescopeLight transmission darkElectrons readNoise scintillation gain
        flat (Var[masterDark; P]) := by
  have uncorrelated := (indepFun_pixelValue (gain := gain) (bias := bias)
    dark_independent).covariance_eq_zero (memLp_pixelValue h) dark_finite
  rw [variance_calibratedValue_uncorrelated (memLp_pixelValue h) dark_finite uncorrelated,
    variance_pixelValue h, calibratedVariance, sq]

/-!

## D. A shared master dark

-/

/-- Two independent frames calibrated with the same master dark have a covariance equal to the
variance of the master dark divided by the flat squared. -/
theorem covariance_calibratedValue_shared_masterDark {raw₁ raw₂ : Ω → ℝ}
    (raw₁_finite : MemLp raw₁ 2 P) (raw₂_finite : MemLp raw₂ 2 P)
    (dark_finite : MemLp masterDark 2 P) (independent_frames : IndepFun raw₁ raw₂ P)
    (independent₁ : IndepFun raw₁ masterDark P) (independent₂ : IndepFun raw₂ masterDark P) :
    cov[calibratedValue raw₁ masterDark flat, calibratedValue raw₂ masterDark flat; P] =
      Var[masterDark; P] / flat ^ 2 := by
  have second : MemLp (fun ω => raw₂ ω - masterDark ω) 2 P := raw₂_finite.sub dark_finite
  rw [calibratedValue_eq, calibratedValue_eq, covariance_const_mul_left,
    covariance_const_mul_right, covariance_fun_sub_left raw₁_finite dark_finite second,
    covariance_fun_sub_right raw₁_finite raw₂_finite dark_finite,
    covariance_fun_sub_right dark_finite raw₂_finite dark_finite,
    independent_frames.covariance_eq_zero raw₁_finite raw₂_finite,
    independent₁.covariance_eq_zero raw₁_finite dark_finite,
    independent₂.symm.covariance_eq_zero dark_finite raw₂_finite,
    covariance_self dark_finite.aemeasurable]
  ring

lemma sum_calibratedValue_div_card {n : ℕ} (n_pos : 0 < n) (raws : Fin n → Ω → ℝ) :
    (fun ω => (∑ i, calibratedValue (raws i) masterDark flat ω) / n) =
      calibratedValue (fun ω => (∑ i, raws i ω) / n) masterDark flat := by
  have nonzero : (n : ℝ) ≠ 0 := by positivity
  funext ω
  simp only [calibratedValue]
  rw [← Finset.sum_div, Finset.sum_sub_distrib, Finset.sum_const, Finset.card_univ,
    Fintype.card_fin, nsmul_eq_mul]
  field_simp
  try ring

/-- The mean of several frames calibrated with one master dark keeps the whole variance of the
master dark, while the frames' own variance falls with their number. -/
theorem variance_mean_calibratedValue {frames : ℕ} (frames_pos : 0 < frames)
    {raws : Fin frames → Ω → ℝ} {frameVariance : ℝ} (raws_finite : ∀ i, MemLp (raws i) 2 P)
    (dark_finite : MemLp masterDark 2 P)
    (independent_frames : Pairwise fun i j => IndepFun (raws i) (raws j) P)
    (independent_dark : ∀ i, IndepFun (raws i) masterDark P)
    (same_variance : ∀ i, Var[raws i; P] = frameVariance) :
    Var[fun ω => (∑ i, calibratedValue (raws i) masterDark flat ω) / frames; P] =
      (frameVariance / frames + Var[masterDark; P]) / flat ^ 2 := by
  have uncorrelated := covariance_sum_div_left raws_finite dark_finite fun i =>
    (independent_dark i).covariance_eq_zero (raws_finite i) dark_finite
  rw [sum_calibratedValue_div_card frames_pos,
    variance_calibratedValue_uncorrelated (memLp_sum_div_card raws_finite) dark_finite
      uncorrelated,
    variance_sum_div_card frames_pos raws_finite independent_frames same_variance]

end MeasurementEquations
