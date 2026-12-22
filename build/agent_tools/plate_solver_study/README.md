# Plate solver study

A plate solver finds where in the sky a frame points. These scripts compare two of them, solve-field and Siril, on the same frames, and judge both against the star positions of the Gaia catalog. The app uses Siril alone, and this study is the evidence for that choice. The scripts are not part of the app.

Terms are defined in the [glossary](../../../documentation/Glossary.md).

The app no longer holds the code that ran solve-field. To run the study again, check out commit `62906cee`, the last one that has it.

## Steps

| Script | Purpose |
| --- | --- |
| `prep_frames.py` | Copies the sample frames and removes their old solutions |
| `run_solvers.py` | Runs each solver with a good starting position, a wrong one and none |
| `judge.py` | Measures each solution against Gaia |
| `centering_timing.py` | Times ten solves in a row, as centering needs them |
| `extras.py` | Tries Siril with a wrong focal length, other search settings and a repeat |
| `summarize.py` | Joins the results into one table |
| `corner_check.py` | Optional. Compares the center and the edge of a frame |
| `study_common.py` | Holds the folders and safety checks that the scripts share |

## Running it

The study needs solve-field with its index files, the Flatpak version of Siril with its star catalog, and the app's star cache.

```bash
cd build/agent_tools/plate_solver_study
STUDY=<a folder outside the library>
../../../.venv/bin/python prep_frames.py --library <library folder> --study "$STUDY"
../../../.venv/bin/python run_solvers.py --study "$STUDY" solve-field
../../../.venv/bin/python run_solvers.py --study "$STUDY" siril --siril-settings-source <Siril settings file>
../../../.venv/bin/python judge.py --study "$STUDY" --gaia-cache <catalog_cache.db>
../../../.venv/bin/python centering_timing.py --study "$STUDY"
../../../.venv/bin/python extras.py --study "$STUDY"
../../../.venv/bin/python summarize.py --study "$STUDY"
```

solve-field is slow with a wrong starting position. To save time, name a few frames and the modes to run: `run_solvers.py --study "$STUDY" solve-field <ids> --modes wrong5`.

The scripts write only to the study folder and refuse a folder inside a library. Siril works with a private copy of its settings, because it would otherwise save each solved focal length as your default. The results go to `<study>/out/`; `results.csv` holds the table.

Related pages: [Astrometry](../../../documentation/pipelines/astrometry.md) and [Agent tools](../README.md).
