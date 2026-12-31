/-!
# The formulas a computer can run

The two pixel formulas are used by the theorems and by the table program alike.

The definitions of `EquivalentWidth.lean` are written with real numbers and matrices, which a computer
cannot run. Here the measured width, its weights and the three parts of its scatter are written
with lists and the four operations only, so they run on `Float`. `CalculateProofs.lean` proves that
over the real numbers each of them equals the definition in `EquivalentWidth.lean`. That proof does
**not** cover the rounding of `Float`.

This file needs nothing but Lean itself, so the program compiles without Mathlib.
-/

-- `Type*` is Mathlib's shorthand for a type in any universe. This is the same thing without it.
local macro "Type*" : term => `(Type _)

namespace MeasurementEquations

/-- The average pixel value: collected electrons over the gain, plus the bias. -/
def pixelMean {α : Type*} [Add α] [Div α] (electrons gain bias : α) : α :=
  electrons / gain + bias

/-- The scatter squared of a pixel value. `twinkling` is the scatter of the
light itself, in electrons. -/
def pixelVariance {α : Type*} [Add α] [Mul α] [Div α]
    (electrons readNoise twinkling gain : α) : α :=
  (electrons + readNoise * readNoise + twinkling * twinkling) / (gain * gain)

end MeasurementEquations

namespace MeasurementEquations.Calculate

universe u

variable {α : Type u} [Add α] [Sub α] [Mul α] [Div α] [OfNat α 0] [OfNat α 1]

/-- The sum of a list. -/
def total (values : List α) : α := values.foldr (· + ·) 0

/-- One sample of a spectrum. -/
structure Sample (α : Type u) where
  /-- Wavelength minus the line's center, in any fixed unit. -/
  offset : α
  /-- The width of the sample (used for the samples on the line). -/
  spacing : α
  /-- The measured light. -/
  light : α
  /-- The noise of the sample (used for its scatter). -/
  sigma : α
  /-- Its place in the spectrum, counted in samples (used for the correlation). -/
  position : Nat

/-- Three numbers, one for each term of a quadratic: 1, x and x squared. -/
structure Three (α : Type u) where
  /-- The number that belongs to 1. -/
  one : α
  /-- The number that belongs to x. -/
  linear : α
  /-- The number that belongs to x squared. -/
  square : α

/-- The terms of a quadratic at `x`. -/
def powers (x : α) : Three α := ⟨1, x, x * x⟩

/-- The products of matching numbers, added up. -/
def dot (u v : Three α) : α := u.one * v.one + u.linear * v.linear + u.square * v.square

/-- The 3 by 3 matrix of the normal equations. It is symmetric, so six numbers give it:
rows `(a b c)`, `(b d e)` and `(c e f)`. -/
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

/-- The matrix of the normal equations for the samples beside the line. -/
def normalMatrix (band : List (Sample α)) : Symmetric α :=
  let sum (term : Three α → α) : α := total (band.map fun s => term (powers s.offset))
  ⟨sum fun p => p.one * p.one, sum fun p => p.one * p.linear, sum fun p => p.one * p.square,
    sum fun p => p.linear * p.linear, sum fun p => p.linear * p.square,
    sum fun p => p.square * p.square⟩

/-- Solve the three equations `matrix * answer = right` by cofactors (Cramer's rule). -/
def solve (m : Symmetric α) (right : Three α) : Three α :=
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

/-- The quadratic fitted to the samples beside the line. -/
def fit (band : List (Sample α)) : Three α :=
  solve (normalMatrix band)
    ⟨total (band.map fun s => (powers s.offset).one * s.light),
      total (band.map fun s => (powers s.offset).linear * s.light),
      total (band.map fun s => (powers s.offset).square * s.light)⟩

/-- The fitted continuum at one sample. -/
def fitted (band : List (Sample α)) (sample : Sample α) : α :=
  dot (powers sample.offset) (fit band)

/-- The measured W (`MeasurementEquations.measuredWidth`). -/
def width (band window : List (Sample α)) : α :=
  total (window.map fun s => s.spacing * (1 - s.light / fitted band s))

/-- How much W changes with one sample on the line (`MeasurementEquations.windowWeight`). -/
def windowWeight (band : List (Sample α)) (sample : Sample α) : α :=
  0 - sample.spacing / fitted band sample

/-- How much W changes with one sample beside the line (`MeasurementEquations.bandWeight`). -/
def bandWeight (band window : List (Sample α)) (beside : Sample α) : α :=
  total (window.map fun s =>
    s.spacing * s.light / (fitted band s * fitted band s) *
      dot (powers s.offset) (solve (normalMatrix band) (powers beside.offset)))

/-- Weight times weight times covariance, added over every pair of one sample from each list. -/
def pairSum (first second : List (Sample α)) (firstWeight secondWeight : Sample α → α)
    (covariance : Sample α → Sample α → α) : α :=
  total (first.map fun a =>
    total (second.map fun b => firstWeight a * secondWeight b * covariance a b))

/-- The part of W's scatter squared from the noise on the line. -/
def windowPart (band window : List (Sample α)) (covariance : Sample α → Sample α → α) : α :=
  pairSum window window (windowWeight band) (windowWeight band) covariance

/-- The part of W's scatter squared from the noise beside the line. -/
def bandPart (band window : List (Sample α)) (covariance : Sample α → Sample α → α) : α :=
  pairSum band band (bandWeight band window) (bandWeight band window) covariance

/-- The part of W's scatter squared from what the two noises share. It can be negative. -/
def crossPart (band window : List (Sample α)) (covariance : Sample α → Sample α → α) : α :=
  (1 + 1) * pairSum band window (bandWeight band window) (windowWeight band) covariance

/-- The covariance of the noise of two samples: their noises times a correlation that depends on
how many samples apart they are. `correlation` lists it for 1, 2, ... apart; farther is 0. -/
def neighborCovariance (correlation : List α) (a b : Sample α) : α :=
  let apart := (a.position - b.position) + (b.position - a.position)
  let rho := match apart with
    | 0 => 1
    | nearer + 1 => correlation.getD nearer 0
  rho * a.sigma * b.sigma

/-- A blur on evenly spaced steps: each weight of the blur times the sample it reaches, added up,
times the step. -/
def blurSteps (step : α) (weights samples : List α) : α :=
  total (List.zipWith (fun weight sample => step * (weight * sample)) weights samples)

/-! ## The same, computed once per line

`width`, `bandWeight` and the parts above fit the continuum again for every sample they look at.
`lineResult` fits it once and finds each sample's weight once. `CalculateProofs.lean` proves
(`lineResult_eq`) that it does the same operations in the same order, so it gives the very same
numbers, `Float` included. -/

/-- The results for one spectral line. -/
structure LineResult (α : Type u) where
  /-- The measured W. -/
  width : α
  /-- The part of W's scatter squared from the noise on the line. -/
  window : α
  /-- The part from the noise beside the line. -/
  band : α
  /-- The part from what the two noises share. -/
  cross : α

/-- Weight times weight times covariance over every pair, for samples that carry their weight. -/
def pairSumOf (first second : List (α × Sample α)) (covariance : Sample α → Sample α → α) : α :=
  total (first.map fun a => total (second.map fun b => a.1 * b.1 * covariance a.2 b.2))

/-- The results, given the fit, the matrix and the continuum at each sample on the line. -/
def lineResultFrom (matrix : Symmetric α) (onLine : List (Sample α × α)) (band : List (Sample α))
    (covariance : Sample α → Sample α → α) : LineResult α :=
  let windowWeighted := onLine.map fun p => (0 - p.1.spacing / p.2, p.1)
  let bandWeighted := band.map fun beside =>
    let reach := solve matrix (powers beside.offset)
    (total (onLine.map fun p =>
      p.1.spacing * p.1.light / (p.2 * p.2) * dot (powers p.1.offset) reach), beside)
  { width := total (onLine.map fun p => p.1.spacing * (1 - p.1.light / p.2))
    window := pairSumOf windowWeighted windowWeighted covariance
    band := pairSumOf bandWeighted bandWeighted covariance
    cross := (1 + 1) * pairSumOf bandWeighted windowWeighted covariance }

/-- W and the three parts of its scatter squared, with one fit for the whole line. -/
def lineResult (band window : List (Sample α)) (covariance : Sample α → Sample α → α) :
    LineResult α :=
  let coefficients := fit band
  lineResultFrom (normalMatrix band) (window.map fun s => (s, dot (powers s.offset) coefficients))
    band covariance

end MeasurementEquations.Calculate
