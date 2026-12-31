import Mathlib
import MeasurementEquations.PoissonMoments
import MeasurementEquations.Calculate

/-!
# The noise of one camera pixel

How light becomes a pixel value, and how much that value scatters from frame
to frame. This is the model of the camera: electrons are counted
(photon noise), the electronics add read noise, the sum is divided by the gain
and the bias is added. The light itself varies a little because the star
twinkles.
-/

open MeasureTheory ProbabilityTheory
open scoped NNReal ENNReal

namespace MeasurementEquations

-- `pixelMean` and `pixelVariance`, the formulas of Statements 1 and 2, are in `Calculate.lean`,
-- which the table program uses too.

/-- The pixel value of one exposure, before rounding, for a pixel that is not
full: counted electrons plus read noise, over the gain, plus the bias. -/
noncomputable def pixelValue {Ω : Type*} (count : Ω → ℕ) (read : Ω → ℝ) (gain bias : ℝ) (ω : Ω) : ℝ :=
  ((count ω : ℝ) + read ω) / gain + bias

/-- The Poisson distribution, for every brightness. -/
noncomputable def photonCounting : Kernel ℝ≥0 ℕ where
  toFun := poissonMeasure
  measurable' := by
    refine Measure.measurable_of_measurable_coe _ fun s hs => ?_
    simp only [poissonMeasure, Measure.sum_apply _ hs, smul_apply, smul_eq_mul]
    exact Measurable.tsum fun n => by fun_prop

/-- **What we assume about one pixel.** -/
structure PixelAssumptions {Ω : Type*} [MeasurableSpace Ω] (P : Measure Ω)
    (light : Ω → ℝ≥0) (count : Ω → ℕ) (read : Ω → ℝ)
    (electrons readNoise twinkling : ℝ) : Prop where
  /-- The light varies from frame to frame, with a finite scatter. -/
  light_finite : MemLp (fun ω => (light ω : ℝ)) 2 P
  /-- Its average is `electrons`. -/
  light_mean : ∫ ω, (light ω : ℝ) ∂P = electrons
  /-- Its scatter is `twinkling`. -/
  light_scatter : Var[fun ω => (light ω : ℝ); P] = twinkling ^ 2
  /-- Photon noise: for a given light, the count follows the Poisson law. -/
  photon_noise : HasCondDistrib count light photonCounting P
  /-- The read noise has a finite scatter. -/
  read_finite : MemLp read 2 P
  /-- The read noise averages zero. -/
  read_mean : ∫ ω, read ω ∂P = 0
  /-- Its scatter is `readNoise`. -/
  read_scatter : Var[read; P] = readNoise ^ 2
  /-- The read noise has nothing to do with the number of electrons. -/
  read_independent : IndepFun (fun ω => (count ω : ℝ)) read P

variable {Ω : Type*} [MeasurableSpace Ω] {P : Measure Ω} [IsProbabilityMeasure P]
  {light : Ω → ℝ≥0} {count : Ω → ℕ} {read : Ω → ℝ}
  {electrons readNoise twinkling gain bias : ℝ}

/-- The Poisson law is a probability distribution at every brightness. -/
instance : IsMarkovKernel photonCounting :=
  ⟨fun r => by change IsProbabilityMeasure (poissonMeasure r); infer_instance⟩

/-- The average of a power of the count is the average, over the light, of that Poisson moment. -/
lemma integral_count_pow
    (h : PixelAssumptions P light count read electrons readNoise twinkling) (k : ℕ)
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

/-- The count has a finite scatter, its average is `electrons`, and its scatter squared is
photon noise plus twinkling. -/
lemma count_moments (h : PixelAssumptions P light count read electrons readNoise twinkling) :
    MemLp (fun ω => (count ω : ℝ)) 2 P ∧ ∫ ω, (count ω : ℝ) ∂P = electrons ∧
      Var[fun ω => (count ω : ℝ); P] = electrons + twinkling ^ 2 := by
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
  have light_square : ∫ ω, (light ω : ℝ) ^ 2 ∂P = twinkling ^ 2 + electrons ^ 2 := by
    have split := variance_eq_sub h.light_finite
    simp only [Pi.pow_apply] at split
    rw [h.light_scatter, h.light_mean] at split
    linarith
  rw [variance_eq_sub count_finite]
  simp only [Pi.pow_apply]
  rw [count_mean, second.2, integral_add h.light_finite.integrable_sq light_integrable,
    light_square, h.light_mean]
  ring

/-- **Statement 1.** The average pixel value is the electrons over the gain, plus the bias. -/
theorem mean_pixelValue
    (h : PixelAssumptions P light count read electrons readNoise twinkling) :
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

