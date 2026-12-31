import GoldDisc.Noise
import GoldDisc.LineWidth
import GoldDisc.CalculateProofs

/-!
# Which axioms each proof rests on

Run with `lake env lean GoldDisc/Axioms.lean` after `lake build`. Only `propext`,
`Classical.choice` and `Quot.sound` (the three standard ones) may appear.
-/

-- Statements 1 to 8
#print axioms GoldDisc.mean_pixelValue
#print axioms GoldDisc.variance_pixelValue
#print axioms GoldDisc.rounding_error
#print axioms GoldDisc.equivalentWidth_blur
#print axioms GoldDisc.measuredWidth_eq
#print axioms GoldDisc.measuredWidth_error
#print axioms GoldDisc.measuredWidth_hasFDerivAt
#print axioms GoldDisc.variance_width

-- The assumptions can hold, and the join of Statements 7 and 8 (Statements 9 and 10)
#print axioms GoldDisc.pixelAssumptions_possible
#print axioms GoldDisc.measuredWidth_small_noise
#print axioms GoldDisc.variance_measuredWidth_small_noise

-- The computable formulas are the frozen ones
#print axioms GoldDisc.fit_eq
#print axioms GoldDisc.fitted_eq
#print axioms GoldDisc.width_eq
#print axioms GoldDisc.windowWeight_eq
#print axioms GoldDisc.bandWeight_eq
#print axioms GoldDisc.windowPart_eq
#print axioms GoldDisc.bandPart_eq
#print axioms GoldDisc.crossPart_eq
#print axioms GoldDisc.variance_eq
#print axioms GoldDisc.lineResult_eq
#print axioms GoldDisc.blurSteps_eq
