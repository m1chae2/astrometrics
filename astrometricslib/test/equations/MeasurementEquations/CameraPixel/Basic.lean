import Mathlib
import MeasurementEquations.Mathematics.PoissonMoments
import MeasurementEquations.CameraPixel.Moments

/-!

# Noise of a camera pixel

## i. Overview

A camera pixel counts the electrons that light frees in it. Photon noise, read noise and
scintillation (the twinkling of stars) make its value vary from frame to frame. This file proves the
mean and the variance of the pixel value.

## ii. Key results

- `PixelAssumptions` is the noise model of one pixel.
- `mean_pixelValue` gives the mean pixel value.
- `variance_pixelValue` gives the variance of the pixel value.
- `rounding_error` bounds the error of rounding to digital steps.

## iii. Table of contents

- A. The pixel model
- B. Moments of the electron count
- C. Mean and variance of the pixel value
- D. Rounding to digital steps

## iv. References

* S. B. Howell, Handbook of CCD Astronomy, 2nd ed. (Cambridge University Press, 2006), section 4.4,
  Signal-to-noise ratio.
* OpenStax, Introductory Statistics 2e, section 4.6, Poisson Distribution.
  https://openstax.org/books/introductory-statistics-2e/pages/4-6-poisson-distribution
* J. Osborn, D. Föhring, V. S. Dhillon and R. W. Wilson, "Atmospheric scintillation in astronomical
  photometry", MNRAS 452, 1707 (2015). https://arxiv.org/abs/1506.06921

-/

open MeasureTheory ProbabilityTheory
open scoped NNReal ENNReal

namespace MeasurementEquations

/-!

## A. The pixel model

-/

/-- The value of an unsaturated pixel before rounding, `(count + read) / gain + bias`, in
analog-to-digital units (ADU). `count` is the number of electrons collected and `read` is the
read noise in electrons. -/
noncomputable def pixelValue {Ω : Type*} (count : Ω → ℕ) (read : Ω → ℝ) (gain bias : ℝ) (ω : Ω) : ℝ :=
  ((count ω : ℝ) + read ω) / gain + bias

/-- Photon noise, the Poisson distribution of the electron count for each mean number of
electrons. -/
noncomputable def photonCounting : Kernel ℝ≥0 ℕ where
  toFun := poissonMeasure
  measurable' := by
    refine Measure.measurable_of_measurable_coe _ fun s hs => ?_
    simp only [poissonMeasure, Measure.sum_apply _ hs, smul_apply, smul_eq_mul]
    exact Measurable.tsum fun n => by fun_prop

/-- The noise model of one camera pixel, with photon noise, read noise and scintillation. -/
structure PixelAssumptions {Ω : Type*} [MeasurableSpace Ω] (P : Measure Ω)
    (light : Ω → ℝ≥0) (count : Ω → ℕ) (read : Ω → ℝ)
    (electrons readNoise scintillation : ℝ) : Prop where
  /-- The light reaching the pixel, `light` in electrons, has a finite variance over frames. -/
  light_finite : MemLp (fun ω => (light ω : ℝ)) 2 P
  /-- The mean of the light over frames is `electrons`. -/
  light_mean : ∫ ω, (light ω : ℝ) ∂P = electrons
  /-- The standard deviation of the light over frames, from scintillation, is `scintillation`. -/
  light_variance : Var[fun ω => (light ω : ℝ); P] = scintillation ^ 2
  /-- For a given light, the electron count follows a Poisson distribution (photon noise). -/
  photon_noise : HasCondDistrib count light photonCounting P
  /-- The read noise has a finite variance. -/
  read_finite : MemLp read 2 P
  /-- The read noise has zero mean. -/
  read_mean : ∫ ω, read ω ∂P = 0
  /-- The standard deviation of the read noise is `readNoise`. -/
  read_variance : Var[read; P] = readNoise ^ 2
  /-- The read noise is independent of the electron count. -/
  read_independent : IndepFun (fun ω => (count ω : ℝ)) read P

variable {Ω : Type*} [MeasurableSpace Ω] {P : Measure Ω} [IsProbabilityMeasure P]
  {light : Ω → ℝ≥0} {count : Ω → ℕ} {read : Ω → ℝ}
  {electrons readNoise scintillation gain bias : ℝ}

/-!

## B. Moments of the electron count

-/

