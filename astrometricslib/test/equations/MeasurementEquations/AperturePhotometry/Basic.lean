import Mathlib
import MeasurementEquations.CameraPixel.Calibration

/-!

# Noise of an aperture flux

## i. Overview

Aperture photometry adds up the calibrated pixels of a star, each by the share of it that lies
inside the circle, and subtracts the sky level times the area. This file proves the mean and the
variance of that net flux, which is the CCD equation for a circle that cuts through pixels.

The pixels are independent, one flat value and one sky level apply to all of them, and the master
dark has no noise. The stars do not scintillate, because scintillation is shared between pixels.

## ii. Key results

- `netFlux` is the net flux of an aperture.
- `mean_netFlux` gives its mean.
- `variance_netFlux` gives its variance for any sky estimate.
- `variance_netFlux_mean_sky` and `variance_netFlux_median_sky` give it for a sky level from the
  mean or the median of a sky ring.
- `sum_sq_weight_mul_le` compares two ways to count the star's own photon noise.

## iii. Table of contents

- A. The net flux
- B. Pixels of the aperture
- C. Mean
- D. Variance
- E. Sky level from a ring

## iv. References

* S. B. Howell, Handbook of CCD Astronomy, 2nd ed. (Cambridge University Press, 2006),
  section 4.4, Signal-to-noise ratio.

-/

open MeasureTheory ProbabilityTheory
open scoped NNReal ENNReal

namespace MeasurementEquations

/-!

## A. The net flux

-/

/-- The net flux of a star, the sum of the pixels times their weights minus the sky level times the
sum of the weights. A weight is the share of a pixel inside the aperture. -/
noncomputable def netFlux {Ω : Type*} {n : ℕ} (weight : Fin n → ℝ) (pixel : Fin n → Ω → ℝ)
    (sky : Ω → ℝ) (ω : Ω) : ℝ :=
  (∑ i, weight i * pixel i ω) - (∑ i, weight i) * sky ω

lemma netFlux_eq {Ω : Type*} {n : ℕ} (weight : Fin n → ℝ) (pixel : Fin n → Ω → ℝ) (sky : Ω → ℝ) :
    netFlux weight pixel sky =
      fun ω => (∑ i, weight i * pixel i ω) - (∑ i, weight i) * sky ω :=
  rfl

/-- Calibrated pixels, each made from its own counted electrons and read noise, with one gain, bias,
master dark and flat. -/
noncomputable def calibratedPixels {Ω ι : Type*} (count : ι → Ω → ℕ) (read : ι → Ω → ℝ)
    (gain bias darkLevel flat : ℝ) (a : ι) : Ω → ℝ :=
  calibratedValue (pixelValue (count a) (read a) gain bias) (fun _ => darkLevel) flat

/-!

## B. Pixels of the aperture

-/

variable {Ω ι : Type*} [MeasurableSpace Ω] {P : Measure Ω} [IsProbabilityMeasure P]
  {light : ι → Ω → ℝ≥0} {count : ι → Ω → ℕ} {read : ι → Ω → ℝ}
  {electrons readNoise gain bias darkLevel flat : ℝ}

lemma memLp_calibratedPixels {a : ι}
    (h : PixelAssumptions P (light a) (count a) (read a) electrons readNoise 0) :
    MemLp (calibratedPixels count read gain bias darkLevel flat a) 2 P :=
  memLp_calibratedValue (memLp_pixelValue h) (memLp_const _)

lemma integral_calibratedPixels {a : ι}
    (h : PixelAssumptions P (light a) (count a) (read a) electrons readNoise 0) :
    ∫ ω, calibratedPixels count read gain bias darkLevel flat a ω ∂P =
      (pixelMean electrons gain bias - darkLevel) / flat := by
  rw [calibratedPixels, integral_calibratedValue ((memLp_pixelValue h).integrable one_le_two)
    (integrable_const _), mean_pixelValue h, integral_const, probReal_univ, one_smul]

lemma variance_calibratedPixels {a : ι}
    (h : PixelAssumptions P (light a) (count a) (read a) electrons readNoise 0) :
    Var[calibratedPixels count read gain bias darkLevel flat a; P] =
      (electrons + readNoise ^ 2) / (gain * flat) ^ 2 := by
  rw [calibratedPixels, variance_calibratedValue_uncorrelated (memLp_pixelValue h) (memLp_const _)
    (covariance_const_right _), variance_pixelValue h, variance_const_fun, pixelVariance]
  ring

