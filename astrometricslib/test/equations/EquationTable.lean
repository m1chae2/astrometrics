import Lean.Data.Json
import MeasurementEquations.Calculate

/-!
# The equation table: numbers computed by Lean

```
lake exe equation_table pixels INPUT OUTPUT
lake exe equation_table lines INPUT OUTPUT
```

Both files are plain text, tab separated, with one header line.
Columns are found by name, so their order does not matter. Numbers are written like `1`, `-2.5` or
`1.5e-3`. Results have 17 significant digits, enough to read back the very same `Float`.

## pixels

One row per pixel.

* In: `name`, `electrons`, `read_noise`, `twinkling` (all in electrons), `gain` (electrons per
  step), `bias` (steps).
* Out: `name`, `mean` (steps), `variance` (steps squared).

These are computed by `MeasurementEquations.pixelMean` and `MeasurementEquations.pixelVariance` themselves.

## lines

One row per spectral line. `correlation`, `wavelengths`, `light` and `sigma` are lists with commas.

* In: `name`, `center`, `window_half_width`, `band_inner`, `band_outer` (all in the unit of the
  wavelengths), `correlation` (of samples 1, 2, ... apart; may be empty), `wavelengths`
  (increasing), `light`, `sigma` (the noise of each sample).
* Out: `name`, `width`, `error`, `window_part`, `band_part`, `cross_part`, `window_samples`,
  `band_samples`. `width` and `error` are in the unit of the wavelengths, the three parts in its
  square, and `error` is the square root of their sum.

These are computed by `MeasurementEquations.Calculate.lineResult`, proved equal (`CalculateProofs.lean`) to
the definitions of `EquivalentWidth.lean` over the real numbers. Rounding, the square root and the
choices below are not proved:

* on the line: samples at most `window_half_width` from `center`;
* beside the line: samples farther than `band_inner` and at most `band_outer` from `center`;
* the width of a sample on the line: half the distance between its two neighbors there, and the
  distance to its one neighbor at either end;
* the place of a sample, for the correlation: counted in median wavelength steps;
* the quadratic is fitted in `(wavelength - center) / band_outer`, which keeps the numbers small.
-/

open Lean MeasurementEquations MeasurementEquations.Calculate

namespace MeasurementEquations.Table

/-- A `Float` written with 17 significant digits, computed exactly from its bits. -/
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

/-- One row of a table: each column's name with its cell. -/
abbrev Row := List (String × String)

/-- The cell of a named column. -/
def cell (row : Row) (column : String) : Except String String :=
  match row.lookup column with
  | some text => .ok text
  | none => .error s!"there is no column '{column}'"

/-- Read one number. -/
def parseNumber (text : String) : Except String Float :=
  match Json.parse text with
  | .ok (.num value) => .ok value.toFloat
  | _ => .error s!"'{text}' is not a number"

/-- The number in a named column. -/
def number (row : Row) (column : String) : Except String Float := do
  parseNumber (← cell row column)

/-- The list of numbers in a named column, separated by commas. -/
def numbers (row : Row) (column : String) : Except String (List Float) := do
  let text ← cell row column
  if text.isEmpty then pure [] else (text.splitOn ",").mapM parseNumber

/-- The results for one pixel. -/
def pixelRow (row : Row) : Except String (List String) := do
  let electrons ← number row "electrons"
  let readNoise ← number row "read_noise"
  let twinkling ← number row "twinkling"
  let gain ← number row "gain"
  let bias ← number row "bias"
  pure [← cell row "name", formatFloat (pixelMean electrons gain bias),
    formatFloat (pixelVariance electrons readNoise twinkling gain)]

/-- The distance from each value to the next one. -/
def steps (values : List Float) : List Float := List.zipWith (· - ·) (values.drop 1) values

/-- The width of each sample: half the distance between its neighbors, one-sided at the ends. -/
def sampleWidths (wavelengths : List Float) : List Float :=
  let gaps := steps wavelengths
  match gaps.head?, gaps.getLast? with
  | some first, some last =>
    first :: List.zipWith (fun before after => (before + after) / 2) gaps (gaps.drop 1) ++ [last]
  | _, _ => []

/-- Each sample's place in the spectrum, counted in median wavelength steps. -/
def places (wavelengths : List Float) : List Nat :=
  let gaps := steps wavelengths
  let sorted := (gaps.toArray.qsort (· < ·))
  let middle := sorted.size / 2
  let median := if sorted.size % 2 == 1 then sorted[middle]!
    else (sorted[middle - 1]! + sorted[middle]!) / 2
  let found := gaps.foldl (init := [0]) fun found gap =>
    (found.headD 0 + max (gap / median).round.toUInt64.toNat 1) :: found
  found.reverse

/-- The results for one spectral line. -/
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

/-- Read a table, compute one output row per input row, and write the result. -/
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
/-- `pixels INPUT OUTPUT` or `lines INPUT OUTPUT`. -/
def main (arguments : List String) : IO UInt32 := do
  match arguments with
  | ["pixels", input, output] => convert input output ["name", "mean", "variance"] pixelRow
  | ["lines", input, output] =>
    convert input output ["name", "width", "error", "window_part", "band_part", "cross_part",
      "window_samples", "band_samples"] lineRow
  | _ =>
    IO.eprintln "use: lake exe equation_table pixels|lines INPUT OUTPUT"
    return 2
