import Mathlib

/-!
# The first two moments of a Poisson count

A Poisson count with rate `r` averages `r`, and its square averages `r ^ 2 + r`.
-/

open MeasureTheory ProbabilityTheory Real
open scoped NNReal Nat

namespace MeasurementEquations

/-- Each count times its Poisson chance adds up to the rate. -/
lemma hasSum_poisson_count (r : ℝ≥0) :
    HasSum (fun n : ℕ => exp (-r) * (r : ℝ) ^ n / (n)! * (n : ℝ)) r := by
  have h := (hasSum_one_poissonMeasure r).mul_left (r : ℝ)
  rw [mul_one] at h
  have hshift : (fun n : ℕ => exp (-r) * (r : ℝ) ^ (n + 1) / (n + 1)! * ((n + 1 : ℕ) : ℝ)) =
      fun n : ℕ => (r : ℝ) * (exp (-r) * (r : ℝ) ^ n / (n)!) := by
    funext n
    rw [Nat.factorial_succ]
    push_cast
    field_simp
    ring
  rw [← hshift] at h
  have := (hasSum_nat_add_iff (f := fun n : ℕ => exp (-r) * (r : ℝ) ^ n / (n)! * (n : ℝ)) 1).1 h
  simpa using this

/-- Each `n * (n - 1)` times its Poisson chance adds up to the rate squared. -/
lemma hasSum_poisson_pairs (r : ℝ≥0) :
    HasSum (fun n : ℕ => exp (-r) * (r : ℝ) ^ n / (n)! * ((n : ℝ) * ((n : ℝ) - 1))) ((r : ℝ) ^ 2) := by
  have h := (hasSum_one_poissonMeasure r).mul_left ((r : ℝ) ^ 2)
  rw [mul_one] at h
  have hshift : (fun n : ℕ => exp (-r) * (r : ℝ) ^ (n + 2) / (n + 2)! *
        (((n + 2 : ℕ) : ℝ) * (((n + 2 : ℕ) : ℝ) - 1))) =
      fun n : ℕ => (r : ℝ) ^ 2 * (exp (-r) * (r : ℝ) ^ n / (n)!) := by
    funext n
    rw [Nat.factorial_succ, Nat.factorial_succ]
    push_cast
    field_simp
    ring
  rw [← hshift] at h
  have := (hasSum_nat_add_iff
    (f := fun n : ℕ => exp (-r) * (r : ℝ) ^ n / (n)! * ((n : ℝ) * ((n : ℝ) - 1))) 2).1 h
  simpa [Finset.sum_range_succ] using this

/-- Each squared count times its Poisson chance adds up to `r ^ 2 + r`. -/
lemma hasSum_poisson_count_sq (r : ℝ≥0) :
    HasSum (fun n : ℕ => exp (-r) * (r : ℝ) ^ n / (n)! * (n : ℝ) ^ 2) ((r : ℝ) ^ 2 + r) := by
  have h := (hasSum_poisson_pairs r).add (hasSum_poisson_count r)
  have hsplit : (fun n : ℕ => exp (-r) * (r : ℝ) ^ n / (n)! * (n : ℝ) ^ 2) =
      fun n : ℕ => exp (-r) * (r : ℝ) ^ n / (n)! * ((n : ℝ) * ((n : ℝ) - 1)) +
        exp (-r) * (r : ℝ) ^ n / (n)! * (n : ℝ) := by
    funext n
    ring
  rw [hsplit]
  exact h

/-- A Poisson count has a finite average. -/
lemma integrable_poisson_count (r : ℝ≥0) :
    Integrable (fun n : ℕ => (n : ℝ) ^ 1) (poissonMeasure r) := by
  rw [integrable_poissonMeasure_iff]
  simpa using (hasSum_poisson_count r).summable

/-- The square of a Poisson count has a finite average. -/
lemma integrable_poisson_count_sq (r : ℝ≥0) :
    Integrable (fun n : ℕ => (n : ℝ) ^ 2) (poissonMeasure r) := by
  rw [integrable_poissonMeasure_iff]
  simpa using (hasSum_poisson_count_sq r).summable

/-- The average of a Poisson count is its rate. -/
lemma integral_poisson_count (r : ℝ≥0) : ∫ n : ℕ, (n : ℝ) ^ 1 ∂poissonMeasure r = r := by
  rw [integral_poissonMeasure]
  simpa using (hasSum_poisson_count r).tsum_eq

/-- The average of a squared Poisson count is the rate squared plus the rate. -/
lemma integral_poisson_count_sq (r : ℝ≥0) :
    ∫ n : ℕ, (n : ℝ) ^ 2 ∂poissonMeasure r = (r : ℝ) ^ 2 + r := by
  rw [integral_poissonMeasure]
  simpa using (hasSum_poisson_count_sq r).tsum_eq

end MeasurementEquations