lemma indepFun_calibratedPixels {a : ι} {other : Ω → ℝ}
    (independent : IndepFun (pixelValue (count a) (read a) gain bias) other P) :
    IndepFun (calibratedPixels count read gain bias darkLevel flat a) other P :=
  independent.comp (φ := fun x : ℝ => (x - darkLevel) / flat) (by fun_prop) measurable_id

lemma pairwise_indepFun_calibratedPixels
    (independent : Pairwise fun a b => IndepFun (pixelValue (count a) (read a) gain bias)
      (pixelValue (count b) (read b) gain bias) P) :
    Pairwise fun a b => IndepFun (calibratedPixels count read gain bias darkLevel flat a)
      (calibratedPixels count read gain bias darkLevel flat b) P :=
  fun _ _ different => (independent different).comp
    (φ := fun x : ℝ => (x - darkLevel) / flat) (ψ := fun x : ℝ => (x - darkLevel) / flat)
    (by fun_prop) (by fun_prop)

/-!

## C. Mean

-/

variable {n : ℕ} {weight : Fin n → ℝ} {starElectrons : Fin n → ℝ}
  {skyElectrons darkElectrons : ℝ} {sky : Ω → ℝ}
  {apertureLight : Fin n → Ω → ℝ≥0} {apertureCount : Fin n → Ω → ℕ}
  {apertureRead : Fin n → Ω → ℝ}

lemma integral_netFlux {pixel : Fin n → Ω → ℝ} (pixel_integrable : ∀ i, Integrable (pixel i) P)
    (sky_integrable : Integrable sky P) :
    ∫ ω, netFlux weight pixel sky ω ∂P =
      (∑ i, weight i * ∫ ω, pixel i ω ∂P) - (∑ i, weight i) * ∫ ω, sky ω ∂P := by
  have weighted : ∀ i ∈ Finset.univ, Integrable (fun ω => weight i * pixel i ω) P :=
    fun i _ => (pixel_integrable i).const_mul _
  simp only [netFlux_eq]
  rw [integral_sub (integrable_finsetSum _ weighted) (sky_integrable.const_mul _),
    integral_finsetSum _ weighted, integral_const_mul]
  simp only [integral_const_mul]

lemma sum_weight_mul_add_sub (weight value : Fin n → ℝ) (level : ℝ) :
    (∑ i, weight i * (value i + level)) - (∑ i, weight i) * level = ∑ i, weight i * value i := by
  simp only [mul_add, Finset.sum_add_distrib, Finset.sum_mul, add_sub_cancel_right]

