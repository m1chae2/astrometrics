import Mathlib
import MeasurementEquations.CameraPixel.Basic

/-!

# Consistency of the camera pixel noise model

## i. Overview

A camera pixel value varies through photon noise, read noise and scintillation (twinkling). This
file shows that the assumptions of that noise model can hold together, so the results about the
pixel value are not empty.

## ii. Key results

- `pixelAssumptions_possible` gives light, electron counts and read noise that satisfy
  `PixelAssumptions`.

## iii. Table of contents

- A. A distribution with two outcomes
- B. The assumptions can hold together

## iv. References

None.

-/

open MeasureTheory ProbabilityTheory
open scoped NNReal ENNReal

namespace MeasurementEquations

/-!

## A. A distribution with two outcomes

-/

/-- The probability distribution that gives `first` with probability `chance` and `second`
otherwise. -/
noncomputable def twoOutcomes {α : Type*} [MeasurableSpace α] (chance : ℝ) (first second : α) :
    Measure α :=
  ENNReal.ofReal chance • Measure.dirac first + ENNReal.ofReal (1 - chance) • Measure.dirac second

lemma isProbabilityMeasure_twoOutcomes {α : Type*} [MeasurableSpace α] {chance : ℝ}
    (nonneg : 0 ≤ chance) (le_one : chance ≤ 1) (first second : α) :
    IsProbabilityMeasure (twoOutcomes chance first second) := by
  constructor
  simp only [twoOutcomes, add_apply, smul_apply, measure_univ,
    smul_eq_mul, mul_one]
  rw [← ENNReal.ofReal_add nonneg (by linarith)]
  simp

lemma memLp_twoOutcomes {α : Type*} [MeasurableSpace α] [MeasurableSingletonClass α] (chance : ℝ)
    (first second : α) (value : α → ℝ) : MemLp value 2 (twoOutcomes chance first second) := by
  have at_point : ∀ point : α, MemLp value 2 (Measure.dirac point) := fun point =>
    (memLp_const (value point)).ae_eq (ae_eq_dirac value).symm
  exact ((at_point first).smul_measure ENNReal.ofReal_ne_top).add_measure
    ((at_point second).smul_measure ENNReal.ofReal_ne_top)

lemma integral_twoOutcomes {α : Type*} [MeasurableSpace α] [MeasurableSingletonClass α] {chance : ℝ}
    (nonneg : 0 ≤ chance) (le_one : chance ≤ 1) (first second : α) (value : α → ℝ) :
    ∫ x, value x ∂twoOutcomes chance first second =
      chance * value first + (1 - chance) * value second := by
  have integrable_at : ∀ point : α, Integrable value (Measure.dirac point) := fun point =>
    integrable_dirac eNorm_lt_top
  rw [twoOutcomes, integral_add_measure ((integrable_at first).smul_measure ENNReal.ofReal_ne_top)
    ((integrable_at second).smul_measure ENNReal.ofReal_ne_top), integral_smul_measure,
    integral_smul_measure, integral_dirac, integral_dirac, ENNReal.toReal_ofReal nonneg,
    ENNReal.toReal_ofReal (by linarith : (0 : ℝ) ≤ 1 - chance), smul_eq_mul, smul_eq_mul]

/-!

## B. The assumptions can hold together

-/

