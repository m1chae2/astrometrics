import Mathlib
import MeasurementEquations.EquivalentWidth
import MeasurementEquations.Calculate

/-!
# The computable formulas are the frozen ones

Over the real numbers, each formula of `Calculate.lean` equals its frozen definition in
`EquivalentWidth.lean`, for the quadratic the pipeline fits. The samples are numbered `0, 1, ...`.
Nothing here covers the rounding of `Float`.
-/

open MeasureTheory ProbabilityTheory Matrix

namespace MeasurementEquations

open Calculate

variable {nb nw : ℕ} (band : Fin nb → Sample ℝ) (window : Fin nw → Sample ℝ)

/-- The powers 1, x and x squared of every sample, one row per sample. -/
def quadratic {n : ℕ} (samples : Fin n → Sample ℝ) : Matrix (Fin n) (Fin 3) ℝ :=
  Matrix.of fun i k => (samples i).offset ^ (k : ℕ)

/-- Three numbers as a column of the matrix world. -/
def asColumn (t : Three ℝ) : Fin 3 → ℝ := ![t.one, t.linear, t.square]

/-- A row of the powers matrix is the three terms of a quadratic. -/
lemma quadratic_row {n : ℕ} (samples : Fin n → Sample ℝ) (i : Fin n) :
    (quadratic samples i) = asColumn (powers (samples i).offset) := by
  funext k
  fin_cases k <;> simp [quadratic, asColumn, powers, pow_two]

/-- Adding up a list made from numbered things is the sum over the numbers. -/
lemma total_map_ofFn {β : Type*} {n : ℕ} (items : Fin n → β) (value : β → ℝ) :
    total ((List.ofFn items).map value) = ∑ i, value (items i) := by
  have total_eq : ∀ values : List ℝ, total values = values.sum := fun values => rfl
  rw [total_eq, List.map_ofFn, List.sum_ofFn]
  rfl

/-- The six sums of `normalMatrix` are the matrix of the normal equations. -/
lemma normal_eq :
    (quadratic band)ᵀ * quadratic band =
      !![(normalMatrix (List.ofFn band)).a, (normalMatrix (List.ofFn band)).b,
          (normalMatrix (List.ofFn band)).c;
        (normalMatrix (List.ofFn band)).b, (normalMatrix (List.ofFn band)).d,
          (normalMatrix (List.ofFn band)).e;
        (normalMatrix (List.ofFn band)).c, (normalMatrix (List.ofFn band)).e,
          (normalMatrix (List.ofFn band)).f] := by
  simp only [normalMatrix, total_map_ofFn]
  ext k l
  rw [Matrix.mul_apply]
  fin_cases k <;> fin_cases l <;> simp [quadratic, powers] <;>
    exact Finset.sum_congr rfl fun j _ => by ring

/-- The cofactor solution does solve the normal equations, if the matrix can be inverted. -/
lemma normal_mul_solve (enough_samples : IsUnit ((quadratic band)ᵀ * quadratic band))
    (right : Three ℝ) :
    ((quadratic band)ᵀ * quadratic band) *ᵥ asColumn (solve (normalMatrix (List.ofFn band)) right) =
      asColumn right := by
  have nonzero := ((isUnit_iff_isUnit_det _).1 enough_samples).ne_zero
  rw [normal_eq] at nonzero ⊢
  generalize normalMatrix (List.ofFn band) = m at nonzero ⊢
  have determinant_nonzero : m.a * (m.d * m.f - m.e * m.e) + m.b * (m.c * m.e - m.b * m.f) +
      m.c * (m.b * m.e - m.c * m.d) ≠ 0 := by
    intro zero
    apply nonzero
    rw [← zero, det_fin_three]
    simp
    ring
  funext k
  fin_cases k <;>
    simp [mulVec, dotProduct, Fin.sum_univ_three, asColumn, solve] <;>
    rw [← mul_div_assoc, ← mul_div_assoc, ← mul_div_assoc, ← add_div, ← add_div,
      div_eq_iff determinant_nonzero] <;>
    ring

