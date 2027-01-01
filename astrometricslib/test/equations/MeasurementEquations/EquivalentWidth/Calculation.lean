/-!

# Calculation of the equivalent width and its error

## i. Overview

The equivalent width of a spectral line is the width of a completely dark band that removes as much
light as the line. This file calculates it from a measured spectrum, together with its error.
`CalculationProofs.lean` proves the formulas, apart from rounding.

## ii. Key results

- `Calculation.lineResult` gives the equivalent width and the three parts of its variance.
- `Calculation.width`, `Calculation.windowPart`, `Calculation.bandPart` and
  `Calculation.crossPart` give the same quantities one at a time.

## iii. Table of contents

- A. Samples of a spectrum
- B. Continuum fit
- C. Equivalent width and weights
- D. Parts of the variance
- E. Instrumental broadening
- F. One fit per line

## iv. References

* K. Vollmann and T. Eversberg, "Remarks on statistical errors in equivalent widths", Astronomische
  Nachrichten 327 (2006), section 2, equation (1).
  https://arxiv.org/abs/astro-ph/0606341
* JCGM 100:2008, Guide to the expression of uncertainty in measurement, clause 5.2, Correlated input
  quantities.
  https://www.bipm.org/documents/20126/2071204/JCGM_100_2008_E.pdf

-/

universe u

namespace MeasurementEquations.Calculation

variable {α : Type u} [Add α] [Sub α] [Mul α] [Div α] [OfNat α 0] [OfNat α 1]

/-!

## A. Samples of a spectrum

The continuum bands are the samples on both sides of the line. The line window holds the samples on
the line.

-/

/-- One sample of a spectrum. -/
structure Sample (α : Type u) where
  /-- Wavelength minus the central wavelength of the line, in any fixed unit. -/
  offset : α
  /-- Wavelength width of the sample, used for samples in the line window. -/
  spacing : α
  /-- Measured flux. -/
  light : α
  /-- Standard deviation of the noise. -/
  sigma : α
  /-- Place in the spectrum counted in samples, used for the noise correlation. -/
  position : Nat

/-- The three numbers of a quadratic, for the terms 1, `x` and `x` squared. -/
structure QuadraticTerms (α : Type u) where
  /-- The number for the term 1. -/
  one : α
  /-- The number for the term `x`. -/
  linear : α
  /-- The number for the term `x` squared. -/
  square : α

/-- The terms 1, `x` and `x * x` of a quadratic. -/
def powers (x : α) : QuadraticTerms α := ⟨1, x, x * x⟩

/-- The scalar product of two sets of three numbers. -/
def dot (u v : QuadraticTerms α) : α := u.one * v.one + u.linear * v.linear + u.square * v.square

/-!

## B. Continuum fit

-/

/-- A symmetric 3 by 3 matrix with rows `(a b c)`, `(b d e)` and `(c e f)`. -/
structure Symmetric (α : Type u) where
  /-- Row 1, column 1. -/
  a : α
  /-- Row 1, column 2. -/
  b : α
  /-- Row 1, column 3. -/
  c : α
  /-- Row 2, column 2. -/
  d : α
  /-- Row 2, column 3. -/
  e : α
  /-- Row 3, column 3. -/
  f : α

/-- The matrix of the least-squares normal equations for the continuum bands. -/
def normalMatrix (band : List (Sample α)) : Symmetric α :=
  let sum (term : QuadraticTerms α → α) : α := List.sum (band.map fun s => term (powers s.offset))
  ⟨sum fun p => p.one * p.one, sum fun p => p.one * p.linear, sum fun p => p.one * p.square,
    sum fun p => p.linear * p.linear, sum fun p => p.linear * p.square,
    sum fun p => p.square * p.square⟩

/-- The solution of `m * answer = right` by Cramer's rule. -/
def solve (m : Symmetric α) (right : QuadraticTerms α) : QuadraticTerms α :=
  let c11 := m.d * m.f - m.e * m.e
  let c12 := m.c * m.e - m.b * m.f
  let c13 := m.b * m.e - m.c * m.d
  let c22 := m.a * m.f - m.c * m.c
  let c23 := m.b * m.c - m.a * m.e
  let c33 := m.a * m.d - m.b * m.b
  let determinant := m.a * c11 + m.b * c12 + m.c * c13
  ⟨(c11 * right.one + c12 * right.linear + c13 * right.square) / determinant,
    (c12 * right.one + c22 * right.linear + c23 * right.square) / determinant,
    (c13 * right.one + c23 * right.linear + c33 * right.square) / determinant⟩

/-- The quadratic continuum fitted by least squares to the samples in the continuum bands. -/
def fit (band : List (Sample α)) : QuadraticTerms α :=
  solve (normalMatrix band)
    ⟨List.sum (band.map fun s => (powers s.offset).one * s.light),
      List.sum (band.map fun s => (powers s.offset).linear * s.light),
      List.sum (band.map fun s => (powers s.offset).square * s.light)⟩

