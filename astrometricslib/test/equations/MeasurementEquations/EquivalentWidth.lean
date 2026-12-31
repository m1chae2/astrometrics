import Mathlib

/-!
# The equivalent width W of a spectral line

W is the width of a fully dark strip that removes as much light as the line
does. This file says when the measured W is the true one, by how much it is
wrong otherwise, and how large its error is.
-/

open MeasureTheory ProbabilityTheory Matrix

namespace MeasurementEquations

/-! ## The definition, and the camera's blur -/

/-- W: the missing part of the light, added up over all wavelengths.
`continuum` is the light the star would show without the line. -/
noncomputable def equivalentWidth (spectrum continuum : ℝ → ℝ) : ℝ :=
  ∫ wavelength, (1 - spectrum wavelength / continuum wavelength)

/-- The spectrum after the camera has blurred it. -/
noncomputable def blur (kernel spectrum : ℝ → ℝ) (wavelength : ℝ) : ℝ :=
  ∫ shift, kernel shift * spectrum (wavelength - shift)

/-- **Statement 4.** A blur that loses no light does not change W, where the continuum is flat. -/
theorem equivalentWidth_blur {kernel spectrum : ℝ → ℝ} {level : ℝ} (hlevel : level ≠ 0)
    (kernel_integrable : Integrable kernel) (no_light_lost : ∫ shift, kernel shift = 1)
    (line_integrable : Integrable fun wavelength => level - spectrum wavelength) :
    equivalentWidth (blur kernel spectrum) (fun _ => level) =
      equivalentWidth spectrum (fun _ => level) := by
  set dip := fun wavelength => level - spectrum wavelength with dip_def
  -- The blur of the dip exists at almost every wavelength, which is all the integral needs.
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

/-! ## The measurement on samples, as the pipeline does it

