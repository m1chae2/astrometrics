import Mathlib

/-!

# Mean and mean square of a Poisson distribution

## i. Overview

Photons arrive at random, so the number collected in a given time follows a Poisson distribution.
This file gives the mean of that number and of its square.

## ii. Key results

- `integral_poisson_count` shows that the mean is the rate.
- `integral_poisson_count_sq` shows that the mean square is the rate squared plus the rate.

## iii. Table of contents

- A. Series over the counts
- B. Mean and mean square

## iv. References

* OpenStax, Introductory Statistics 2e, section 4.6, Poisson Distribution.
  https://openstax.org/books/introductory-statistics-2e/pages/4-6-poisson-distribution

-/

open MeasureTheory ProbabilityTheory Real
open scoped NNReal Nat

namespace MeasurementEquations

/-!

## A. Series over the counts

-/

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

/-!

## B. Mean and mean square

-/

lemma integrable_poisson_count (r : ℝ≥0) :
    Integrable (fun n : ℕ => (n : ℝ) ^ 1) (poissonMeasure r) := by
  rw [integrable_poissonMeasure_iff]
  simpa using (hasSum_poisson_count r).summable

lemma integrable_poisson_count_sq (r : ℝ≥0) :
    Integrable (fun n : ℕ => (n : ℝ) ^ 2) (poissonMeasure r) := by
  rw [integrable_poissonMeasure_iff]
  simpa using (hasSum_poisson_count_sq r).summable

/-- The mean of a Poisson distributed photon count is its rate. -/
lemma integral_poisson_count (r : ℝ≥0) : ∫ n : ℕ, (n : ℝ) ^ 1 ∂poissonMeasure r = r := by
  rw [integral_poissonMeasure]
  simpa using (hasSum_poisson_count r).tsum_eq

/-- The mean square of a Poisson distributed photon count is the rate squared plus the rate. -/
lemma integral_poisson_count_sq (r : ℝ≥0) :
    ∫ n : ℕ, (n : ℝ) ^ 2 ∂poissonMeasure r = (r : ℝ) ^ 2 + r := by
  rw [integral_poissonMeasure]
  simpa using (hasSum_poisson_count_sq r).tsum_eq

end MeasurementEquations
