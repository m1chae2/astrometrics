import Mathlib

/-!

# Measurement of the equivalent width from samples

## i. Overview

The equivalent width of a spectral line is the width of a completely dark band that removes as much
light as the line. A measurement fits the continuum to the samples on both sides of the line and
adds up the missing light over the samples on the line. This file proves when that measurement is
exact, and gives its systematic error otherwise.

## ii. Key results

- `fitContinuum` is the least-squares fit of the continuum.
- `measuredWidth` is the measured equivalent width.
- `measuredWidth_eq` shows that a measurement without noise is exact.
- `measuredWidth_sub_sampledWidth` gives the error caused by another feature beside the line.

## iii. Table of contents

- A. Continuum fit
- B. Measured equivalent width
- C. Exactness and systematic error

## iv. References

* K. Vollmann and T. Eversberg, "Remarks on statistical errors in equivalent widths", Astronomische
  Nachrichten 327 (2006), section 2, equation (1).
  https://arxiv.org/abs/astro-ph/0606341

-/

open MeasureTheory ProbabilityTheory Matrix

namespace MeasurementEquations

/-!

## A. Continuum fit

The continuum bands are the samples on both sides of the line. The line window holds the samples on
the line.

-/

variable {band window power : Type*} [Fintype band] [Fintype window] [Fintype power]
  [DecidableEq power]

/-- The coefficients of the least-squares polynomial fit of the continuum to the continuum bands.
Each row of `bandPowers` holds the powers of one sample's wavelength, and `bandLight` holds the
flux. -/
noncomputable def fitContinuum (bandPowers : Matrix band power ℝ) (bandLight : band → ℝ) : power → ℝ :=
  (bandPowersᵀ * bandPowers)⁻¹ *ᵥ (bandPowersᵀ *ᵥ bandLight)

/-!

## B. Measured equivalent width

-/

/-- The equivalent width `W` measured from samples, with the continuum fitted in the continuum bands
and carried into the line window. `spacing` is the wavelength width of each sample in the line
window. -/
noncomputable def measuredWidth (bandPowers : Matrix band power ℝ) (windowPowers : Matrix window power ℝ)
    (spacing : window → ℝ) (bandLight : band → ℝ) (windowLight : window → ℝ) : ℝ :=
  ∑ i, spacing i * (1 - windowLight i / (windowPowers *ᵥ fitContinuum bandPowers bandLight) i)

/-- The equivalent width `W` of the samples in the line window for the continuum `trueContinuum`. -/
noncomputable def sampledWidth (spacing windowLight trueContinuum : window → ℝ) : ℝ :=
  ∑ i, spacing i * (1 - windowLight i / trueContinuum i)

/-!

## C. Exactness and systematic error

-/

variable {bandPowers : Matrix band power ℝ} {windowPowers : Matrix window power ℝ}
  {spacing windowLight : window → ℝ} {continuum : power → ℝ}

lemma fitContinuum_add (first second : band → ℝ) :
    fitContinuum bandPowers (first + second) =
      fitContinuum bandPowers first + fitContinuum bandPowers second := by
  simp only [fitContinuum, mulVec_add]

/-- The continuum fit recovers a polynomial continuum without noise exactly. -/
lemma fitContinuum_exact (enough_samples : IsUnit (bandPowersᵀ * bandPowers)) :
    fitContinuum bandPowers (bandPowers *ᵥ continuum) = continuum := by
  rw [fitContinuum, mulVec_mulVec continuum bandPowersᵀ, mulVec_mulVec,
    nonsing_inv_mul _ ((isUnit_iff_isUnit_det _).1 enough_samples), one_mulVec]

omit [Fintype window] in
lemma window_fit_eq (bandLight : band → ℝ) :
    windowPowers *ᵥ fitContinuum bandPowers bandLight =
      (windowPowers * (bandPowersᵀ * bandPowers)⁻¹ * bandPowersᵀ) *ᵥ bandLight := by
  simp only [fitContinuum, mulVec_mulVec, Matrix.mul_assoc]

/-- Without noise and with only continuum in the continuum bands, the measured equivalent width is
the one for the true continuum. Where the true continuum is zero, the value has no physical
meaning. -/
theorem measuredWidth_eq (enough_samples : IsUnit (bandPowersᵀ * bandPowers)) :
    measuredWidth bandPowers windowPowers spacing (bandPowers *ᵥ continuum) windowLight =
      sampledWidth spacing windowLight (windowPowers *ᵥ continuum) := by
  rw [measuredWidth, sampledWidth, fitContinuum_exact enough_samples]

/-- Another feature in the continuum bands, such as a telluric oxygen band, gives the measured
equivalent width a systematic error of known size. -/
theorem measuredWidth_sub_sampledWidth (enough_samples : IsUnit (bandPowersᵀ * bandPowers))
    (other : band → ℝ)
    (true_nonzero : ∀ i, (windowPowers *ᵥ continuum) i ≠ 0)
    (fitted_nonzero :
      ∀ i, (windowPowers *ᵥ (continuum + fitContinuum bandPowers other)) i ≠ 0) :
    measuredWidth bandPowers windowPowers spacing (bandPowers *ᵥ continuum + other) windowLight -
        sampledWidth spacing windowLight (windowPowers *ᵥ continuum) =
      ∑ i, spacing i * windowLight i * (windowPowers *ᵥ fitContinuum bandPowers other) i /
        ((windowPowers *ᵥ continuum) i *
          (windowPowers *ᵥ (continuum + fitContinuum bandPowers other)) i) := by
  rw [measuredWidth, sampledWidth, fitContinuum_add, fitContinuum_exact enough_samples,
    ← Finset.sum_sub_distrib]
  refine Finset.sum_congr rfl fun i _ => ?_
  have true_at := true_nonzero i
  have fitted_at := fitted_nonzero i
  rw [mulVec_add, Pi.add_apply] at fitted_at ⊢
  field_simp
  ring

end MeasurementEquations