/-- The fitted continuum at the wavelength of one sample. -/
def fitted (band : List (Sample α)) (sample : Sample α) : α :=
  dot (powers sample.offset) (fit band)

/-!

## C. Equivalent width and weights

-/

/-- The equivalent width `W` from the samples in the line window and the continuum bands. -/
def width (band window : List (Sample α)) : α :=
  List.sum (window.map fun s => s.spacing * (1 - s.light / fitted band s))

/-- The derivative of the equivalent width with respect to the flux of one sample in the line
window. -/
def windowWeight (band : List (Sample α)) (sample : Sample α) : α :=
  0 - sample.spacing / fitted band sample

/-- The derivative of the equivalent width with respect to the flux of the sample `beside` in the
continuum bands. -/
def bandWeight (band window : List (Sample α)) (beside : Sample α) : α :=
  List.sum (window.map fun s =>
    s.spacing * s.light / (fitted band s * fitted band s) *
      dot (powers s.offset) (solve (normalMatrix band) (powers beside.offset)))

/-!

## D. Parts of the variance

-/

/-- Weight times weight times covariance, added over every pair of samples from two lists. -/
def pairSum (first second : List (Sample α)) (firstWeight secondWeight : Sample α → α)
    (covariance : Sample α → Sample α → α) : α :=
  List.sum (first.map fun a =>
    List.sum (second.map fun b => firstWeight a * secondWeight b * covariance a b))

/-- The variance of the equivalent width from the noise in the line window. -/
def windowPart (band window : List (Sample α)) (covariance : Sample α → Sample α → α) : α :=
  pairSum window window (windowWeight band) (windowWeight band) covariance

/-- The variance of the equivalent width from the noise in the continuum bands. -/
def bandPart (band window : List (Sample α)) (covariance : Sample α → Sample α → α) : α :=
  pairSum band band (bandWeight band window) (bandWeight band window) covariance

/-- The variance of the equivalent width from the covariance between the line window and the
continuum bands. It can be negative. -/
def crossPart (band window : List (Sample α)) (covariance : Sample α → Sample α → α) : α :=
  (1 + 1) * pairSum band window (bandWeight band window) (windowWeight band) covariance

/-- The covariance of the noise of two samples when the correlation depends only on how many samples
apart they are. `correlation` lists it for 1, 2, ... samples apart, and it is zero farther out. -/
def neighborCovariance (correlation : List α) (a b : Sample α) : α :=
  let apart := (a.position - b.position) + (b.position - a.position)
  let rho := match apart with
    | 0 => 1
    | nearer + 1 => correlation.getD nearer 0
  rho * a.sigma * b.sigma

/-!

## E. Instrumental broadening

-/

/-- The convolution of a broadening kernel with a spectrum at one wavelength, on evenly spaced steps
of width `step`. `samples` are the spectrum values that the kernel `weights` reach. -/
def blurSteps (step : α) (weights samples : List α) : α :=
  List.sum (List.zipWith (fun weight sample => step * (weight * sample)) weights samples)

/-!

## F. One fit per line

`lineResult` gives the equivalent width and the parts of its variance with one continuum fit.

-/

/-- The equivalent width of one line and the three parts of its variance. -/
structure LineResult (α : Type u) where
  /-- The equivalent width `W`. -/
  width : α
  /-- Variance from the noise in the line window. -/
  window : α
  /-- Variance from the noise in the continuum bands. -/
  band : α
  /-- Variance from the covariance between line window and continuum bands, possibly negative. -/
  cross : α

/-- Weight times weight times covariance over every pair, for samples paired with their weight. -/
def pairSumOf (first second : List (α × Sample α)) (covariance : Sample α → Sample α → α) : α :=
  List.sum (first.map fun a => List.sum (second.map fun b => a.1 * b.1 * covariance a.2 b.2))

/-- The equivalent width and variance parts of one line from an already fitted continuum. -/
def lineResultFrom (matrix : Symmetric α) (onLine : List (Sample α × α)) (band : List (Sample α))
    (covariance : Sample α → Sample α → α) : LineResult α :=
  let windowWeighted := onLine.map fun p => (0 - p.1.spacing / p.2, p.1)
  let bandWeighted := band.map fun beside =>
    let reach := solve matrix (powers beside.offset)
    (List.sum (onLine.map fun p =>
      p.1.spacing * p.1.light / (p.2 * p.2) * dot (powers p.1.offset) reach), beside)
  { width := List.sum (onLine.map fun p => p.1.spacing * (1 - p.1.light / p.2))
    window := pairSumOf windowWeighted windowWeighted covariance
    band := pairSumOf bandWeighted bandWeighted covariance
    cross := (1 + 1) * pairSumOf bandWeighted windowWeighted covariance }

/-- The equivalent width of one line and the three parts of its variance, from one continuum fit. -/
def lineResult (band window : List (Sample α)) (covariance : Sample α → Sample α → α) :
    LineResult α :=
  let coefficients := fit band
  lineResultFrom (normalMatrix band) (window.map fun s => (s, dot (powers s.offset) coefficients))
    band covariance

end MeasurementEquations.Calculation
