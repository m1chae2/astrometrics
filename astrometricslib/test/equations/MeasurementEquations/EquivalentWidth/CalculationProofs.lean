import Mathlib
import MeasurementEquations.EquivalentWidth.Basic
import MeasurementEquations.EquivalentWidth.Measurement
import MeasurementEquations.EquivalentWidth.Uncertainty
import MeasurementEquations.EquivalentWidth.Calculation

/-!

# Correctness of the equivalent width calculation

## i. Overview

The equivalent width of a spectral line is the width of a completely dark band that removes as much
light as the line. This file proves that the calculation of the width and its error matches their
definitions, apart from rounding.

## ii. Key results

- `width_eq`, `windowWeight_eq` and `bandWeight_eq` show that the calculated width and weights equal
  the defined ones.
- `variance_eq` shows that the calculated parts add up to the variance of the error.
- `lineResult_eq` shows that one continuum fit per line gives the same results.
- `blurSteps_eq` shows that the calculated broadening equals the broadening integral.

## iii. Table of contents

- A. Samples as matrices
- B. Continuum fit
- C. Width and weights
- D. Parts of the variance
- E. One fit per line
- F. Total variance
- G. Instrumental broadening

## iv. References

None.

-/

open MeasureTheory ProbabilityTheory Matrix

namespace MeasurementEquations

open Calculation

variable {nb nw : ℕ} (band : Fin nb → Sample ℝ) (window : Fin nw → Sample ℝ)

/-!

## A. Samples as matrices

The continuum bands are the samples on both sides of the line. The line window holds the samples on
the line.

-/

/-- The matrix with a row 1, `x`, `x ^ 2` for the wavelength offset `x` of each sample. -/
def designMatrix {n : ℕ} (samples : Fin n → Sample ℝ) : Matrix (Fin n) (Fin 3) ℝ :=
  Matrix.of fun i k => (samples i).offset ^ (k : ℕ)

/-- The three numbers of a quadratic as a vector. -/
def asColumn (t : QuadraticTerms ℝ) : Fin 3 → ℝ := ![t.one, t.linear, t.square]

lemma designMatrix_row {n : ℕ} (samples : Fin n → Sample ℝ) (i : Fin n) :
    (designMatrix samples i) = asColumn (powers (samples i).offset) := by
  funext k
  fin_cases k <;> simp [designMatrix, asColumn, powers, pow_two]

lemma sum_map_ofFn {β : Type*} {n : ℕ} (items : Fin n → β) (value : β → ℝ) :
    ((List.ofFn items).map value).sum = ∑ i, value (items i) := by
  rw [List.map_ofFn, List.sum_ofFn]
  rfl

/-!

## B. Continuum fit

-/

lemma normal_eq :
    (designMatrix band)ᵀ * designMatrix band =
      !![(normalMatrix (List.ofFn band)).a, (normalMatrix (List.ofFn band)).b,
          (normalMatrix (List.ofFn band)).c;
        (normalMatrix (List.ofFn band)).b, (normalMatrix (List.ofFn band)).d,
          (normalMatrix (List.ofFn band)).e;
        (normalMatrix (List.ofFn band)).c, (normalMatrix (List.ofFn band)).e,
          (normalMatrix (List.ofFn band)).f] := by
  simp only [normalMatrix, sum_map_ofFn]
  ext k l
  rw [Matrix.mul_apply]
  fin_cases k <;> fin_cases l <;> simp [designMatrix, powers] <;>
    exact Finset.sum_congr rfl fun j _ => by ring

lemma normal_mul_solve (enough_samples : IsUnit ((designMatrix band)ᵀ * designMatrix band))
    (right : QuadraticTerms ℝ) :
    ((designMatrix band)ᵀ * designMatrix band) *ᵥ
        asColumn (solve (normalMatrix (List.ofFn band)) right) =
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

lemma inverse_mulVec (enough_samples : IsUnit ((designMatrix band)ᵀ * designMatrix band))
    (right : QuadraticTerms ℝ) :
    ((designMatrix band)ᵀ * designMatrix band)⁻¹ *ᵥ asColumn right =
      asColumn (solve (normalMatrix (List.ofFn band)) right) := by
  conv_lhs => rw [← normal_mul_solve band enough_samples right]
  rw [mulVec_mulVec, nonsing_inv_mul _ ((isUnit_iff_isUnit_det _).1 enough_samples), one_mulVec]

/-- The calculated continuum fit is the least-squares fit of the continuum. -/
theorem fit_eq (enough_samples : IsUnit ((designMatrix band)ᵀ * designMatrix band)) :
    fitContinuum (designMatrix band) (fun j => (band j).light) =
      asColumn (fit (List.ofFn band)) := by
  have right_side : (designMatrix band)ᵀ *ᵥ (fun j => (band j).light) =
      asColumn ⟨List.sum ((List.ofFn band).map fun s => (powers s.offset).one * s.light),
        List.sum ((List.ofFn band).map fun s => (powers s.offset).linear * s.light),
        List.sum ((List.ofFn band).map fun s => (powers s.offset).square * s.light)⟩ := by
    simp only [sum_map_ofFn]
    funext k
    fin_cases k <;> simp [mulVec, dotProduct, asColumn, powers, designMatrix, pow_two]
  rw [fitContinuum, right_side, inverse_mulVec band enough_samples]
  rfl

