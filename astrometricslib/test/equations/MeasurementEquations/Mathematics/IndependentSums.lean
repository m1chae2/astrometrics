import Mathlib

/-!

# Variance of sums of independent variables

## i. Overview

The variance of a weighted sum of independent random variables is the sum of their variances, each
times its weight squared.

## ii. Key results

- `variance_sum_weighted` is that rule for any finite family.
- `variance_sum_div_card` gives the variance of an average.
- `covariance_sum_div_left` shows that an average of uncorrelated variables stays uncorrelated.

## iii. Table of contents

- A. Weighted sums
- B. Averages

## iv. References

None.

-/

open MeasureTheory ProbabilityTheory

namespace MeasurementEquations

variable {Ω : Type*} [MeasurableSpace Ω] {P : Measure Ω} [IsProbabilityMeasure P]

/-!

## A. Weighted sums

-/

lemma variance_const_fun (c : ℝ) : Var[fun _ : Ω => c; P] = 0 := by
  rw [← covariance_self aemeasurable_const, covariance_const_left]

lemma variance_sum_weighted {ι : Type*} [Fintype ι] {Z : ι → Ω → ℝ} (weight : ι → ℝ)
    (finite : ∀ a, MemLp (Z a) 2 P) (independent : Pairwise fun a b => IndepFun (Z a) (Z b) P) :
    Var[fun ω => ∑ a, weight a * Z a ω; P] = ∑ a, weight a ^ 2 * Var[Z a; P] := by
  have scaled_finite : ∀ a ∈ Finset.univ, MemLp (fun ω => weight a * Z a ω) 2 P :=
    fun a _ => (finite a).const_mul (weight a)
  have scaled_independent : Set.Pairwise ↑(Finset.univ : Finset ι)
      fun a b => IndepFun (fun ω => weight a * Z a ω) (fun ω => weight b * Z b ω) P :=
    fun a _ b _ different =>
      (independent different).comp (measurable_const_mul _) (measurable_const_mul _)
  have total : (fun ω => ∑ a, weight a * Z a ω) = ∑ a, fun ω => weight a * Z a ω :=
    (Finset.sum_fn _ _).symm
  rw [total, IndepFun.variance_sum scaled_finite scaled_independent]
  exact Finset.sum_congr rfl fun a _ => variance_const_mul _ _ _

/-!

## B. Averages

-/

lemma memLp_sum_div_card {n : ℕ} {X : Fin n → Ω → ℝ} (finite : ∀ i, MemLp (X i) 2 P) :
    MemLp (fun ω => (∑ i, X i ω) / n) 2 P := by
  simp only [div_eq_inv_mul]
  exact (memLp_finsetSum _ fun i _ => finite i).const_mul _

lemma variance_sum_div_card {n : ℕ} (n_pos : 0 < n) {X : Fin n → Ω → ℝ} {v : ℝ}
    (finite : ∀ i, MemLp (X i) 2 P) (independent : Pairwise fun i j => IndepFun (X i) (X j) P)
    (same_variance : ∀ i, Var[X i; P] = v) :
    Var[fun ω => (∑ i, X i ω) / n; P] = v / n := by
  have nonzero : (n : ℝ) ≠ 0 := by positivity
  simp only [div_eq_inv_mul, Finset.mul_sum]
  rw [variance_sum_weighted _ finite independent]
  simp only [same_variance, Finset.sum_const, Finset.card_univ, Fintype.card_fin, nsmul_eq_mul]
  field_simp

lemma covariance_sum_div_left {n : ℕ} {X : Fin n → Ω → ℝ} {Y : Ω → ℝ}
    (finite : ∀ i, MemLp (X i) 2 P) (Y_finite : MemLp Y 2 P)
    (uncorrelated : ∀ i, cov[X i, Y; P] = 0) :
    cov[fun ω => (∑ i, X i ω) / n, Y; P] = 0 := by
  rw [covariance_fun_div_left, covariance_fun_sum_left finite Y_finite]
  simp [uncorrelated]

end MeasurementEquations
