import Lean.Data.Json
import MeasurementEquations.CameraPixel.Moments
import MeasurementEquations.EquivalentWidth.Calculation

/-!

# Tables of pixel values and equivalent widths

## i. Overview

A camera pixel value has a mean and a variance, and a spectral line has an equivalent width with an
error. This program calculates them for each row of a table.

```
lake exe equation_table pixels INPUT OUTPUT
lake exe equation_table calibrated INPUT OUTPUT
lake exe equation_table lines INPUT OUTPUT
```

Both files are plain text, tab separated, with one header line. Columns are found by name, so their
order does not matter. Numbers are written like `1`, `-2.5` or `1.5e-3`. Results have 17 significant
digits.

## ii. Key results

- `pixelRow` calculates one row of a pixel table.
- `calibratedRow` calculates one row of a calibrated pixel table.
- `lineRow` calculates one row of a spectral line table.
- `main` runs the program.

## iii. Table of contents

- A. Number format
- B. Table rows
- C. Pixel tables
- D. Spectral line tables
- E. Calibrated pixel tables
- F. The program

## iv. References

None.

-/

open Lean MeasurementEquations MeasurementEquations.Calculation

namespace MeasurementEquations.Table

/-!

## A. Number format

-/

/-- A `Float` written with 17 significant digits. -/
def formatFloat (x : Float) : String :=
  let bits := x.toBits.toNat
  let sign := if bits ≥ 2 ^ 63 then "-" else ""
  let exponent := bits / 2 ^ 52 % 2 ^ 11
  let fraction := bits % 2 ^ 52
  if exponent == 2047 then (if fraction == 0 then sign ++ "inf" else "nan")
  else
    let mantissa := if exponent == 0 then fraction else fraction + 2 ^ 52
    if mantissa == 0 then sign ++ "0"
    else
      -- x = mantissa * 2 ^ (binary - 1075) and 2 ^ -k = 5 ^ k / 10 ^ k, so the exact decimal form
      -- is the whole number `whole` with `places` digits after the point.
      let binary := max exponent 1
      let exact : Nat × Nat :=
        if binary ≥ 1075 then (mantissa * 2 ^ (binary - 1075), 0)
        else (mantissa * 5 ^ (1075 - binary), 1075 - binary)
      let whole := exact.1
      let places := exact.2
      let length := (toString whole).length
      let unit := 10 ^ (length - 17)
      let quotient := whole / unit
      let rest := whole % unit
      -- Round half to even. Rounding up can add a digit.
      let roundUp := 2 * rest > unit || (2 * rest == unit && quotient % 2 == 1)
      let digits := (toString (if roundUp then quotient + 1 else quotient)).toList
      let carried : Int := if digits.length > min length 17 then 1 else 0
      let tens : Int := (length : Int) - 1 - (places : Int) + carried
      let kept := (digits ++ List.replicate 17 '0').take 17
      sign ++ String.ofList (kept.take 1) ++ "." ++ String.ofList (kept.drop 1) ++ "e" ++ toString tens

/-!

## B. Table rows

-/

/-- A table row, each cell with its column name. -/
abbrev Row := List (String × String)

/-- The cell in column `column`. -/
def cell (row : Row) (column : String) : Except String String :=
  match row.lookup column with
  | some text => .ok text
  | none => .error s!"there is no column '{column}'"

/-- The number written in `text`. -/
def parseNumber (text : String) : Except String Float :=
  match Json.parse text with
  | .ok (.num value) => .ok value.toFloat
  | _ => .error s!"'{text}' is not a number"

/-- The number in column `column`. -/
def number (row : Row) (column : String) : Except String Float := do
  parseNumber (← cell row column)

/-- The comma-separated numbers in column `column`. -/
def numbers (row : Row) (column : String) : Except String (List Float) := do
  let text ← cell row column
  if text.isEmpty then pure [] else (text.splitOn ",").mapM parseNumber

/-!

## C. Pixel tables

A pixel table has one pixel and one exposure in each row.

* `name`, a label for the pixel
* `electrons`, the mean number of electrons collected, from star, sky and dark current together
* `read_noise`, the standard deviation of the read noise, in electrons
* `scintillation`, the standard deviation of the number of collected electrons caused by
  scintillation, in electrons and not as a fraction of `electrons`
