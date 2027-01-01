import Mathlib
import MeasurementEquations.EquivalentWidth.Basic
import MeasurementEquations.Mathematics.Gaussian

/-!

# Equivalent width of a Gaussian line

## i. Overview

A Gaussian spectral line takes a bell-shaped part out of the continuum, or adds one. This file
proves that the strength of such a line is its equivalent width, also after instrumental broadening
on a flat continuum.

## ii. Key results

- `gaussianLine` is a spectrum with one Gaussian line.
- `equivalentWidth_gaussianLine` shows that the strength of the line is its equivalent width.
- `equivalentWidth_blur_gaussianLine` shows that instrumental broadening keeps it.
- `equivalentWidth_two_gaussianLines` gives the equivalent width of two overlapping lines.

## iii. Table of contents

- A. The line
- B. Equivalent width
- C. Instrumental broadening
- D. Two lines

## iv. References

* K. Vollmann and T. Eversberg, "Remarks on statistical errors in equivalent widths",
  Astronomische Nachrichten 327 (2006), section 2, equation (1).
  https://arxiv.org/abs/astro-ph/0606341

-/

open MeasureTheory Real

namespace MeasurementEquations

/-!

## A. The line

-/

/-- The depth of a Gaussian line as a fraction of the continuum, for a line with center `center`,
standard deviation `sigma` and equivalent width `W`. -/
noncomputable def gaussianDepth (center sigma W wavelength : ℝ) : ℝ :=
  W / (sigma * √(2 * π)) * exp (-(wavelength - center) ^ 2 / (2 * sigma ^ 2))

/-- A spectrum with one Gaussian line on `continuum`. A positive `W` gives an absorption line and a
negative `W` an emission line. -/
noncomputable def gaussianLine (continuum : ℝ → ℝ) (center sigma W wavelength : ℝ) : ℝ :=
  continuum wavelength * (1 - gaussianDepth center sigma W wavelength)

variable {continuum : ℝ → ℝ} {center sigma W : ℝ}

lemma integrable_gaussianDepth (sigma_pos : 0 < sigma) :
    Integrable (gaussianDepth center sigma W) :=
  (integrable_exp_neg_sq_div center sigma_pos).const_mul _

lemma integral_gaussianDepth (sigma_pos : 0 < sigma) :
    ∫ wavelength, gaussianDepth center sigma W wavelength = W := by
  have sigma_nonzero : sigma ≠ 0 := sigma_pos.ne'
  have root_nonzero : √(2 * π) ≠ 0 := by positivity
  simp only [gaussianDepth, integral_const_mul, integral_exp_neg_sq_div center sigma_pos]
  field_simp

lemma abs_gaussianDepth_le (wavelength : ℝ) :
    |gaussianDepth center sigma W wavelength| ≤ |W / (sigma * √(2 * π))| := by
  have decays : -(wavelength - center) ^ 2 / (2 * sigma ^ 2) ≤ 0 :=
    div_nonpos_of_nonpos_of_nonneg (neg_nonpos.2 (sq_nonneg _)) (by positivity)
  rw [gaussianDepth, abs_mul, abs_exp]
  exact mul_le_of_le_one_right (abs_nonneg _) (exp_le_one_iff.2 decays)

/-!

## B. Equivalent width

-/

/-- A Gaussian line of strength `W` has the equivalent width `W` on every continuum that is nowhere
zero. -/
theorem equivalentWidth_gaussianLine (sigma_pos : 0 < sigma)
    (continuum_nonzero : ∀ wavelength, continuum wavelength ≠ 0) :
    equivalentWidth (gaussianLine continuum center sigma W) continuum = W := by
  have area := equivalentWidth_continuum_mul (depth := gaussianDepth center sigma W)
    continuum_nonzero
  exact area.trans (integral_gaussianDepth sigma_pos)

/-!

## C. Instrumental broadening

-/

lemma integrable_flat_sub_gaussianLine (level : ℝ) (sigma_pos : 0 < sigma) :
    Integrable fun wavelength =>
      level - gaussianLine (fun _ => level) center sigma W wavelength := by
  have depth := integrable_gaussianDepth (center := center) (W := W) sigma_pos
  refine (depth.const_mul level).congr (ae_of_all _ fun x => ?_)
  simp only [gaussianLine]
  ring

/-- Instrumental broadening that conserves flux keeps the equivalent width of a Gaussian line on a
flat continuum. -/
theorem equivalentWidth_blur_gaussianLine {kernel : ℝ → ℝ} {level : ℝ} (level_nonzero : level ≠ 0)
    (sigma_pos : 0 < sigma) (kernel_integrable : Integrable kernel)
    (no_light_lost : ∫ shift, kernel shift = 1) :
    equivalentWidth (blur kernel (gaussianLine (fun _ => level) center sigma W))
      (fun _ => level) = W := by
  rw [equivalentWidth_blur level_nonzero kernel_integrable no_light_lost
      (integrable_flat_sub_gaussianLine level sigma_pos),
    equivalentWidth_gaussianLine sigma_pos fun _ => level_nonzero]

/-!

## D. Two lines

-/

lemma gaussianLine_gaussianLine (center₂ sigma₂ W₂ : ℝ) :
    gaussianLine (gaussianLine continuum center sigma W) center₂ sigma₂ W₂ =
      fun x => continuum x * (1 - (gaussianDepth center sigma W x +
        gaussianDepth center₂ sigma₂ W₂ x -
        gaussianDepth center sigma W x * gaussianDepth center₂ sigma₂ W₂ x)) := by
  funext x
  simp only [gaussianLine]
  ring

/-- The equivalent width of two Gaussian lines that multiply is the sum of their strengths minus the
overlap of their depths. -/
theorem equivalentWidth_two_gaussianLines {center₂ sigma₂ W₂ : ℝ} (sigma_pos : 0 < sigma)
    (sigma₂_pos : 0 < sigma₂) (continuum_nonzero : ∀ wavelength, continuum wavelength ≠ 0) :
    equivalentWidth (gaussianLine (gaussianLine continuum center sigma W) center₂ sigma₂ W₂)
        continuum =
      W + W₂ - ∫ x, gaussianDepth center sigma W x * gaussianDepth center₂ sigma₂ W₂ x := by
  have first := integrable_gaussianDepth (center := center) (W := W) sigma_pos
  have second := integrable_gaussianDepth (center := center₂) (W := W₂) sigma₂_pos
  have overlap := first.mul_bdd second.aestronglyMeasurable
    (ae_of_all _ fun x => abs_gaussianDepth_le x)
  have sum : Integrable fun x =>
      gaussianDepth center sigma W x + gaussianDepth center₂ sigma₂ W₂ x := first.add second
  rw [gaussianLine_gaussianLine, equivalentWidth_continuum_mul continuum_nonzero,
    integral_sub sum overlap, integral_add first second, integral_gaussianDepth sigma_pos,
    integral_gaussianDepth sigma₂_pos]

end MeasurementEquations