instance : IsMarkovKernel photonCounting :=
  ⟨fun r => by change IsProbabilityMeasure (poissonMeasure r); infer_instance⟩

lemma integral_count_pow
    (h : PixelAssumptions P light count read electrons readNoise scintillation) (k : ℕ)
    (moment : ℝ≥0 → ℝ) (moment_measurable : Measurable moment)
    (integrable_pow : ∀ r, Integrable (fun n : ℕ => (n : ℝ) ^ k) (poissonMeasure r))
    (integral_pow : ∀ r, ∫ n : ℕ, (n : ℝ) ^ k ∂poissonMeasure r = moment r)
    (moment_integrable : Integrable (fun ω => moment (light ω)) P) :
    Integrable (fun ω => (count ω : ℝ) ^ k) P ∧
      ∫ ω, (count ω : ℝ) ^ k ∂P = ∫ ω, moment (light ω) ∂P := by
  have law := h.photon_noise
  unfold HasCondDistrib at law
  have light_measurable : AEMeasurable light P := h.photon_noise.aemeasurable_fst
  have pair_measurable : Measurable fun p : ℝ≥0 × ℕ => (p.2 : ℝ) ^ k := by fun_prop
  have joint : Integrable (fun p : ℝ≥0 × ℕ => (p.2 : ℝ) ^ k) ((P.map light) ⊗ₘ photonCounting) := by
    rw [Measure.integrable_compProd_iff pair_measurable.aestronglyMeasurable]
    refine ⟨ae_of_all _ fun r => integrable_pow r, ?_⟩
    have norm_eq : (fun r => ∫ n : ℕ, ‖(n : ℝ) ^ k‖ ∂photonCounting r) = moment := by
      funext r
      simp only [norm_pow, Real.norm_natCast]
      exact integral_pow r
    rw [norm_eq, integrable_map_measure moment_measurable.aestronglyMeasurable light_measurable]
    exact moment_integrable
  constructor
  · have joint' := joint
    rw [← law.map_eq] at joint'
    exact (integrable_map_measure joint'.aestronglyMeasurable law.aemeasurable).1 joint'
  · calc ∫ ω, (count ω : ℝ) ^ k ∂P
        = ∫ p, (p.2 : ℝ) ^ k ∂((P.map light) ⊗ₘ photonCounting) := by
          rw [← law.map_eq, integral_map law.aemeasurable pair_measurable.aestronglyMeasurable]
      _ = ∫ r, ∫ n : ℕ, (n : ℝ) ^ k ∂photonCounting r ∂(P.map light) :=
          Measure.integral_compProd joint
      _ = ∫ r, moment r ∂(P.map light) := integral_congr_ae (ae_of_all _ fun r => integral_pow r)
      _ = ∫ ω, moment (light ω) ∂P :=
          integral_map light_measurable moment_measurable.aestronglyMeasurable

/-- The mean electron count is the mean light, and its variance is the sum of the photon noise and
scintillation variances. -/
lemma count_moments (h : PixelAssumptions P light count read electrons readNoise scintillation) :
    MemLp (fun ω => (count ω : ℝ)) 2 P ∧ ∫ ω, (count ω : ℝ) ∂P = electrons ∧
      Var[fun ω => (count ω : ℝ); P] = electrons + scintillation ^ 2 := by
  have light_integrable : Integrable (fun ω => (light ω : ℝ)) P :=
    h.light_finite.integrable one_le_two
  have first := integral_count_pow h 1 (fun r => (r : ℝ)) (by fun_prop)
    integrable_poisson_count integral_poisson_count light_integrable
  have second := integral_count_pow h 2 (fun r => (r : ℝ) ^ 2 + r) (by fun_prop)
    integrable_poisson_count_sq integral_poisson_count_sq
    (h.light_finite.integrable_sq.add light_integrable)
  simp only [pow_one] at first
  have count_measurable : AEStronglyMeasurable (fun ω => (count ω : ℝ)) P :=
    first.1.aestronglyMeasurable
  have count_finite : MemLp (fun ω => (count ω : ℝ)) 2 P :=
    (memLp_two_iff_integrable_sq count_measurable).2 second.1
  have count_mean : ∫ ω, (count ω : ℝ) ∂P = electrons := first.2.trans h.light_mean
  refine ⟨count_finite, count_mean, ?_⟩
  have light_square : ∫ ω, (light ω : ℝ) ^ 2 ∂P = scintillation ^ 2 + electrons ^ 2 := by
    have split := variance_eq_sub h.light_finite
    simp only [Pi.pow_apply] at split
    rw [h.light_variance, h.light_mean] at split
    linarith
  rw [variance_eq_sub count_finite]
  simp only [Pi.pow_apply]
  rw [count_mean, second.2, integral_add h.light_finite.integrable_sq light_integrable,
    light_square, h.light_mean]
  ring

lemma pixelValue_eq (count : Ω → ℕ) (read : Ω → ℝ) (gain bias : ℝ) :
    pixelValue count read gain bias = fun ω => gain⁻¹ * ((count ω : ℝ) + read ω) + bias := by
  funext ω
  exact congrArg (· + bias) (div_eq_inv_mul _ _)

lemma memLp_pixelValue (h : PixelAssumptions P light count read electrons readNoise scintillation) :
    MemLp (pixelValue count read gain bias) 2 P := by
  rw [pixelValue_eq]
  exact (((count_moments h).1.add h.read_finite).const_mul gain⁻¹).add (memLp_const bias)

lemma indepFun_pixelValue {other : Ω → ℝ}
    (independent : IndepFun (fun ω => ((count ω : ℝ), read ω)) other P) :
    IndepFun (pixelValue count read gain bias) other P :=
  independent.comp (φ := fun p : ℝ × ℝ => (p.1 + p.2) / gain + bias) (by fun_prop) measurable_id

/-!

## C. Mean and variance of the pixel value

-/

/-- The mean pixel value is the mean number of electrons divided by the gain, plus the bias. Lean
sets division by zero to zero, so the case of zero gain has no physical meaning. -/
theorem mean_pixelValue
    (h : PixelAssumptions P light count read electrons readNoise scintillation) :
    ∫ ω, pixelValue count read gain bias ω ∂P = pixelMean electrons gain bias := by
  obtain ⟨count_finite, count_mean, -⟩ := count_moments h
  have count_integrable : Integrable (fun ω => (count ω : ℝ)) P :=
    count_finite.integrable one_le_two
  have read_integrable : Integrable read P := h.read_finite.integrable one_le_two
  have sum_integrable : Integrable (fun ω => ((count ω : ℝ) + read ω) / gain) P :=
    (count_integrable.add read_integrable).div_const gain
  unfold pixelValue pixelMean
  rw [integral_add sum_integrable (integrable_const bias), integral_div,
    integral_add count_integrable read_integrable, count_mean, h.read_mean, integral_const]
  simp

/-- The variance of the pixel value is the sum of the photon noise, read noise and scintillation
variances divided by the gain squared. Lean sets division by zero to zero, so the case of zero
gain has no physical meaning. -/
theorem variance_pixelValue
    (h : PixelAssumptions P light count read electrons readNoise scintillation) :
    Var[pixelValue count read gain bias; P] =
      pixelVariance electrons readNoise scintillation gain := by
  obtain ⟨count_finite, -, count_variance⟩ := count_moments h
  have sum_variance : Var[fun ω => (count ω : ℝ) + read ω; P] =
      electrons + scintillation ^ 2 + readNoise ^ 2 := by
    rw [h.read_independent.variance_fun_add count_finite h.read_finite, count_variance,
      h.read_variance]
  have value_eq : pixelValue count read gain bias =
      fun ω => gain⁻¹ * ((count ω : ℝ) + read ω) + bias := by
    funext ω
    rw [pixelValue, div_eq_inv_mul]
  have scaled_measurable : AEStronglyMeasurable (fun ω => gain⁻¹ * ((count ω : ℝ) + read ω)) P :=
    ((count_finite.add h.read_finite).const_mul gain⁻¹).aestronglyMeasurable
  rw [value_eq, variance_add_const scaled_measurable, variance_const_mul, sum_variance,
    pixelVariance]
  ring

/-!

## D. Rounding to digital steps

-/

/-- Rounding a value to the nearest digital step changes it by at most half a step. -/
theorem rounding_error (value step : ℝ) (hstep : 0 < step) :
    |round (value / step) * step - value| ≤ step / 2 := by
  have half := abs_sub_round (value / step)
  have rewritten : (round (value / step) : ℝ) * step - value =
      -((value / step - round (value / step)) * step) := by
    field_simp
    ring
  rw [rewritten, abs_neg, abs_mul, abs_of_pos hstep]
  nlinarith

end MeasurementEquations