/-- The cofactor solution is the inverse matrix applied to the right side. -/
lemma inverse_mulVec (enough_samples : IsUnit ((quadratic band)ᵀ * quadratic band))
    (right : Three ℝ) :
    ((quadratic band)ᵀ * quadratic band)⁻¹ *ᵥ asColumn right =
      asColumn (solve (normalMatrix (List.ofFn band)) right) := by
  conv_lhs => rw [← normal_mul_solve band enough_samples right]
  rw [mulVec_mulVec, nonsing_inv_mul _ ((isUnit_iff_isUnit_det _).1 enough_samples), one_mulVec]

/-- The computed fit is the least-squares fit of `EquivalentWidth.lean`. -/
theorem fit_eq (enough_samples : IsUnit ((quadratic band)ᵀ * quadratic band)) :
    fitContinuum (quadratic band) (fun j => (band j).light) = asColumn (fit (List.ofFn band)) := by
  have right_side : (quadratic band)ᵀ *ᵥ (fun j => (band j).light) =
      asColumn ⟨total ((List.ofFn band).map fun s => (powers s.offset).one * s.light),
        total ((List.ofFn band).map fun s => (powers s.offset).linear * s.light),
        total ((List.ofFn band).map fun s => (powers s.offset).square * s.light)⟩ := by
    simp only [total_map_ofFn]
    funext k
    fin_cases k <;> simp [mulVec, dotProduct, asColumn, powers, quadratic, pow_two]
  rw [fitContinuum, right_side, inverse_mulVec band enough_samples]
  rfl

/-- The computed continuum at a window sample is the fitted continuum carried there. -/
theorem fitted_eq (enough_samples : IsUnit ((quadratic band)ᵀ * quadratic band)) (i : Fin nw) :
    (quadratic window *ᵥ fitContinuum (quadratic band) (fun j => (band j).light)) i =
      fitted (List.ofFn band) (window i) := by
  rw [fit_eq band enough_samples]
  change quadratic window i ⬝ᵥ asColumn (fit (List.ofFn band)) = _
  rw [quadratic_row]
  simp [dotProduct, Fin.sum_univ_three, asColumn, fitted, dot]

/-- **The computed width is `measuredWidth`.** -/
theorem width_eq (enough_samples : IsUnit ((quadratic band)ᵀ * quadratic band)) :
    Calculate.width (List.ofFn band) (List.ofFn window) =
      measuredWidth (quadratic band) (quadratic window) (fun i => (window i).spacing)
        (fun j => (band j).light) (fun i => (window i).light) := by
  rw [Calculate.width, total_map_ofFn, measuredWidth]
  exact Finset.sum_congr rfl fun i _ => by rw [fitted_eq band window enough_samples]

/-- **The computed window weight is `windowWeight`.** -/
theorem windowWeight_eq (enough_samples : IsUnit ((quadratic band)ᵀ * quadratic band))
    (i : Fin nw) :
    Calculate.windowWeight (List.ofFn band) (window i) =
      MeasurementEquations.windowWeight (fun i => (window i).spacing)
        (quadratic window *ᵥ fitContinuum (quadratic band) (fun j => (band j).light)) i := by
  rw [Calculate.windowWeight, MeasurementEquations.windowWeight, fitted_eq band window enough_samples,
    zero_sub]