/-- **Statement 2.** The scatter squared is photon noise, read noise and twinkling, and nothing else. -/
theorem variance_pixelValue
    (h : PixelAssumptions P light count read electrons readNoise twinkling) :
    Var[pixelValue count read gain bias; P] = pixelVariance electrons readNoise twinkling gain := by
  obtain ⟨count_finite, -, count_variance⟩ := count_moments h
  have sum_variance : Var[fun ω => (count ω : ℝ) + read ω; P] =
      electrons + twinkling ^ 2 + readNoise ^ 2 := by
    rw [h.read_independent.variance_fun_add count_finite h.read_finite, count_variance,
      h.read_scatter]
  have value_eq : pixelValue count read gain bias =
      fun ω => gain⁻¹ * ((count ω : ℝ) + read ω) + bias := by
    funext ω
    rw [pixelValue, div_eq_inv_mul]
  have scaled_measurable : AEStronglyMeasurable (fun ω => gain⁻¹ * ((count ω : ℝ) + read ω)) P :=
    ((count_finite.add h.read_finite).const_mul gain⁻¹).aestronglyMeasurable
  rw [value_eq, variance_add_const scaled_measurable, variance_const_mul, sum_variance,
    pixelVariance]
  ring

/-- **Statement 3.** Rounding to the camera's steps moves a value by at most half a step. -/
theorem rounding_error (value step : ℝ) (hstep : 0 < step) :
    |round (value / step) * step - value| ≤ step / 2 := by
  have half := abs_sub_round (value / step)
  have rewritten : (round (value / step) : ℝ) * step - value =
      -((value / step - round (value / step)) * step) := by
    field_simp
    ring
  rw [rewritten, abs_neg, abs_mul, abs_of_pos hstep]
  nlinarith

/-! ## The assumptions can all hold -/

/-- A chance law with two outcomes: `first` with chance `chance`, otherwise `second`. -/
noncomputable def twoOutcomes {α : Type*} [MeasurableSpace α] (chance : ℝ) (first second : α) :
    Measure α :=
  ENNReal.ofReal chance • Measure.dirac first + ENNReal.ofReal (1 - chance) • Measure.dirac second

/-- With a chance between 0 and 1, the two outcomes make a probability law. -/
lemma isProbabilityMeasure_twoOutcomes {α : Type*} [MeasurableSpace α] {chance : ℝ}
    (nonneg : 0 ≤ chance) (le_one : chance ≤ 1) (first second : α) :
    IsProbabilityMeasure (twoOutcomes chance first second) := by
  constructor
  simp only [twoOutcomes, add_apply, smul_apply, measure_univ,
    smul_eq_mul, mul_one]
  rw [← ENNReal.ofReal_add nonneg (by linarith)]
  simp

/-- Any value read off a two-outcome law has a finite scatter. -/
lemma memLp_twoOutcomes {α : Type*} [MeasurableSpace α] [MeasurableSingletonClass α] (chance : ℝ)
    (first second : α) (value : α → ℝ) : MemLp value 2 (twoOutcomes chance first second) := by
  have at_point : ∀ point : α, MemLp value 2 (Measure.dirac point) := fun point =>
    (memLp_const (value point)).ae_eq (ae_eq_dirac value).symm
  exact ((at_point first).smul_measure ENNReal.ofReal_ne_top).add_measure
    ((at_point second).smul_measure ENNReal.ofReal_ne_top)

/-- The average over two outcomes is each value times its chance. -/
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

/-- **The assumptions can all hold at once**, for every positive number of electrons, any read noise
and any twinkling, also above zero. This rules out proofs about nothing: if the assumptions
contradicted each other, Statements 1 and 2 would be true and would say nothing. -/
theorem pixelAssumptions_possible (electrons readNoise twinkling : ℝ)
    (electrons_pos : 0 < electrons) :
    ∃ (Ω : Type) (_ : MeasurableSpace Ω) (P : Measure Ω) (_ : IsProbabilityMeasure P)
      (light : Ω → ℝ≥0) (count : Ω → ℕ) (read : Ω → ℝ),
      PixelAssumptions P light count read electrons readNoise twinkling := by
  -- The light is either 0 or `bright`; the read noise is plus or minus `readNoise`.
  have total_pos : 0 < electrons ^ 2 + twinkling ^ 2 := by positivity
  set chance := twinkling ^ 2 / (electrons ^ 2 + twinkling ^ 2) with chance_def
  set bright : ℝ≥0 := Real.toNNReal ((electrons ^ 2 + twinkling ^ 2) / electrons) with bright_def
  have bright_value : (bright : ℝ) = (electrons ^ 2 + twinkling ^ 2) / electrons :=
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
      light_scatter := ?_
      photon_noise := ?_
      read_finite := read_finite
      read_mean := read_mean
      read_scatter := ?_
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