/-- The mean net flux is the weighted star light in the aperture, for a sky level that is right on
average. -/
theorem mean_netFlux
    (pixels : ∀ i, PixelAssumptions P (apertureLight i) (apertureCount i) (apertureRead i)
      (starElectrons i + skyElectrons + darkElectrons) readNoise 0)
    (sky_integrable : Integrable sky P)
    (sky_right : ∫ ω, sky ω ∂P =
      (pixelMean (skyElectrons + darkElectrons) gain bias - darkLevel) / flat) :
    ∫ ω, netFlux weight
        (calibratedPixels apertureCount apertureRead gain bias darkLevel flat) sky ω ∂P =
      (∑ i, weight i * starElectrons i) / (gain * flat) := by
  have split : ∀ i, (pixelMean (starElectrons i + skyElectrons + darkElectrons) gain bias -
      darkLevel) / flat = starElectrons i / (gain * flat) +
      (pixelMean (skyElectrons + darkElectrons) gain bias - darkLevel) / flat := by
    intro i
    simp only [pixelMean]
    ring
  rw [integral_netFlux (fun i => (memLp_calibratedPixels (pixels i)).integrable one_le_two)
    sky_integrable, sky_right]
  simp only [integral_calibratedPixels (pixels _), split, sum_weight_mul_add_sub]
  simp only [mul_div_assoc', ← Finset.sum_div]

/-!

## D. Variance

-/

lemma variance_netFlux_uncorrelated {pixel : Fin n → Ω → ℝ}
    (pixel_finite : ∀ i, MemLp (pixel i) 2 P)
    (sky_finite : MemLp sky 2 P)
    (independent : Pairwise fun i j => IndepFun (pixel i) (pixel j) P)
    (uncorrelated : ∀ i, cov[pixel i, sky; P] = 0) :
    Var[netFlux weight pixel sky; P] =
      (∑ i, weight i ^ 2 * Var[pixel i; P]) + (∑ i, weight i) ^ 2 * Var[sky; P] := by
  have sum_finite : MemLp (fun ω => ∑ i, weight i * pixel i ω) 2 P :=
    memLp_finsetSum _ fun i _ => (pixel_finite i).const_mul _
  have no_covariance : cov[fun ω => ∑ i, weight i * pixel i ω,
      fun ω => (∑ i, weight i) * sky ω; P] = 0 := by
    rw [covariance_const_mul_right,
      covariance_fun_sum_left (fun i => (pixel_finite i).const_mul (weight i)) sky_finite]
    simp [covariance_const_mul_left, uncorrelated]
  rw [netFlux_eq, variance_fun_sub sum_finite (sky_finite.const_mul _), no_covariance,
    variance_sum_weighted _ pixel_finite independent, variance_const_mul]
  ring

/-- The variance of the net flux is the sum of the pixel variances times their weights squared, plus
the variance of the sky level times the aperture area squared, for an independent sky level. -/
theorem variance_netFlux
    (pixels : ∀ i, PixelAssumptions P (apertureLight i) (apertureCount i) (apertureRead i)
      (starElectrons i + skyElectrons + darkElectrons) readNoise 0)
    (independent : Pairwise fun i j =>
      IndepFun (pixelValue (apertureCount i) (apertureRead i) gain bias)
        (pixelValue (apertureCount j) (apertureRead j) gain bias) P)
    (sky_finite : MemLp sky 2 P)
    (sky_independent : ∀ i,
      IndepFun (pixelValue (apertureCount i) (apertureRead i) gain bias) sky P) :
    Var[netFlux weight
        (calibratedPixels apertureCount apertureRead gain bias darkLevel flat) sky; P] =
      (∑ i, weight i ^ 2 * (starElectrons i + skyElectrons + darkElectrons + readNoise ^ 2)) /
          (gain * flat) ^ 2 +
        (∑ i, weight i) ^ 2 * Var[sky; P] := by
  have pixel_finite := fun i => memLp_calibratedPixels (gain := gain) (bias := bias)
    (darkLevel := darkLevel) (flat := flat) (pixels i)
  have uncorrelated := fun i => (indepFun_calibratedPixels (darkLevel := darkLevel) (flat := flat)
    (sky_independent i)).covariance_eq_zero (pixel_finite i) sky_finite
  rw [variance_netFlux_uncorrelated pixel_finite sky_finite
    (pairwise_indepFun_calibratedPixels independent) uncorrelated]
  simp only [variance_calibratedPixels (pixels _), mul_div_assoc', ← Finset.sum_div]

/-!

## E. Sky level from a ring

-/

/-- With a sky level as noisy as the median of the sky ring, the variance of the net flux is the CCD
equation of the pipeline with the exact star term. That median variance, `π / 2` times that of the
mean, holds for normal noise in large rings and is assumed here. -/
theorem variance_netFlux_median_sky {ringPixels : ℕ}
    (pixels : ∀ i, PixelAssumptions P (apertureLight i) (apertureCount i) (apertureRead i)
      (starElectrons i + skyElectrons + darkElectrons) readNoise 0)
    (independent : Pairwise fun i j =>
      IndepFun (pixelValue (apertureCount i) (apertureRead i) gain bias)
        (pixelValue (apertureCount j) (apertureRead j) gain bias) P)
    (sky_finite : MemLp sky 2 P)
    (sky_independent : ∀ i,
      IndepFun (pixelValue (apertureCount i) (apertureRead i) gain bias) sky P)
    (median_variance : Var[sky; P] = Real.pi / 2 *
      ((skyElectrons + darkElectrons + readNoise ^ 2) / (gain * flat) ^ 2) / ringPixels) :
    Var[netFlux weight
        (calibratedPixels apertureCount apertureRead gain bias darkLevel flat) sky; P] =
      ((∑ i, weight i ^ 2 * starElectrons i) +
          ((∑ i, weight i ^ 2) + Real.pi / 2 * (∑ i, weight i) ^ 2 / ringPixels) *
            (skyElectrons + darkElectrons + readNoise ^ 2)) / (gain * flat) ^ 2 := by
  have split : ∑ i, weight i ^ 2 * (starElectrons i + skyElectrons + darkElectrons +
      readNoise ^ 2) = (∑ i, weight i ^ 2 * starElectrons i) +
      (∑ i, weight i ^ 2) * (skyElectrons + darkElectrons + readNoise ^ 2) := by
    rw [Finset.sum_mul, ← Finset.sum_add_distrib]
    exact Finset.sum_congr rfl fun i _ => by ring
  rw [variance_netFlux pixels independent sky_finite sky_independent, median_variance, split]
  ring

/-- With the sky level taken as the mean of independent ring pixels, the variance of the net flux is
the star's photon noise plus the sky, dark and read noise of the aperture and of the ring mean. -/
theorem variance_netFlux_mean_sky {m : ℕ} (ring_nonempty : 0 < m)
    {light : Fin n ⊕ Fin m → Ω → ℝ≥0} {count : Fin n ⊕ Fin m → Ω → ℕ}
    {read : Fin n ⊕ Fin m → Ω → ℝ}
    (aperture : ∀ i, PixelAssumptions P (light (.inl i)) (count (.inl i)) (read (.inl i))
      (starElectrons i + skyElectrons + darkElectrons) readNoise 0)
    (ring : ∀ j, PixelAssumptions P (light (.inr j)) (count (.inr j)) (read (.inr j))
      (skyElectrons + darkElectrons) readNoise 0)
    (independent : Pairwise fun a b => IndepFun (pixelValue (count a) (read a) gain bias)
      (pixelValue (count b) (read b) gain bias) P) :
    Var[netFlux weight (fun i => calibratedPixels count read gain bias darkLevel flat (.inl i))
        (fun ω => (∑ j, calibratedPixels count read gain bias darkLevel flat (.inr j) ω) / m); P] =
      ((∑ i, weight i ^ 2 * starElectrons i) +
          ((∑ i, weight i ^ 2) + (∑ i, weight i) ^ 2 / m) *
            (skyElectrons + darkElectrons + readNoise ^ 2)) / (gain * flat) ^ 2 := by
  have apart := pairwise_indepFun_calibratedPixels (darkLevel := darkLevel) (flat := flat)
    independent
  have inside := fun i => memLp_calibratedPixels (gain := gain) (bias := bias)
    (darkLevel := darkLevel) (flat := flat) (aperture i)
  have outside := fun j => memLp_calibratedPixels (gain := gain) (bias := bias)
    (darkLevel := darkLevel) (flat := flat) (ring j)
  have sky_uncorrelated : ∀ i, cov[calibratedPixels count read gain bias darkLevel flat (.inl i),
      fun ω => (∑ j, calibratedPixels count read gain bias darkLevel flat (.inr j) ω) / m; P] =
        0 := by
    intro i
    rw [covariance_comm]
    exact covariance_sum_div_left outside (inside i) fun j =>
      (apart Sum.inr_ne_inl).covariance_eq_zero (outside j) (inside i)
  have ring_variance := variance_sum_div_card ring_nonempty outside
    (fun j k different => apart (Sum.inr_injective.ne different))
    (fun j => variance_calibratedPixels (ring j))
  have split : ∑ i, weight i ^ 2 * (starElectrons i + skyElectrons + darkElectrons +
      readNoise ^ 2) = (∑ i, weight i ^ 2 * starElectrons i) +
      (∑ i, weight i ^ 2) * (skyElectrons + darkElectrons + readNoise ^ 2) := by
    rw [Finset.sum_mul, ← Finset.sum_add_distrib]
    exact Finset.sum_congr rfl fun i _ => by ring
  rw [variance_netFlux_uncorrelated inside (memLp_sum_div_card outside)
    (fun i j different => apart (Sum.inl_injective.ne different)) sky_uncorrelated, ring_variance]
  simp only [variance_calibratedPixels (aperture _), mul_div_assoc', ← Finset.sum_div]
  rw [split]
  ring

/-- Counting the star's own photon noise with the pixel weights, as the pipeline does, gives at
least the exact value with the weights squared. -/
theorem sum_sq_weight_mul_le {n : ℕ} {weight starElectrons : Fin n → ℝ}
    (weight_nonneg : ∀ i, 0 ≤ weight i) (weight_le_one : ∀ i, weight i ≤ 1)
    (star_nonneg : ∀ i, 0 ≤ starElectrons i) :
    ∑ i, weight i ^ 2 * starElectrons i ≤ ∑ i, weight i * starElectrons i :=
  Finset.sum_le_sum fun i _ => mul_le_mul_of_nonneg_right
    (pow_le_of_le_one (weight_nonneg i) (weight_le_one i) two_ne_zero) (star_nonneg i)

end MeasurementEquations
