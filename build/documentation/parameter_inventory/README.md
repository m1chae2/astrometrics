# Parameter inventory

A *tuned value* is a number that decides a result, such as a detection limit. Each tuned value in the two libraries is declared in one form, which says where the number came from and how well it is supported. This folder lists the other numbers in the code, so that no tuned value can hide among them. A test fails when a number is on neither list, is on both, or is listed but gone from the code.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

## The lists

| File | Purpose |
| --- | --- |
| `not_tuning.csv` | Numbers that are not tuned values, such as units, physical constants and time limits. Each row has a reason |
| `tuning_not_registered.csv` | Tuned values that cannot be declared yet, each with a note that says why. This list should only get shorter |

A row names the file and the number: a constant, a setting, or the default of a function argument.

## Adding a number

1. If it decides a result, declare it as a `TunedParameter`.
2. If it does not, add a row with a reason to `not_tuning.csv`.
3. If it decides a result but cannot be declared yet, add a row with a note to `tuning_not_registered.csv`. Delete the row once the number is declared.

A copy of a declared value also belongs on the second list, because the two can drift apart.

## Checking

```bash
.venv/bin/python build/documentation/parameter_inventory.py --report
```

The report counts the numbers and names each unlisted one.

## Related pages

- [Library reference](../../../documentation/api/astrometricslib.rst)