/-- **The computed band weight is `bandWeight`.** -/
theorem bandWeight_eq (enough_samples : IsUnit ((quadratic band)ᵀ * quadratic band))
    (j : Fin nb) :
    Calculate.bandWeight (List.ofFn band) (List.ofFn window) (band j) =
      MeasurementEquations.bandWeight (quadratic band) (quadratic window) (fun i => (window i).spacing)
        (fun i => (window i).light)
        (quadratic window *ᵥ fitContinuum (quadratic band) (fun j => (band j).light)) j := by
  rw [Calculate.bandWeight, total_map_ofFn, MeasurementEquations.bandWeight]
  refine Finset.sum_congr rfl fun i _ => ?_
  have carried : (quadratic window * ((quadratic band)ᵀ * quadratic band)⁻¹ * (quadratic band)ᵀ) i j
      = dot (powers (window i).offset)
          (solve (normalMatrix (List.ofFn band)) (powers (band j).offset)) := by
    have column : (((quadratic band)ᵀ * quadratic band)⁻¹ * (quadratic band)ᵀ).col j =
        asColumn (solve (normalMatrix (List.ofFn band)) (powers (band j).offset)) := by
      rw [← inverse_mulVec band enough_samples, ← quadratic_row]
      rfl
    rw [Matrix.mul_assoc, mul_apply']
    change quadratic window i ⬝ᵥ
      (((quadratic band)ᵀ * quadratic band)⁻¹ * (quadratic band)ᵀ).col j = _
    rw [column, quadratic_row]
    simp [dotProduct, Fin.sum_univ_three, asColumn, dot]
  rw [fitted_eq band window enough_samples, carried, pow_two]

/-- **The window part is the first term of Statement 8**, when `covariance` gives the covariances. -/
theorem windowPart_eq (enough_samples : IsUnit ((quadratic band)ᵀ * quadratic band))
    (covariance : Sample ℝ → Sample ℝ → ℝ) :
    let fitted := quadratic window *ᵥ fitContinuum (quadratic band) (fun j => (band j).light)
    let weights := MeasurementEquations.windowWeight (fun i => (window i).spacing) fitted
    Calculate.windowPart (List.ofFn band) (List.ofFn window) covariance =
      ∑ i, ∑ i', weights i * weights i' * covariance (window i) (window i') := by
  intro fitted weights
  simp only [Calculate.windowPart, pairSum, total_map_ofFn,
    windowWeight_eq band window enough_samples, weights, fitted]

/-- **The band part is the second term of Statement 8.** -/
theorem bandPart_eq (enough_samples : IsUnit ((quadratic band)ᵀ * quadratic band))
    (covariance : Sample ℝ → Sample ℝ → ℝ) :
    let fitted := quadratic window *ᵥ fitContinuum (quadratic band) (fun j => (band j).light)
    let weights := MeasurementEquations.bandWeight (quadratic band) (quadratic window)
      (fun i => (window i).spacing) (fun i => (window i).light) fitted
    Calculate.bandPart (List.ofFn band) (List.ofFn window) covariance =
      ∑ j, ∑ j', weights j * weights j' * covariance (band j) (band j') := by
  intro fitted weights
  simp only [Calculate.bandPart, pairSum, total_map_ofFn,
    bandWeight_eq band window enough_samples, weights, fitted]

/-- **The cross part is the third term of Statement 8.** -/
theorem crossPart_eq (enough_samples : IsUnit ((quadratic band)ᵀ * quadratic band))
    (covariance : Sample ℝ → Sample ℝ → ℝ) :
    let fitted := quadratic window *ᵥ fitContinuum (quadratic band) (fun j => (band j).light)
    let windowWeights := MeasurementEquations.windowWeight (fun i => (window i).spacing) fitted
    let bandWeights := MeasurementEquations.bandWeight (quadratic band) (quadratic window)
      (fun i => (window i).spacing) (fun i => (window i).light) fitted
    Calculate.crossPart (List.ofFn band) (List.ofFn window) covariance =
      2 * ∑ j, ∑ i, bandWeights j * windowWeights i * covariance (band j) (window i) := by
  intro fitted windowWeights bandWeights
  simp only [Calculate.crossPart, pairSum, total_map_ofFn,
    windowWeight_eq band window enough_samples, bandWeight_eq band window enough_samples,
    windowWeights, bandWeights, fitted, one_add_one_eq_two]

/-- **Computing once per line changes nothing.** `lineResult` gives exactly the width and the three
parts above, for any kind of number, so for `Float` too. -/
theorem lineResult_eq {α : Type*} [Add α] [Sub α] [Mul α] [Div α] [OfNat α 0] [OfNat α 1]
    (band window : List (Sample α)) (covariance : Sample α → Sample α → α) :
    lineResult band window covariance =
      { width := Calculate.width band window
        window := Calculate.windowPart band window covariance
        band := Calculate.bandPart band window covariance
        cross := Calculate.crossPart band window covariance } := by
  simp only [lineResult, lineResultFrom, Calculate.width, Calculate.windowPart, Calculate.bandPart,
    Calculate.crossPart, pairSum, pairSumOf, Calculate.windowWeight, Calculate.bandWeight,
    Calculate.fitted, List.map_map, Function.comp_def]

/-- **The three computed parts add up to the variance of Statement 8**, for noise whose covariances
are the ones given to the computation. -/
theorem variance_eq (enough_samples : IsUnit ((quadratic band)ᵀ * quadratic band))
    {Ω : Type*} [MeasurableSpace Ω] {P : Measure Ω} [IsProbabilityMeasure P]
    {bandNoise : Fin nb → Ω → ℝ} {windowNoise : Fin nw → Ω → ℝ}
    (band_finite : ∀ j, MemLp (bandNoise j) 2 P) (window_finite : ∀ i, MemLp (windowNoise i) 2 P)
    (covariance : Sample ℝ → Sample ℝ → ℝ)
    (band_shared : ∀ j j', cov[bandNoise j, bandNoise j'; P] = covariance (band j) (band j'))
    (window_shared : ∀ i i',
      cov[windowNoise i, windowNoise i'; P] = covariance (window i) (window i'))
    (both_shared : ∀ j i, cov[bandNoise j, windowNoise i; P] = covariance (band j) (window i)) :
    let fitted := quadratic window *ᵥ fitContinuum (quadratic band) (fun j => (band j).light)
    let windowWeights := MeasurementEquations.windowWeight (fun i => (window i).spacing) fitted
    let bandWeights := MeasurementEquations.bandWeight (quadratic band) (quadratic window)
      (fun i => (window i).spacing) (fun i => (window i).light) fitted
    Var[fun ω => ∑ j, bandWeights j * bandNoise j ω + ∑ i, windowWeights i * windowNoise i ω; P] =
      Calculate.windowPart (List.ofFn band) (List.ofFn window) covariance +
      Calculate.bandPart (List.ofFn band) (List.ofFn window) covariance +
      Calculate.crossPart (List.ofFn band) (List.ofFn window) covariance := by
  intro fitted windowWeights bandWeights
  rw [variance_width band_finite window_finite, windowPart_eq band window enough_samples,
    bandPart_eq band window enough_samples, crossPart_eq band window enough_samples]
  simp only [band_shared, window_shared, both_shared, windowWeights, bandWeights, fitted]

/-- **The computed blur is `blur`**, for a blur made of flat steps and a spectrum that is flat over
each step it is read at. `start` is where the first step begins. -/
theorem blurSteps_eq {n : ℕ} (step start wavelength : ℝ) (step_pos : 0 < step)
    (weights samples : Fin n → ℝ) (spectrum : ℝ → ℝ)
    (flat : ∀ m : Fin n, ∀ shift ∈ Set.Ico (start + m * step) (start + (m + 1) * step),
      spectrum (wavelength - shift) = samples m) :
    blur (fun shift => ∑ m : Fin n,
        (Set.Ico (start + m * step) (start + (m + 1) * step)).indicator (fun _ => weights m) shift)
      spectrum wavelength =
    blurSteps step (List.ofFn weights) (List.ofFn samples) := by
  have zipped : List.zipWith (fun weight sample => step * (weight * sample)) (List.ofFn weights)
      (List.ofFn samples) = List.ofFn fun m => step * (weights m * samples m) := by
    apply List.ext_getElem <;> simp
  have computed : blurSteps step (List.ofFn weights) (List.ofFn samples) =
      ∑ m, step * (weights m * samples m) := by
    rw [blurSteps, zipped]
    simpa using total_map_ofFn (fun m => step * (weights m * samples m)) id
  have on_steps : (fun shift => (∑ m : Fin n,
        (Set.Ico (start + m * step) (start + (m + 1) * step)).indicator (fun _ => weights m) shift) *
        spectrum (wavelength - shift)) =
      fun shift => ∑ m : Fin n, (Set.Ico (start + m * step) (start + (m + 1) * step)).indicator
        (fun _ => weights m * samples m) shift := by
    funext shift
    rw [Finset.sum_mul]
    refine Finset.sum_congr rfl fun m _ => ?_
    by_cases inside : shift ∈ Set.Ico (start + m * step) (start + (m + 1) * step)
    · rw [Set.indicator_of_mem inside, Set.indicator_of_mem inside, flat m shift inside]
    · rw [Set.indicator_of_notMem inside, Set.indicator_of_notMem inside, zero_mul]
  rw [computed, blur, on_steps, integral_finsetSum]
  · refine Finset.sum_congr rfl fun m _ => ?_
    have length : start + (m + 1) * step - (start + m * step) = step := by ring
    rw [integral_indicator_const _ measurableSet_Ico, Real.volume_real_Ico, length,
      max_eq_left step_pos.le, smul_eq_mul]
  · intro m _
    exact (integrable_indicator_iff measurableSet_Ico).2
      (integrableOn_const measure_Ico_lt_top.ne)

end MeasurementEquations
