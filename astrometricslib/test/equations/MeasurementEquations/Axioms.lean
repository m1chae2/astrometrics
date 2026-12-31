import MeasurementEquations.PixelNoise
import MeasurementEquations.EquivalentWidth
import MeasurementEquations.CalculateProofs

/-!
# Which axioms each proof rests on

Run with `lake env lean MeasurementEquations/Axioms.lean` after `lake build`. Only `propext`,
`Classical.choice` and `Quot.sound` (the three standard ones) may appear.
-/

-- Statements 1 to 8
#print axioms MeasurementEquations.mean_pixelValue
#print axioms MeasurementEquations.variance_pixelValue
#print axioms MeasurementEquations.rounding_error
#print axioms MeasurementEquations.equivalentWidth_blur
#print axioms MeasurementEquations.measuredWidth_eq
#print axioms MeasurementEquations.measuredWidth_error
#print axioms MeasurementEquations.measuredWidth_hasFDerivAt
#print axioms MeasurementEquations.variance_width

-- The assumptions can hold, and the join of Statements 7 and 8 (Statements 9 and 10)
#print axioms MeasurementEquations.pixelAssumptions_possible
#print axioms MeasurementEquations.measuredWidth_small_noise
#print axioms MeasurementEquations.variance_measuredWidth_small_noise

-- The computable formulas are the frozen ones
#print axioms MeasurementEquations.fit_eq
#print axioms MeasurementEquations.fitted_eq
#print axioms MeasurementEquations.width_eq
#print axioms MeasurementEquations.windowWeight_eq
#print axioms MeasurementEquations.bandWeight_eq
#print axioms MeasurementEquations.windowPart_eq
#print axioms MeasurementEquations.bandPart_eq
#print axioms MeasurementEquations.crossPart_eq
#print axioms MeasurementEquations.variance_eq
#print axioms MeasurementEquations.lineResult_eq
#print axioms MeasurementEquations.blurSteps_eq
