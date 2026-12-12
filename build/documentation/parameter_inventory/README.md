# Parameter inventory

This folder keeps the lists behind two rules about the numbers in `astrometricslib/` and
`wayfindinglib/`.

Every tuned value is a `TunedParameter` declaration (public module `astrometricslib.parameters`).
The declaration holds its role, source, equipment, kind, pending status, evidence status and register entry. A plain
numeric constant or config default is what is left, and each one is on exactly one of two lists.
`astrometricslib/test/test_parameter_inventory.py` fails when a plain numeric value is on neither
list, when a row names a value that is gone, and when a value is on both lists or twice.

## The lists

- `not_tuning.csv` (`file,name,reason`): values that are not tuning, such as units, physical
  constants, timeouts, caps and plumbing. Each row has a reason.
- `tuning_not_registered.csv` (the backlog): tuning values that are not declared yet because a
  `TunedParameter` default cannot hold them (dict or nested-tuple values). The `draft_*` columns hold
  a first-pass role, source and equipment in the declaration's words; `related_entry` names the
  register entry that may cover the value (the entry IDs are kept in the code as data); `note` says why it is not declared. The backlog only
  shrinks.

A row is keyed by `file` and `name`. A class constant is `Class.NAME`; a config key is
`[Section] key`; a number default of a function argument is `Class.method.argument` (or
`function.argument`; a nested function is named after its enclosing functions).

The scanner finds three kinds of candidate: module-level and class-level UPPER_CASE number
constants, config reads with a number fallback, and argument defaults that are an int or float
literal (a leading minus is allowed; `True`, `False` and `None` are skipped). An argument default
hides a tuned value in a signature, so it is listed too. Put it on `not_tuning.csv` when it means
"first", "all" or "none", is a page size or timeout, or is a value the caller always passes. Put it
on `tuning_not_registered.csv` when it decides a result, even when it repeats a declared value,
because the copy can drift.

## Adding a constant

1. If it is tuning, declare it as a `TunedParameter`.
2. If it is not tuning, add a row to `not_tuning.csv` with the reason.
3. If it is tuning but cannot be declared yet, add a row to `tuning_not_registered.csv` with a note.
   Delete the row when you declare the value.

## Running the report

```bash
.venv/bin/python build/documentation/parameter_inventory.py --report
```

The report prints the counts and any unlisted name, and exits with 1 when one is unlisted.

## Reading the parameters

The developer page `documentation/developers/parameters.md` lists every declared parameter. The
Sphinx extension `build/documentation/parameter_tables.py` writes it at build time.