`band` numbers the samples beside the line and `window` those on it. The powers
of the wavelength of each sample stand in `bandPowers` and `windowPowers`
(three columns for the pipeline's quadratic). -/

variable {band window power : Type*} [Fintype band] [Fintype window] [Fintype power]
  [DecidableEq power]

/-- The least-squares fit of a polynomial to the samples beside the line. -/
noncomputable def fitContinuum (bandPowers : Matrix band power ℝ) (bandLight : band → ℝ) : power → ℝ :=
  (bandPowersᵀ * bandPowers)⁻¹ *ᵥ (bandPowersᵀ *ᵥ bandLight)

/-- The measured W: the fitted continuum is carried across the line, and the
missing part of the light is added up over the window. -/
noncomputable def measuredWidth (bandPowers : Matrix band power ℝ) (windowPowers : Matrix window power ℝ)
    (spacing : window → ℝ) (bandLight : band → ℝ) (windowLight : window → ℝ) : ℝ :=
  ∑ i, spacing i * (1 - windowLight i / (windowPowers *ᵥ fitContinuum bandPowers bandLight) i)

/-- W with the true continuum, on the same samples. -/
noncomputable def sampledWidth (spacing windowLight trueContinuum : window → ℝ) : ℝ :=
  ∑ i, spacing i * (1 - windowLight i / trueContinuum i)

variable {bandPowers : Matrix band power ℝ} {windowPowers : Matrix window power ℝ}
  {spacing windowLight : window → ℝ} {continuum : power → ℝ}

/-- The fit of a sum is the sum of the fits. -/
lemma fitContinuum_add (first second : band → ℝ) :
    fitContinuum bandPowers (first + second) =
      fitContinuum bandPowers first + fitContinuum bandPowers second := by
  simp only [fitContinuum, mulVec_add]

/-- Light that is exactly a polynomial is fitted by that polynomial. -/
lemma fitContinuum_exact (enough_samples : IsUnit (bandPowersᵀ * bandPowers)) :
    fitContinuum bandPowers (bandPowers *ᵥ continuum) = continuum := by
  rw [fitContinuum, mulVec_mulVec continuum bandPowersᵀ, mulVec_mulVec,
    nonsing_inv_mul _ ((isUnit_iff_isUnit_det _).1 enough_samples), one_mulVec]

omit [Fintype window] in
/-- The continuum carried into the window is one matrix times the light beside the line. -/
lemma window_fit_eq (bandLight : band → ℝ) :
    windowPowers *ᵥ fitContinuum bandPowers bandLight =
      (windowPowers * (bandPowersᵀ * bandPowers)⁻¹ * bandPowersᵀ) *ᵥ bandLight := by
  simp only [fitContinuum, mulVec_mulVec, Matrix.mul_assoc]

/-- **Statement 5.** Without noise, and with nothing but the continuum in the bands, the measured W
is the true one. -/
theorem measuredWidth_eq (enough_samples : IsUnit (bandPowersᵀ * bandPowers)) :
    measuredWidth bandPowers windowPowers spacing (bandPowers *ᵥ continuum) windowLight =
      sampledWidth spacing windowLight (windowPowers *ᵥ continuum) := by
  rw [measuredWidth, sampledWidth, fitContinuum_exact enough_samples]

/-- **Statement 6.** If the bands also contain something else (`other`, such as the oxygen of the air),
W is wrong by exactly this amount. -/
theorem measuredWidth_error (enough_samples : IsUnit (bandPowersᵀ * bandPowers)) (other : band → ℝ)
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

/-! ## The error bar -/

/-- How much W changes when one sample in the window changes. -/
noncomputable def windowWeight (spacing fitted : window → ℝ) (i : window) : ℝ :=
  -(spacing i / fitted i)

/-- How much W changes when one sample beside the line changes. -/
noncomputable def bandWeight (bandPowers : Matrix band power ℝ) (windowPowers : Matrix window power ℝ)
    (spacing windowLight fitted : window → ℝ) (j : band) : ℝ :=
  ∑ i, spacing i * windowLight i / fitted i ^ 2 *
    (windowPowers * (bandPowersᵀ * bandPowers)⁻¹ * bandPowersᵀ) i j

/-- **Statement 7.** For small changes of the light, W changes by exactly these weights. -/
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
  -- The change of the fitted continuum at window sample `i`, and of the light at that sample.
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

/-- The covariance of two weighted sums is the weighted double sum of the covariances. -/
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

/-- **Statement 8.** The scatter squared of W has three parts: the noise in the window, the noise
beside the line, and twice what the two share. -/
theorem variance_width {Ω : Type*} [MeasurableSpace Ω] {P : Measure Ω} [IsProbabilityMeasure P]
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

/-! ## The link between the weights and the scatter -/

open Filter Topology

/-- **Statement 9.** Add noise of size `e` to every sample. For every outcome of the noise, the
change of W per unit of `e` tends, as `e` goes to zero, to the weighted sum that Statement 8 is
about, with the weights of Statement 7. -/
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

/-- **Statement 10.** Add noise of size `e` to every sample. The scatter squared of the measured W,
divided by `e ^ 2`, tends to the three parts of Statement 8, with the weights of Statement 7, as `e`
goes to zero. The noise has to be bounded (no sample moves by more than `bound` times `e`): W
divides by the fitted continuum, so with unbounded noise such as a Gaussian the average of W need
not exist. -/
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
  -- W as a function of all the light, the noise, and the change of W per unit of noise.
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
  -- Near the noiseless light, W changes at most `steepness` times as fast as the light.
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
  -- The averages of the slope and of its square tend to those of the weighted sum.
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
  rw [linear_def, variance_width band_finite window_finite] at variance_limit
  refine variance_limit.congr fun e => ?_
  -- The scatter of the slope is the scatter of W divided by `e ^ 2`.
  have scaled : slope e = fun ω => e⁻¹ * (W (point + e • noise ω) - W point) := by
    funext ω
    rw [slope_def]
    exact div_eq_inv_mul _ _
  have moved_measurable : AEStronglyMeasurable (fun ω => W (point + e • noise ω)) P :=
    (W_measurable.comp ((noise_measurable.const_smul e).const_add point)).aestronglyMeasurable
  rw [scaled, variance_const_mul, variance_sub_const moved_measurable, inv_pow, ← div_eq_inv_mul]
  rfl

end MeasurementEquations
