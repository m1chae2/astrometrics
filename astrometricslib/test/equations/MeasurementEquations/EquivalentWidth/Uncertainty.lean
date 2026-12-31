import Mathlib
import MeasurementEquations.EquivalentWidth.Measurement

/-!

# Uncertainty of the measured equivalent width

## i. Overview

The equivalent width of a spectral line is the width of a completely dark band that removes as much
light as the line. Noise in the samples on the line and beside it gives the measured width an error.
This file proves how that error follows from the noise.

## ii. Key results

- `measuredWidth_hasFDerivAt` gives the first-order change of the measured width with the flux.
- `variance_weighted_noise` gives the variance of the first-order error, with the covariance
  between the line window and the continuum bands.
- `measuredWidth_small_noise` and `variance_measuredWidth_small_noise` show that these are the
  limits for small noise.

## iii. Table of contents

- A. Weights of the samples
- B. Variance of the weighted noise
- C. The limit of small noise

## iv. References

* JCGM 100:2008, Guide to the expression of uncertainty in measurement, clause 5.2, Correlated input
  quantities.
  https://www.bipm.org/documents/20126/2071204/JCGM_100_2008_E.pdf
* K. Vollmann and T. Eversberg, "Remarks on statistical errors in equivalent widths", Astronomische
  Nachrichten 327 (2006), section 2, equation (1).
  https://arxiv.org/abs/astro-ph/0606341

-/

open MeasureTheory ProbabilityTheory Matrix

namespace MeasurementEquations

variable {band window power : Type*} [Fintype band] [Fintype window] [Fintype power]
  [DecidableEq power]

variable {bandPowers : Matrix band power ℝ} {windowPowers : Matrix window power ℝ}
  {spacing windowLight : window → ℝ}

/-!

## A. Weights of the samples

The continuum bands are the samples on both sides of the line. The line window holds the samples on
the line.

-/

/-- The derivative of the measured equivalent width with respect to the flux of one sample in the
line window. `fitted` is the fitted continuum in the line window. -/
noncomputable def windowWeight (spacing fitted : window → ℝ) (i : window) : ℝ :=
  -(spacing i / fitted i)

/-- The derivative of the measured equivalent width with respect to the flux of one sample in the
continuum bands. `fitted` is the fitted continuum in the line window. -/
noncomputable def bandWeight (bandPowers : Matrix band power ℝ) (windowPowers : Matrix window power ℝ)
    (spacing windowLight fitted : window → ℝ) (j : band) : ℝ :=
  ∑ i, spacing i * windowLight i / fitted i ^ 2 *
    (windowPowers * (bandPowersᵀ * bandPowers)⁻¹ * bandPowersᵀ) i j