/-- The noise model of a pixel can be satisfied for any positive mean number of electrons, any read
noise and any scintillation. -/
theorem pixelAssumptions_possible (electrons readNoise scintillation : ℝ)
    (electrons_pos : 0 < electrons) :
    ∃ (Ω : Type) (_ : MeasurableSpace Ω) (P : Measure Ω) (_ : IsProbabilityMeasure P)
      (light : Ω → ℝ≥0) (count : Ω → ℕ) (read : Ω → ℝ),
      PixelAssumptions P light count read electrons readNoise scintillation := by
  -- Take a light of 0 or `bright`, and a read noise of plus or minus `readNoise`.
  have total_pos : 0 < electrons ^ 2 + scintillation ^ 2 := by positivity
  set chance := scintillation ^ 2 / (electrons ^ 2 + scintillation ^ 2) with chance_def
  set bright : ℝ≥0 := Real.toNNReal ((electrons ^ 2 + scintillation ^ 2) / electrons)
    with bright_def
  have bright_value : (bright : ℝ) = (electrons ^ 2 + scintillation ^ 2) / electrons :=
    Real.coe_toNNReal _ (by positivity)
  have nonneg : 0 ≤ chance := by positivity
  have le_one : chance ≤ 1 := by
    rw [chance_def, div_le_one total_pos]
    nlinarith
  have half_nonneg : (0 : ℝ) ≤ 1 / 2 := by norm_num
  have half_le_one : (1 / 2 : ℝ) ≤ 1 := by norm_num
  set lightLaw := twoOutcomes chance (0 : ℝ≥0) bright with lightLaw_def
  set signLaw := twoOutcomes (1 / 2 : ℝ) true false with signLaw_def
  have : IsProbabilityMeasure lightLaw := isProbabilityMeasure_twoOutcomes nonneg le_one _ _
  have : IsProbabilityMeasure signLaw :=
    isProbabilityMeasure_twoOutcomes half_nonneg half_le_one _ _
  set joint := lightLaw ⊗ₘ photonCounting with joint_def
  set noise : Bool → ℝ := fun sign => if sign then readNoise else -readNoise with noise_def
  refine ⟨(ℝ≥0 × ℕ) × Bool, inferInstance, joint.prod signLaw, inferInstance,
    fun ω => ω.1.1, fun ω => ω.1.2, fun ω => noise ω.2, ?_⟩
  have pair_law : MeasurePreserving (fun ω : (ℝ≥0 × ℕ) × Bool => ω.1) (joint.prod signLaw) joint :=
    measurePreserving_fst
  have first_law : MeasurePreserving (Prod.fst : ℝ≥0 × ℕ → ℝ≥0) joint lightLaw :=
    ⟨measurable_fst, Measure.fst_compProd lightLaw photonCounting⟩
  have light_law : MeasurePreserving (fun ω : (ℝ≥0 × ℕ) × Bool => ω.1.1) (joint.prod signLaw)
      lightLaw := first_law.comp pair_law
  have sign_law : MeasurePreserving (fun ω : (ℝ≥0 × ℕ) × Bool => ω.2) (joint.prod signLaw)
      signLaw := measurePreserving_snd
  have light_average : ∀ value : ℝ≥0 → ℝ, Measurable value →
      ∫ ω, value ω.1.1 ∂(joint.prod signLaw) = chance * value 0 + (1 - chance) * value bright := by
    intro value measurable_value
    rw [← integral_map light_law.aemeasurable measurable_value.aestronglyMeasurable,
      light_law.map_eq, lightLaw_def, integral_twoOutcomes nonneg le_one]
  have sign_average : ∀ value : Bool → ℝ,
      ∫ ω, value ω.2 ∂(joint.prod signLaw) = 1 / 2 * value true + (1 - 1 / 2) * value false := by
    intro value
    rw [← integral_map sign_law.aemeasurable
      (measurable_of_finite value).aestronglyMeasurable, sign_law.map_eq, signLaw_def,
      integral_twoOutcomes half_nonneg half_le_one]
  have light_finite : MemLp (fun ω : (ℝ≥0 × ℕ) × Bool => (ω.1.1 : ℝ)) 2 (joint.prod signLaw) :=
    (memLp_twoOutcomes chance (0 : ℝ≥0) bright fun r => (r : ℝ)).comp_measurePreserving light_law
  have read_finite : MemLp (fun ω : (ℝ≥0 × ℕ) × Bool => noise ω.2) 2 (joint.prod signLaw) :=
    (memLp_twoOutcomes (1 / 2) true false noise).comp_measurePreserving sign_law
  have light_mean : ∫ ω, (ω.1.1 : ℝ) ∂(joint.prod signLaw) = electrons := by
    rw [light_average (fun r => (r : ℝ)) (by fun_prop), bright_value, chance_def]
    simp only [NNReal.coe_zero]
    field_simp
    ring
  have read_mean : ∫ ω, noise ω.2 ∂(joint.prod signLaw) = 0 := by
    rw [sign_average noise]
    simp only [noise_def, ite_true, Bool.false_eq_true, ite_false]
    ring
  refine
    { light_finite := light_finite
      light_mean := light_mean
      light_variance := ?_
      photon_noise := ?_
      read_finite := read_finite
      read_mean := read_mean
      read_variance := ?_
      read_independent := ?_ }
  · rw [variance_eq_sub light_finite]
    simp only [Pi.pow_apply]
    rw [light_mean, light_average (fun r => (r : ℝ) ^ 2) (by fun_prop), bright_value, chance_def]
    simp only [NNReal.coe_zero]
    field_simp
    ring
  · unfold HasCondDistrib
    rw [light_law.map_eq]
    exact ⟨pair_law.aemeasurable, pair_law.map_eq⟩
  · rw [variance_eq_sub read_finite]
    simp only [Pi.pow_apply]
    rw [read_mean, sign_average fun sign => noise sign ^ 2]
    simp only [noise_def, ite_true, Bool.false_eq_true, ite_false]
    ring
  · exact indepFun_prod (μ := joint) (ν := signLaw) (X := fun p : ℝ≥0 × ℕ => (p.2 : ℝ))
      (Y := noise) (by fun_prop) (measurable_of_finite noise)

end MeasurementEquations