* `gain`, in electrons per ADU
* `bias`, the offset added to every pixel, in ADU

The result has `name`, `mean` in ADU and `variance` in ADU squared. Both describe the pixel value
before it is rounded to whole ADU, in a pixel that is not saturated. When the noise spans several
ADU, rounding adds about 1/12 ADU squared to the variance.

-/

/-- The mean and variance of the pixel value for one row of a pixel table. -/
def pixelRow (row : Row) : Except String (List String) := do
  let electrons ← number row "electrons"
  let readNoise ← number row "read_noise"
  let scintillation ← number row "scintillation"
  let gain ← number row "gain"
  let bias ← number row "bias"
  pure [← cell row "name", formatFloat (pixelMean electrons gain bias),
    formatFloat (pixelVariance electrons readNoise scintillation gain)]

/-!

## D. Spectral line tables

A line table has one spectral line in each row. `correlation`, `wavelengths`, `light` and `sigma`
are lists with commas.

* `name`, a label for the line
* `center`, `window_half_width`, `band_inner` and `band_outer`, in the unit of the wavelengths
* `correlation` of the noise of samples 1, 2, ... apart, which may be empty
* `wavelengths`, increasing
* `light`, the flux of each sample
* `sigma`, the standard deviation of the noise of each sample

The result has `name`, `width`, `error`, `window_part`, `band_part`, `cross_part`, `window_samples`
and `band_samples`. `width` and `error` are in the unit of the wavelengths and the three parts of
the variance in its square. `error` is the square root of their sum.

`CalculationProofs.lean` proves the calculation of the width and the variance, apart from rounding.
The choice of samples is not proved.

* The line window holds the samples at most `window_half_width` from `center`.
* The continuum bands hold the samples farther than `band_inner` and at most `band_outer` from
  `center`.
* The width of a sample in the line window is half the distance between its neighbors. At either end
  it is the distance to the one neighbor.
* The place of a sample, for the noise correlation, is counted in median wavelength steps.
* The quadratic is fitted in `(wavelength - center) / band_outer`.

-/

/-- The differences between neighboring values. -/
def steps (values : List Float) : List Float := List.zipWith (· - ·) (values.drop 1) values

/-- The wavelength width of each sample, half the distance between its neighbors, and at either end
the distance to the one neighbor. -/
def sampleWidths (wavelengths : List Float) : List Float :=
  let gaps := steps wavelengths
  match gaps.head?, gaps.getLast? with
  | some first, some last =>
    first :: List.zipWith (fun before after => (before + after) / 2) gaps (gaps.drop 1) ++ [last]
  | _, _ => []

/-- The place of each sample in the spectrum, counted in median wavelength steps. -/
def places (wavelengths : List Float) : List Nat :=
  let gaps := steps wavelengths
  let sorted := (gaps.toArray.qsort (· < ·))
  let middle := sorted.size / 2
  let median := if sorted.size % 2 == 1 then sorted[middle]!
    else (sorted[middle - 1]! + sorted[middle]!) / 2
  let found := gaps.foldl (init := [0]) fun found gap =>
    (found.headD 0 + max (gap / median).round.toUInt64.toNat 1) :: found
  found.reverse

/-- The equivalent width of a spectral line and its error, for one row of a line table. -/
def lineRow (row : Row) : Except String (List String) := do
  let center ← number row "center"
  let halfWidth ← number row "window_half_width"
  let inner ← number row "band_inner"
  let outer ← number row "band_outer"
  let correlation ← numbers row "correlation"
  let wavelengths ← numbers row "wavelengths"
  let light ← numbers row "light"
  let sigma ← numbers row "sigma"
  let count := wavelengths.length
  if light.length != count || sigma.length != count then
    throw "wavelengths, light and sigma must be equally long"
  if count < 2 || (steps wavelengths).any (fun gap => !(gap > 0)) then
    throw "wavelengths must increase"
  if !(halfWidth > 0 && inner ≥ halfWidth && outer > inner) then
    throw "need 0 < window_half_width <= band_inner < band_outer"
  -- Each entry: (distance from the center, its sample).
  let entries : List (Float × Sample Float) :=
    (wavelengths.zip (light.zip (sigma.zip (places wavelengths)))).map
      fun (wavelength, brightness, noise, place) =>
        ((wavelength - center).abs,
          { offset := (wavelength - center) / outer, spacing := 0, light := brightness,
            sigma := noise, position := place })
  let onLine := entries.filter fun (distance, _) => distance ≤ halfWidth
  let beside := (entries.filter fun (distance, _) => distance > inner && distance ≤ outer).map (·.2)
  if onLine.length < 2 || beside.length < 3 then
    throw "need at least 2 samples on the line and 3 beside it"
  let onWavelengths := wavelengths.filter fun wavelength => (wavelength - center).abs ≤ halfWidth
  let window := List.zipWith (fun entry width => { entry.2 with spacing := width })
    onLine (sampleWidths onWavelengths)
  let result := lineResult beside window (neighborCovariance correlation)
  pure [← cell row "name", formatFloat result.width,
    formatFloat (Float.sqrt (result.window + result.band + result.cross)),
    formatFloat result.window, formatFloat result.band, formatFloat result.cross,
    toString window.length, toString beside.length]