/-- To first order, a change of the flux changes the measured equivalent width by the weighted sum
of the changes in the line window and in the continuum bands. -/
theorem measuredWidth_hasFDerivAt (bandLight : band → ℝ)
    (fitted_nonzero : ∀ i, (windowPowers *ᵥ fitContinuum bandPowers bandLight) i ≠ 0) :
    ∃ change : ((band → ℝ) × (window → ℝ)) →L[ℝ] ℝ,
      HasFDerivAt (fun light => measuredWidth bandPowers windowPowers spacing light.1 light.2)
        change (bandLight, windowLight) ∧
      ∀ bandChange windowChange, change (bandChange, windowChange) =
        ∑ j, bandWeight bandPowers windowPowers spacing windowLight
              (windowPowers *ᵥ fitContinuum bandPowers bandLight) j * bandChange j +
        ∑ i, windowWeight spacing (windowPowers *ᵥ fitContinuum bandPowers bandLight) i *
              windowChange i := by
  simp only [measuredWidth, bandWeight, windowWeight, window_fit_eq] at fitted_nonzero ⊢
  set carry := windowPowers * (bandPowersᵀ * bandPowers)⁻¹ * bandPowersᵀ with carry_def
  set point : (band → ℝ) × (window → ℝ) := (bandLight, windowLight) with point_def
  -- The change of the fitted continuum and of the flux at line window sample `i`.
  let fittedChange : window → ((band → ℝ) × (window → ℝ)) →L[ℝ] ℝ := fun i =>
    ∑ j, carry i j • (ContinuousLinearMap.proj j).comp (ContinuousLinearMap.fst ℝ _ _)
  let lightChange : window → ((band → ℝ) × (window → ℝ)) →L[ℝ] ℝ := fun i =>
    (ContinuousLinearMap.proj i).comp (ContinuousLinearMap.snd ℝ _ _)
  have fitted_deriv : ∀ i,
      HasFDerivAt (fun light : (band → ℝ) × (window → ℝ) => (carry *ᵥ light.1) i)
        (fittedChange i) point := by
    intro i
    have linear : (fun light : (band → ℝ) × (window → ℝ) => (carry *ᵥ light.1) i) =
        fittedChange i := by
      funext light
      simp [fittedChange, mulVec, dotProduct]
    rw [linear]
    exact (fittedChange i).hasFDerivAt
  have light_deriv : ∀ i,
      HasFDerivAt (fun light : (band → ℝ) × (window → ℝ) => light.2 i) (lightChange i) point :=
    fun i => (lightChange i).hasFDerivAt
  have sample_deriv := fun i =>
    (((light_deriv i).mul
      ((hasDerivAt_inv (fitted_nonzero i)).comp_hasFDerivAt point (fitted_deriv i))).const_sub
        1).const_mul (spacing i)
  have total := HasFDerivAt.fun_sum (u := Finset.univ) fun i _ => sample_deriv i
  refine ⟨_, total, fun bandChange windowChange => ?_⟩
  simp only [fittedChange, lightChange, point_def, sum_apply, smul_apply,
    add_apply, neg_apply, ContinuousLinearMap.comp_apply,
    ContinuousLinearMap.proj_apply, ContinuousLinearMap.coe_fst', ContinuousLinearMap.coe_snd',
    smul_eq_mul, Function.comp_apply]
  simp only [Finset.sum_mul]
  rw [Finset.sum_comm, ← Finset.sum_add_distrib]
  refine Finset.sum_congr rfl fun i _ => ?_
  have split : ∑ j, spacing i * windowLight i / (carry *ᵥ bandLight) i ^ 2 * carry i j * bandChange j =
      spacing i * windowLight i / (carry *ᵥ bandLight) i ^ 2 * ∑ j, carry i j * bandChange j := by
    rw [Finset.mul_sum]
    exact Finset.sum_congr rfl fun j _ => by ring
  rw [split]
  ring

/-!

## B. Variance of the weighted noise

-/

lemma covariance_weighted_sums {Ω first second : Type*} [MeasurableSpace Ω] {P : Measure Ω}
    [IsProbabilityMeasure P] [Fintype first] [Fintype second]
    {X : first → Ω → ℝ} {Y : second → Ω → ℝ} (X_finite : ∀ i, MemLp (X i) 2 P)
    (Y_finite : ∀ k, MemLp (Y k) 2 P) (a : first → ℝ) (b : second → ℝ) :
    cov[fun ω => ∑ i, a i * X i ω, fun ω => ∑ k, b k * Y k ω; P] =
      ∑ i, ∑ k, a i * b k * cov[X i, Y k; P] := by
  rw [covariance_fun_sum_fun_sum (fun i => (X_finite i).const_mul (a i))
    (fun k => (Y_finite k).const_mul (b k))]
  simp only [covariance_const_mul_left, covariance_const_mul_right]
  exact Finset.sum_congr rfl fun i _ => Finset.sum_congr rfl fun k _ => by ring

