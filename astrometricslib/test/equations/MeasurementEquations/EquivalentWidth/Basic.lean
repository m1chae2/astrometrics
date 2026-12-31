import Mathlib

/-!

# Equivalent width of a spectral line

## i. Overview

The equivalent width of a spectral line is the width of a completely dark band that removes as much
light as the line. This file defines it and proves that instrumental broadening does not change it
for a flat continuum.

## ii. Key results

- `equivalentWidth` is the equivalent width of a spectrum for a given continuum.
- `blur` is the spectrum after instrumental broadening.
- `equivalentWidth_blur` shows that broadening keeps the equivalent width on a flat continuum.

## iii. Table of contents

- A. Definition
- B. Instrumental broadening

## iv. References

* K. Vollmann and T. Eversberg, "Remarks on statistical errors in equivalent widths", Astronomische
  Nachrichten 327 (2006), section 2, equation (1).
  https://arxiv.org/abs/astro-ph/0606341

-/

open MeasureTheory ProbabilityTheory Matrix

namespace MeasurementEquations

/-!

## A. Definition

-/

/-- The equivalent width `W`, the integral of `1 - spectrum / continuum` over wavelength.
`continuum` is the flux without the line. `W` is positive for an absorption line and negative
for an emission line. -/
noncomputable def equivalentWidth (spectrum continuum : ℝ → ℝ) : ℝ :=
  ∫ wavelength, (1 - spectrum wavelength / continuum wavelength)

/-- The equivalent width of a line is the area under its depth, where the depth is the fraction of
the continuum that the line removes. -/
lemma equivalentWidth_continuum_mul {continuum depth : ℝ → ℝ}
    (continuum_nonzero : ∀ wavelength, continuum wavelength ≠ 0) :
    equivalentWidth (fun x => continuum x * (1 - depth x)) continuum = ∫ x, depth x := by
  refine integral_congr_ae (ae_of_all _ fun x => ?_)
  simp only [mul_div_cancel_left₀ _ (continuum_nonzero x), sub_sub_cancel]

/-!

## B. Instrumental broadening

-/

/-- The spectrum after instrumental broadening, its convolution with `kernel`. -/
noncomputable def blur (kernel spectrum : ℝ → ℝ) (wavelength : ℝ) : ℝ :=
  ∫ shift, kernel shift * spectrum (wavelength - shift)

/-- Instrumental broadening that conserves flux does not change the equivalent width of a line on a
flat continuum. -/
theorem equivalentWidth_blur {kernel spectrum : ℝ → ℝ} {level : ℝ} (hlevel : level ≠ 0)
    (kernel_integrable : Integrable kernel) (no_light_lost : ∫ shift, kernel shift = 1)
    (line_integrable : Integrable fun wavelength => level - spectrum wavelength) :
    equivalentWidth (blur kernel spectrum) (fun _ => level) =
      equivalentWidth spectrum (fun _ => level) := by
  set dip := fun wavelength => level - spectrum wavelength with dip_def
  -- The broadened line depth exists at almost every wavelength. The integral needs no more.
  have exists_ae := kernel_integrable.ae_convolution_exists (ContinuousLinearMap.mul ℝ ℝ) line_integrable
  have blurred : (fun wavelength => 1 - blur kernel spectrum wavelength / level) =ᵐ[volume]
      fun wavelength =>
        convolution kernel dip (ContinuousLinearMap.mul ℝ ℝ) volume wavelength / level := by
    filter_upwards [exists_ae] with x exists_at
    have product_integrable : Integrable fun shift => kernel shift * dip (x - shift) := exists_at
    have blur_eq : blur kernel spectrum x = level - ∫ shift, kernel shift * dip (x - shift) := by
      have split : (fun shift => kernel shift * spectrum (x - shift)) =
          fun shift => kernel shift * level - kernel shift * dip (x - shift) := by
        funext shift
        simp only [dip_def]
        ring
      rw [blur, split, integral_sub (kernel_integrable.mul_const level) product_integrable,
        integral_mul_const, no_light_lost, one_mul]
    rw [blur_eq, convolution_def]
    simp only [ContinuousLinearMap.mul_apply']
    field_simp
    ring
  have unblurred : (fun wavelength => 1 - spectrum wavelength / level) =
      fun wavelength => dip wavelength / level := by
    funext x
    simp only [dip_def]
    field_simp
  unfold equivalentWidth
  rw [integral_congr_ae blurred, unblurred, integral_div, integral_div,
    integral_convolution _ kernel_integrable line_integrable, ContinuousLinearMap.mul_apply',
    no_light_lost, one_mul]

end MeasurementEquations