/-!

## E. Calibrated pixel tables

A calibrated pixel table has one pixel and one set of master frames in each row.

* `name`, a label for the row
* `telescope_light`, the mean number of electrons the light would free with transmission 1
* `transmission`, the share of the light that reaches the pixel
* `dark_electrons`, the mean number of dark electrons
* `read_noise` and `scintillation`, standard deviations in electrons
* `gain`, in electrons per ADU
* `bias`, in ADU
* `master_dark`, the value subtracted, in ADU
* `flat`, the value divided by
* `master_dark_variance`, the variance of the master dark in ADU squared

The result has `name`, `mean` in ADU and `variance` in ADU squared, computed by
`MeasurementEquations.calibratedMean` and `MeasurementEquations.calibratedVariance`. The noise of
the flat is left out.

-/

/-- The mean and variance of the calibrated pixel value for one row of a calibrated pixel table. -/
def calibratedRow (row : Row) : Except String (List String) := do
  let light ← number row "telescope_light"
  let transmission ← number row "transmission"
  let dark ← number row "dark_electrons"
  let readNoise ← number row "read_noise"
  let scintillation ← number row "scintillation"
  let gain ← number row "gain"
  let bias ← number row "bias"
  let masterDark ← number row "master_dark"
  let flat ← number row "flat"
  let darkVariance ← number row "master_dark_variance"
  pure [← cell row "name",
    formatFloat (calibratedMean light transmission dark gain bias masterDark flat),
    formatFloat
      (calibratedVariance light transmission dark readNoise scintillation gain flat darkVariance)]

/-!

## F. The program

-/

/-- Writes one result row for each row of the table in `input`. -/
def convert (input output : String) (header : List String)
    (compute : Row → Except String (List String)) : IO UInt32 := do
  let lines := (← IO.FS.lines input).toList.filter fun line => !line.isEmpty
  let columns := (lines.headD "").splitOn "\t"
  let mut results := #["\t".intercalate header]
  let mut lineNumber := 1
  for line in lines.drop 1 do
    lineNumber := lineNumber + 1
    let cells := line.splitOn "\t"
    let result := if cells.length != columns.length then
      .error s!"{cells.length} cells, the header has {columns.length}"
    else compute (columns.zip cells)
    match result with
    | .ok values => results := results.push ("\t".intercalate values)
    | .error message =>
      IO.eprintln s!"{input}, row {lineNumber}: {message}"
      return 1
  IO.FS.writeFile output ("\n".intercalate results.toList ++ "\n")
  return 0

end MeasurementEquations.Table

open MeasurementEquations.Table in
/-- Runs `pixels`, `calibrated` or `lines` with an input and an output file. -/
def main (arguments : List String) : IO UInt32 := do
  match arguments with
  | ["pixels", input, output] => convert input output ["name", "mean", "variance"] pixelRow
  | ["calibrated", input, output] =>
    convert input output ["name", "mean", "variance"] calibratedRow
  | ["lines", input, output] =>
    convert input output ["name", "width", "error", "window_part", "band_part", "cross_part",
      "window_samples", "band_samples"] lineRow
  | _ =>
    IO.eprintln "use: lake exe equation_table pixels|calibrated|lines INPUT OUTPUT"
    return 2