/-- The calculated continuum at a sample in the line window is the fitted continuum there. -/
theorem fitted_eq (enough_samples : IsUnit ((designMatrix band)ᵀ * designMatrix band))
    (i : Fin nw) :
    (designMatrix window *ᵥ fitContinuum (designMatrix band) (fun j => (band j).light)) i =
      fitted (List.ofFn band) (window i) := by
  rw [fit_eq band enough_samples]
  change designMatrix window i ⬝ᵥ asColumn (fit (List.ofFn band)) = _
  rw [designMatrix_row]
  simp [dotProduct, Fin.sum_univ_three, asColumn, fitted, dot]

/-!

## C. Width and weights

-/

/-- The calculated equivalent width is the measured equivalent width. -/
theorem width_eq (enough_samples : IsUnit ((designMatrix band)ᵀ * designMatrix band)) :
    Calculation.width (List.ofFn band) (List.ofFn window) =
      measuredWidth (designMatrix band) (designMatrix window) (fun i => (window i).spacing)
        (fun j => (band j).light) (fun i => (window i).light) := by
  rw [Calculation.width, sum_map_ofFn, measuredWidth]
  exact Finset.sum_congr rfl fun i _ => by rw [fitted_eq band window enough_samples]

/-- The calculated weight of a sample in the line window equals the defined weight. -/
theorem windowWeight_eq (enough_samples : IsUnit ((designMatrix band)ᵀ * designMatrix band))
    (i : Fin nw) :
    Calculation.windowWeight (List.ofFn band) (window i) =
      MeasurementEquations.windowWeight (fun i => (window i).spacing)
        (designMatrix window *ᵥ fitContinuum (designMatrix band) (fun j => (band j).light)) i := by
  rw [Calculation.windowWeight, MeasurementEquations.windowWeight, fitted_eq band window enough_samples,
    zero_sub]

