import Mathlib.Analysis.SpecialFunctions.Gaussian.GaussianIntegral

/-!

# Integrals of a shifted Gaussian

## i. Overview

A Gaussian with standard deviation `sigma` around a center `c` has a finite integral, equal to
`sigma * √(2 π)`.

## ii. Key results

- `integrable_exp_neg_sq_div` shows that the shifted Gaussian can be integrated.
- `integral_exp_neg_sq_div` gives its integral.

## iii. Table of contents

- A. The shifted Gaussian

## iv. References

None.

-/

open MeasureTheory Real

namespace MeasurementEquations

/-!

## A. The shifted Gaussian

-/

lemma exp_neg_sq_div_eq (c sigma x : ℝ) :
    exp (-(x - c) ^ 2 / (2 * sigma ^ 2)) = exp (-(1 / (2 * sigma ^ 2)) * (x - c) ^ 2) := by
  ring_nf

lemma integrable_exp_neg_sq_div (c : ℝ) {sigma : ℝ} (sigma_pos : 0 < sigma) :
    Integrable fun x : ℝ => exp (-(x - c) ^ 2 / (2 * sigma ^ 2)) := by
  simp only [exp_neg_sq_div_eq]
  exact (integrable_exp_neg_mul_sq (b := 1 / (2 * sigma ^ 2)) (by positivity)).comp_sub_right c

/-- The integral of a Gaussian with standard deviation `sigma` is `sigma * √(2 π)`. -/
lemma integral_exp_neg_sq_div (c : ℝ) {sigma : ℝ} (sigma_pos : 0 < sigma) :
    ∫ x : ℝ, exp (-(x - c) ^ 2 / (2 * sigma ^ 2)) = sigma * √(2 * π) := by
  have width : π / (1 / (2 * sigma ^ 2)) = sigma ^ 2 * (2 * π) := by
    field_simp
  simp only [exp_neg_sq_div_eq]
  rw [integral_sub_right_eq_self (fun x => exp (-(1 / (2 * sigma ^ 2)) * x ^ 2)) c,
    integral_gaussian, width, sqrt_mul (sq_nonneg sigma), sqrt_sq sigma_pos.le]

end MeasurementEquations