/-- The variance of a weighted sum of the sample noise is the line window part, the continuum band
part and twice the covariance between them. -/
theorem variance_weighted_noise {Ω : Type*} [MeasurableSpace Ω] {P : Measure Ω}
    [IsProbabilityMeasure P]
    {bandNoise : band → Ω → ℝ} {windowNoise : window → Ω → ℝ}
    (band_finite : ∀ j, MemLp (bandNoise j) 2 P) (window_finite : ∀ i, MemLp (windowNoise i) 2 P)
    (bandWeights : band → ℝ) (windowWeights : window → ℝ) :
    Var[fun ω => ∑ j, bandWeights j * bandNoise j ω + ∑ i, windowWeights i * windowNoise i ω; P] =
      ∑ i, ∑ i', windowWeights i * windowWeights i' * cov[windowNoise i, windowNoise i'; P] +
      ∑ j, ∑ j', bandWeights j * bandWeights j' * cov[bandNoise j, bandNoise j'; P] +
      2 * ∑ j, ∑ i, bandWeights j * windowWeights i * cov[bandNoise j, windowNoise i; P] := by
  have band_sum : MemLp (fun ω => ∑ j, bandWeights j * bandNoise j ω) 2 P :=
    memLp_finsetSum _ fun j _ => (band_finite j).const_mul (bandWeights j)
  have window_sum : MemLp (fun ω => ∑ i, windowWeights i * windowNoise i ω) 2 P :=
    memLp_finsetSum _ fun i _ => (window_finite i).const_mul (windowWeights i)
  rw [variance_fun_add band_sum window_sum,
    ← covariance_self band_sum.aestronglyMeasurable.aemeasurable,
    ← covariance_self window_sum.aestronglyMeasurable.aemeasurable,
    covariance_weighted_sums band_finite band_finite,
    covariance_weighted_sums band_finite window_finite,
    covariance_weighted_sums window_finite window_finite]
  ring

/-!

## C. The limit of small noise

-/

open Filter Topology

/-- For vanishing noise, the change of the measured equivalent width per unit noise tends to the
weighted sum of the noise. -/
theorem measuredWidth_small_noise {Ω : Type*} (bandLight : band → ℝ)
    (fitted_nonzero : ∀ i, (windowPowers *ᵥ fitContinuum bandPowers bandLight) i ≠ 0)
    (bandNoise : band → Ω → ℝ) (windowNoise : window → Ω → ℝ) (ω : Ω) :
    let fitted := windowPowers *ᵥ fitContinuum bandPowers bandLight
    Tendsto
      (fun e : ℝ =>
        (measuredWidth bandPowers windowPowers spacing (fun j => bandLight j + e * bandNoise j ω)
            (fun i => windowLight i + e * windowNoise i ω) -
          measuredWidth bandPowers windowPowers spacing bandLight windowLight) / e)
      (𝓝[≠] 0)
      (𝓝 (∑ j, bandWeight bandPowers windowPowers spacing windowLight fitted j * bandNoise j ω +
        ∑ i, windowWeight spacing fitted i * windowNoise i ω)) := by
  intro fitted
  obtain ⟨change, derivative, change_eq⟩ := measuredWidth_hasFDerivAt (bandPowers := bandPowers)
    (windowPowers := windowPowers) (spacing := spacing) (windowLight := windowLight) bandLight
    fitted_nonzero
  have along_noise := (derivative.hasLineDerivAt
    (fun j => bandNoise j ω, fun i => windowNoise i ω)).tendsto_slope_zero
  rw [change_eq] at along_noise
  refine along_noise.congr fun e => ?_
  rw [smul_eq_mul, ← div_eq_inv_mul]
  rfl

/-- For small bounded noise, the variance of the measured equivalent width approaches the
first-order error formula, with the covariance of the line window and the continuum bands. The
noise must be bounded, because the variance of the width need not exist for Gaussian noise. -/
theorem variance_measuredWidth_small_noise {Ω : Type*} [MeasurableSpace Ω] {P : Measure Ω}
    [IsProbabilityMeasure P] (bandLight : band → ℝ)
    (fitted_nonzero : ∀ i, (windowPowers *ᵥ fitContinuum bandPowers bandLight) i ≠ 0)
    {bandNoise : band → Ω → ℝ} {windowNoise : window → Ω → ℝ} {bound : ℝ}
    (band_measurable : ∀ j, Measurable (bandNoise j))
    (window_measurable : ∀ i, Measurable (windowNoise i))
    (band_bounded : ∀ j ω, |bandNoise j ω| ≤ bound)
    (window_bounded : ∀ i ω, |windowNoise i ω| ≤ bound) :
    let fitted := windowPowers *ᵥ fitContinuum bandPowers bandLight
    let windowWeights := windowWeight spacing fitted
    let bandWeights := bandWeight bandPowers windowPowers spacing windowLight fitted
    Tendsto
      (fun e : ℝ =>
        Var[fun ω => measuredWidth bandPowers windowPowers spacing
              (fun j => bandLight j + e * bandNoise j ω)
              (fun i => windowLight i + e * windowNoise i ω); P] / e ^ 2)
      (𝓝[≠] 0)
      (𝓝 (∑ i, ∑ i', windowWeights i * windowWeights i' * cov[windowNoise i, windowNoise i'; P] +
        ∑ j, ∑ j', bandWeights j * bandWeights j' * cov[bandNoise j, bandNoise j'; P] +
        2 * ∑ j, ∑ i, bandWeights j * windowWeights i * cov[bandNoise j, windowNoise i; P])) := by
  intro fitted windowWeights bandWeights
  -- `W` as a function of the flux, the noise, the change of `W` per unit noise and its linear part.
  set W : (band → ℝ) × (window → ℝ) → ℝ :=
    fun light => measuredWidth bandPowers windowPowers spacing light.1 light.2 with W_def
  set point : (band → ℝ) × (window → ℝ) := (bandLight, windowLight) with point_def
  set noise : Ω → (band → ℝ) × (window → ℝ) :=
    fun ω => (fun j => bandNoise j ω, fun i => windowNoise i ω) with noise_def
  set slope : ℝ → Ω → ℝ := fun e ω => (W (point + e • noise ω) - W point) / e with slope_def
  set linear : Ω → ℝ := fun ω =>
    ∑ j, bandWeights j * bandNoise j ω + ∑ i, windowWeights i * windowNoise i ω with linear_def
  set carry := windowPowers * (bandPowersᵀ * bandPowers)⁻¹ * bandPowersᵀ with carry_def
  have W_eq : W = fun light => ∑ i, spacing i * (1 - light.2 i / ∑ j, carry i j * light.1 j) := by
    funext light
    simp only [W_def, measuredWidth, window_fit_eq]
    rfl
  have W_measurable : Measurable W := by
    rw [W_eq]
    fun_prop
  have W_smooth : ContDiffAt ℝ 1 W point := by
    have denominator : ∀ i, ∑ j, carry i j * point.1 j ≠ 0 := by
      intro i
      have nonzero := fitted_nonzero i
      rw [window_fit_eq] at nonzero
      exact nonzero
    rw [W_eq]
    refine ContDiffAt.sum fun i _ => contDiffAt_const.mul (contDiffAt_const.sub ?_)
    refine ContDiffAt.div ?_ ?_ (denominator i)
    · exact ((contDiff_apply ℝ (fun _ => ℝ) i).comp contDiff_snd).contDiffAt
    · exact ContDiffAt.sum fun j _ =>
        contDiffAt_const.mul ((contDiff_apply ℝ (fun _ => ℝ) j).comp contDiff_fst).contDiffAt
  -- Near the noiseless flux, `W` changes at most `steepness` times as fast as the flux.
  obtain ⟨steepness, near, near_point, lipschitz⟩ := W_smooth.exists_lipschitzOnWith
  obtain ⟨radius, radius_pos, ball_near⟩ := Metric.mem_nhds_iff.1 near_point
  set size := max bound 0 with size_def
  have size_nonneg : 0 ≤ size := le_max_right _ _
  have noise_small : ∀ ω, ‖noise ω‖ ≤ size := by
    intro ω
    refine max_le ?_ ?_
    · exact (pi_norm_le_iff_of_nonneg size_nonneg).2 fun j =>
        (band_bounded j ω).trans (le_max_left _ _)
    · exact (pi_norm_le_iff_of_nonneg size_nonneg).2 fun i =>
        (window_bounded i ω).trans (le_max_left _ _)
  have slope_bounded : ∀ᶠ e in 𝓝[≠] (0 : ℝ), ∀ ω, ‖slope e ω‖ ≤ steepness * size := by
    have small : ∀ᶠ e in 𝓝 (0 : ℝ), |e| * size < radius := by
      have limit : Tendsto (fun e : ℝ => |e| * size) (𝓝 0) (𝓝 0) := by
        simpa using (continuous_abs.tendsto (0 : ℝ)).mul_const size
      exact limit.eventually_lt_const radius_pos
    filter_upwards [nhdsWithin_le_nhds small, self_mem_nhdsWithin] with e e_small e_nonzero ω
    have moved : ‖e • noise ω‖ ≤ |e| * size := by
      rw [norm_smul, Real.norm_eq_abs]
      exact mul_le_mul_of_nonneg_left (noise_small ω) (abs_nonneg e)
    have inside : point + e • noise ω ∈ near := by
      apply ball_near
      rw [Metric.mem_ball, dist_eq_norm, add_sub_cancel_left]
      exact moved.trans_lt e_small
    have change := lipschitz.norm_sub_le inside (mem_of_mem_nhds near_point)
    rw [add_sub_cancel_left] at change
    have e_pos : 0 < |e| := abs_pos.2 e_nonzero
    rw [slope_def]
    dsimp only
    rw [norm_div, Real.norm_eq_abs e, div_le_iff₀ e_pos]
    calc ‖W (point + e • noise ω) - W point‖ ≤ steepness * ‖e • noise ω‖ := change
      _ ≤ steepness * (|e| * size) := mul_le_mul_of_nonneg_left moved steepness.coe_nonneg
      _ = steepness * size * |e| := by ring
  have noise_measurable : Measurable noise :=
    (Measurable.of_eval band_measurable).prodMk (Measurable.of_eval window_measurable)
  have slope_measurable : ∀ e, Measurable (slope e) := fun e =>
    ((W_measurable.comp ((noise_measurable.const_smul e).const_add point)).sub_const _).div_const _
  have slope_limit : ∀ ω, Tendsto (fun e => slope e ω) (𝓝[≠] 0) (𝓝 (linear ω)) := fun ω =>
    measuredWidth_small_noise bandLight fitted_nonzero bandNoise windowNoise ω
  -- The means of the slope and of its square tend to those of the linear part.
  have mean_limit : Tendsto (fun e => ∫ ω, slope e ω ∂P) (𝓝[≠] 0) (𝓝 (∫ ω, linear ω ∂P)) := by
    refine tendsto_integral_filter_of_dominated_convergence (fun _ => steepness * size)
      (Eventually.of_forall fun e => (slope_measurable e).aestronglyMeasurable) ?_
      (integrable_const _) (ae_of_all _ slope_limit)
    filter_upwards [slope_bounded] with e bounded
    exact ae_of_all _ bounded
  have square_limit :
      Tendsto (fun e => ∫ ω, slope e ω ^ 2 ∂P) (𝓝[≠] 0) (𝓝 (∫ ω, linear ω ^ 2 ∂P)) := by
    refine tendsto_integral_filter_of_dominated_convergence (fun _ => (steepness * size) ^ 2)
      (Eventually.of_forall fun e => ((slope_measurable e).pow_const 2).aestronglyMeasurable) ?_
      (integrable_const _) (ae_of_all _ fun ω => (slope_limit ω).pow 2)
    filter_upwards [slope_bounded] with e bounded
    refine ae_of_all _ fun ω => ?_
    rw [norm_pow]
    exact pow_le_pow_left₀ (norm_nonneg _) (bounded ω) 2
  have band_finite : ∀ j, MemLp (bandNoise j) 2 P := fun j =>
    MemLp.of_bound (band_measurable j).aestronglyMeasurable bound (ae_of_all _ (band_bounded j))
  have window_finite : ∀ i, MemLp (windowNoise i) 2 P := fun i =>
    MemLp.of_bound (window_measurable i).aestronglyMeasurable bound
      (ae_of_all _ (window_bounded i))
  have linear_finite : MemLp linear 2 P :=
    (memLp_finsetSum _ fun j _ => (band_finite j).const_mul (bandWeights j)).add
      (memLp_finsetSum _ fun i _ => (window_finite i).const_mul (windowWeights i))
  have variance_limit : Tendsto (fun e => Var[slope e; P]) (𝓝[≠] 0) (𝓝 Var[linear; P]) := by
    rw [variance_eq_sub linear_finite]
    refine (square_limit.sub (mean_limit.pow 2)).congr' ?_
    filter_upwards [slope_bounded] with e bounded
    rw [variance_eq_sub (MemLp.of_bound (slope_measurable e).aestronglyMeasurable _
      (ae_of_all _ bounded))]
    rfl
  rw [linear_def, variance_weighted_noise band_finite window_finite] at variance_limit
  refine variance_limit.congr fun e => ?_
  -- The variance of the slope is the variance of `W` divided by `e ^ 2`.
  have scaled : slope e = fun ω => e⁻¹ * (W (point + e • noise ω) - W point) := by
    funext ω
    rw [slope_def]
    exact div_eq_inv_mul _ _
  have moved_measurable : AEStronglyMeasurable (fun ω => W (point + e • noise ω)) P :=
    (W_measurable.comp ((noise_measurable.const_smul e).const_add point)).aestronglyMeasurable
  rw [scaled, variance_const_mul, variance_sub_const moved_measurable, inv_pow, ← div_eq_inv_mul]
  rfl

end MeasurementEquations
