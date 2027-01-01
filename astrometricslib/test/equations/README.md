# Proofs for the measurement math

Terms are defined in the [glossary](../../../documentation/Glossary.md).

Lean is a program that accepts a proof only when every step follows. This folder uses it to check the math behind some measurements. Lean cannot tell whether the starting assumptions match the real sky or camera.

## What is proved

- **One pixel:** its average and variance (scatter squared), from photon noise, read noise and scintillation (twinkling). Rounding moves a value by half a step at most.
- **Equivalent width W**, the width of a completely dark band that removes as much light as a line: its definition, when the measured W is exact, how far off it is otherwise, and its variance for small noise.
- **Gaussian line:** its strength, as the made-up stars use it, is its W, also after blurring.
- **Calibrated pixel:** exact masters give back the light on average. A shared master dark's noise does not average out.
- **Aperture flux:** its variance follows the CCD equation (the noise budget of a camera).
- **The calculation formulas** equal the definitions, apart from rounding.

## Conditions

- Photons arrive at random (the Poisson law), pixels are not full, and read noise ignores the photon count.
- The blur results need a flat continuum (the light without the line).
- The line fit needs enough samples beside the line, and the error result needs noise that never passes a limit.
- The aperture result needs independent pixels, one flat value, no twinkling and a master dark without noise. For a median sky it assumes the known variance of a median in large rings.

## Not covered

- Rounding inside the computer, the program's choice of samples, and noise of the master flat.
- Whether a dip is a real line.
- The pipeline's own code. A test compares it with Lean on made-up lines, which is a check and not a proof.

## Files

| File | Holds |
| --- | --- |
| `MeasurementEquations/CameraPixel/Moments.lean` | Pixel mean and variance formulas |
| `MeasurementEquations/CameraPixel/Basic.lean` | Pixel proofs |
| `MeasurementEquations/CameraPixel/Consistency.lean` | Proof that the pixel conditions can hold |
| `MeasurementEquations/CameraPixel/Calibration.lean` | Proofs on the calibrated pixel |
| `MeasurementEquations/AperturePhotometry/Basic.lean` | Proofs on the aperture flux |
| `MeasurementEquations/EquivalentWidth/GaussianLine.lean` | Proofs on a Gaussian line |
| `MeasurementEquations/EquivalentWidth/Basic.lean` | Definition of W and the blur proof |
| `MeasurementEquations/EquivalentWidth/Measurement.lean` | Proofs on measuring W |
| `MeasurementEquations/EquivalentWidth/Uncertainty.lean` | Proofs on the error of W |
| `MeasurementEquations/EquivalentWidth/Calculation.lean` | Computer formulas |
| `MeasurementEquations/EquivalentWidth/CalculationProofs.lean` | Their proofs |
| `MeasurementEquations/Mathematics/` | Facts from mathematics that the proofs use |
| `AxiomCheck.lean` | What proofs rest on |
| `EquationTable.lean` | Table program |
| `tables/` | Made-up inputs, and what Lean computed for them |
| `make_lines_table.py` | Makes up the lines |
| `make_pixels_table.py` | Makes up the pixels |
| `make_calibrated_table.py` | Makes up the calibrated pixels |
| `test_line_width_matches_lean.py` | Compares the pipeline with Lean |
| `test_pixels_match_lean.py` | Compares the notebook's SymPy equations and drawn pixels with Lean |
| `test_equation_register.py` | Checks that the notebook, its equations and the proofs name the same things |

Names and files follow the [conventions of Physlib](https://github.com/leanprover-community/physlib/tree/HEAD/docs/ContributionHandbook), the Lean library for physics.

## How to run it

Install Lean with `elan`. In this folder, run:

```bash
lake exe cache get    # get Mathlib, the math library (about 8 GB)
lake build            # check every proof
lake env lean AxiomCheck.lean
lake exe equation_table lines tables/lines.tsv tables/lines_by_lean.tsv
lake exe equation_table pixels tables/pixels.tsv tables/pixels_by_lean.tsv
lake exe equation_table calibrated tables/calibrated.tsv tables/calibrated_by_lean.tsv
```

The third command should list only `propext`, `Classical.choice` and `Quot.sound`, Lean's standard starting rules. `EquationTable.lean` describes the columns of the tables.