/-- The calculated weight of a sample in the continuum bands equals the defined weight. -/
theorem bandWeight_eq (enough_samples : IsUnit ((designMatrix band)ᵀ * designMatrix band))
    (j : Fin nb) :
    Calculation.bandWeight (List.ofFn band) (List.ofFn window) (band j) =
      MeasurementEquations.bandWeight (designMatrix band) (designMatrix window) (fun i => (window i).spacing)
        (fun i => (window i).light)
        (designMatrix window *ᵥ fitContinuum (designMatrix band) (fun j => (band j).light)) j := by
  rw [Calculation.bandWeight, sum_map_ofFn, MeasurementEquations.bandWeight]
  refine Finset.sum_congr rfl fun i _ => ?_
  have carried :
      (designMatrix window * ((designMatrix band)ᵀ * designMatrix band)⁻¹ *
        (designMatrix band)ᵀ) i j
      = dot (powers (window i).offset)
          (solve (normalMatrix (List.ofFn band)) (powers (band j).offset)) := by
    have column : (((designMatrix band)ᵀ * designMatrix band)⁻¹ * (designMatrix band)ᵀ).col j =
        asColumn (solve (normalMatrix (List.ofFn band)) (powers (band j).offset)) := by
      rw [← inverse_mulVec band enough_samples, ← designMatrix_row]
      rfl
    rw [Matrix.mul_assoc, mul_apply']
    change designMatrix window i ⬝ᵥ
      (((designMatrix band)ᵀ * designMatrix band)⁻¹ * (designMatrix band)ᵀ).col j = _
    rw [column, designMatrix_row]
    simp [dotProduct, Fin.sum_univ_three, asColumn, dot]
  rw [fitted_eq band window enough_samples, carried, pow_two]

/-!

## D. Parts of the variance

-/

/-- The calculated line window part of the variance is the weighted sum of the covariances in the
line window. -/
theorem windowPart_eq (enough_samples : IsUnit ((designMatrix band)ᵀ * designMatrix band))
    (covariance : Sample ℝ → Sample ℝ → ℝ) :
    let fitted := designMatrix window *ᵥ fitContinuum (designMatrix band) (fun j => (band j).light)
    let weights := MeasurementEquations.windowWeight (fun i => (window i).spacing) fitted
    Calculation.windowPart (List.ofFn band) (List.ofFn window) covariance =
      ∑ i, ∑ i', weights i * weights i' * covariance (window i) (window i') := by
  intro fitted weights
  simp only [Calculation.windowPart, pairSum, sum_map_ofFn,
    windowWeight_eq band window enough_samples, weights, fitted]

/-- The calculated continuum band part of the variance is the weighted sum of the covariances in the
continuum bands. -/
theorem bandPart_eq (enough_samples : IsUnit ((designMatrix band)ᵀ * designMatrix band))
    (covariance : Sample ℝ → Sample ℝ → ℝ) :
    let fitted := designMatrix window *ᵥ fitContinuum (designMatrix band) (fun j => (band j).light)
    let weights := MeasurementEquations.bandWeight (designMatrix band) (designMatrix window)
      (fun i => (window i).spacing) (fun i => (window i).light) fitted
    Calculation.bandPart (List.ofFn band) (List.ofFn window) covariance =
      ∑ j, ∑ j', weights j * weights j' * covariance (band j) (band j') := by
  intro fitted weights
  simp only [Calculation.bandPart, pairSum, sum_map_ofFn,
    bandWeight_eq band window enough_samples, weights, fitted]

/-- The calculated cross term is twice the weighted sum of the covariances between the continuum
bands and the line window. -/
theorem crossPart_eq (enough_samples : IsUnit ((designMatrix band)ᵀ * designMatrix band))
    (covariance : Sample ℝ → Sample ℝ → ℝ) :
    let fitted := designMatrix window *ᵥ fitContinuum (designMatrix band) (fun j => (band j).light)
    let windowWeights := MeasurementEquations.windowWeight (fun i => (window i).spacing) fitted
    let bandWeights := MeasurementEquations.bandWeight (designMatrix band) (designMatrix window)
      (fun i => (window i).spacing) (fun i => (window i).light) fitted
    Calculation.crossPart (List.ofFn band) (List.ofFn window) covariance =
      2 * ∑ j, ∑ i, bandWeights j * windowWeights i * covariance (band j) (window i) := by
  intro fitted windowWeights bandWeights
  simp only [Calculation.crossPart, pairSum, sum_map_ofFn,
    windowWeight_eq band window enough_samples, bandWeight_eq band window enough_samples,
    windowWeights, bandWeights, fitted, one_add_one_eq_two]

/-!

## E. One fit per line

-/

/-- Fitting the continuum once per line gives the same equivalent width and variance parts as
fitting it for every sample. The equality also holds in floating-point arithmetic. -/
theorem lineResult_eq {α : Type*} [Add α] [Sub α] [Mul α] [Div α] [OfNat α 0] [OfNat α 1]
    (band window : List (Sample α)) (covariance : Sample α → Sample α → α) :
    lineResult band window covariance =
      { width := Calculation.width band window
        window := Calculation.windowPart band window covariance
        band := Calculation.bandPart band window covariance
        cross := Calculation.crossPart band window covariance } := by
  simp only [lineResult, lineResultFrom, Calculation.width, Calculation.windowPart,
    Calculation.bandPart,
    Calculation.crossPart, pairSum, pairSumOf, Calculation.windowWeight, Calculation.bandWeight,
    Calculation.fitted, List.map_map, Function.comp_def]

/-!

## F. Total variance

-/

/-- For noise with the given covariances, the three calculated parts add up to the variance of the
first-order error of the equivalent width. -/
theorem variance_eq (enough_samples : IsUnit ((designMatrix band)ᵀ * designMatrix band))
    {Ω : Type*} [MeasurableSpace Ω] {P : Measure Ω} [IsProbabilityMeasure P]
    {bandNoise : Fin nb → Ω → ℝ} {windowNoise : Fin nw → Ω → ℝ}
    (band_finite : ∀ j, MemLp (bandNoise j) 2 P) (window_finite : ∀ i, MemLp (windowNoise i) 2 P)
    (covariance : Sample ℝ → Sample ℝ → ℝ)
    (band_shared : ∀ j j', cov[bandNoise j, bandNoise j'; P] = covariance (band j) (band j'))
    (window_shared : ∀ i i',
      cov[windowNoise i, windowNoise i'; P] = covariance (window i) (window i'))
    (both_shared : ∀ j i, cov[bandNoise j, windowNoise i; P] = covariance (band j) (window i)) :
    let fitted := designMatrix window *ᵥ fitContinuum (designMatrix band) (fun j => (band j).light)
    let windowWeights := MeasurementEquations.windowWeight (fun i => (window i).spacing) fitted
    let bandWeights := MeasurementEquations.bandWeight (designMatrix band) (designMatrix window)
      (fun i => (window i).spacing) (fun i => (window i).light) fitted
    Var[fun ω => ∑ j, bandWeights j * bandNoise j ω + ∑ i, windowWeights i * windowNoise i ω; P] =
      Calculation.windowPart (List.ofFn band) (List.ofFn window) covariance +
      Calculation.bandPart (List.ofFn band) (List.ofFn window) covariance +
      Calculation.crossPart (List.ofFn band) (List.ofFn window) covariance := by
  intro fitted windowWeights bandWeights
  rw [variance_weighted_noise band_finite window_finite, windowPart_eq band window enough_samples,
    bandPart_eq band window enough_samples, crossPart_eq band window enough_samples]
  simp only [band_shared, window_shared, both_shared, windowWeights, bandWeights, fitted]

/-!

## G. Instrumental broadening

-/

/-- For a kernel and a spectrum that are constant over each wavelength step, the calculated sum
equals the instrumental broadening integral. -/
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
    simpa using sum_map_ofFn (fun m => step * (weights m * samples m)) id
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
