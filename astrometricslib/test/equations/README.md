# Proofs for the measurement math

Terms are defined in the [glossary](../../../documentation/Glossary.md).

Lean is a program that accepts a proof only when every step follows. This folder uses it to check some of the math behind the measurements. Lean cannot tell whether the starting assumptions match the real sky or camera.

## What is proved

- **One pixel.** Its average is the electrons over the gain (electrons per step), plus the bias (a fixed offset). Its variance (scatter squared) holds photon noise, read noise and scintillation (the star's twinkling) only. Rounding moves a value by half a step at most.
- **Equivalent width W** of a line, the width of a completely dark band that removes as much light as the line. A blur that loses no light keeps W. With no noise, and only the continuum (light without the line) beside the line, the measured W is right for those samples. Otherwise the proof gives the exact error.
- **Error of W.** As noise shrinks, the variance of W approaches three parts: noise on the line, noise beside it, and what they share.
- **The formulas used for calculating** equal the definitions, apart from rounding.

## Conditions

- Photons arrive at random (the Poisson law). The pixel is not full.
- Read noise averages zero and ignores the photon count.
- The blur result needs a flat continuum.
- The fit needs enough samples beside the line, and a continuum that is not zero under it. The computer version fits a quadratic (a curve with one bend).
- The error result needs noise that never passes a fixed limit.

One proof shows that the pixel conditions can all hold.

## Not covered

- Rounding inside the computer, and the final square root.
- Which samples the program picks, and their widths.
- Extra error for a poor fit.
- Whether a dip is a real line.
- The pipeline's own code. A test compares its results with Lean's for made-up lines, which is a check and not a proof.

## Files

| File | Holds |
| --- | --- |
| `MeasurementEquations/CameraPixel/Moments.lean` | Pixel mean and variance formulas |
| `MeasurementEquations/CameraPixel/Basic.lean` | Pixel proofs |
| `MeasurementEquations/CameraPixel/Consistency.lean` | Proof that the pixel conditions can hold |
| `MeasurementEquations/EquivalentWidth/Basic.lean` | Definition of W and the blur proof |
| `MeasurementEquations/EquivalentWidth/Measurement.lean` | Proofs on measuring W |
| `MeasurementEquations/EquivalentWidth/Uncertainty.lean` | Proofs on the error of W |
| `MeasurementEquations/EquivalentWidth/Calculation.lean` | Computer formulas |
| `MeasurementEquations/EquivalentWidth/CalculationProofs.lean` | Their proofs |
| `MeasurementEquations/Mathematics/PoissonMoments.lean` | Photon count facts |
| `AxiomCheck.lean` | What proofs rest on |
| `EquationTable.lean` | Table program |
| `tables/` | Made-up lines and pixels, and what Lean computed for them |
| `make_lines_table.py` | Makes up the lines |
| `make_pixels_table.py` | Makes up the pixels |
| `test_line_width_matches_lean.py` | Compares the pipeline with Lean |

Names and files follow the [conventions of Physlib](https://github.com/leanprover-community/physlib/tree/HEAD/docs/ContributionHandbook), the Lean library for physics.

## How to run it

Install Lean with its installer, `elan`. In this folder, run:

```bash
lake exe cache get    # get Mathlib, the math library (about 8 GB)
lake build            # check every proof
lake env lean AxiomCheck.lean
lake exe equation_table lines tables/lines.tsv tables/lines_by_lean.tsv
lake exe equation_table pixels tables/pixels.tsv tables/pixels_by_lean.tsv
```

The third command should list only `propext`, `Classical.choice` and `Quot.sound`, Lean's standard starting rules. `EquationTable.lean` describes the columns of both tables.
