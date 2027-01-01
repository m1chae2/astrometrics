# Stored catalog answers

Terms are defined in the [glossary](../../../../documentation/Glossary.md).

The check that runs the M 13 notebook has no network. These three tables hold what the app would have got from online star catalogs about the sky around M 13.

**These files are data with their own licenses. The project's GPL license does not cover them.** The top of each file gives its source, question, download date, license and the credit it asks for.

| File | What it holds | License |
| --- | --- | --- |
| `simbad.ecsv` | Objects from the SIMBAD database (CDS, Strasbourg) | [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/). This extract of SIMBAD is shared under the same license. |
| `gaia_dr3.ecsv` | Stars from Gaia Data Release 3 (ESA) | [CC BY-NC 3.0 IGO](https://creativecommons.org/licenses/by-nc/3.0/igo/). Not for commercial use. |
| `gaia_dr3_variability.ecsv` | Gaia's classes of variable stars | [CC BY-NC 3.0 IGO](https://creativecommons.org/licenses/by-nc/3.0/igo/). Not for commercial use. |

The variable star index of the AAVSO (VSX) is not stored, because it states no license. The check runs as the app does when that catalog does not answer.

`../load_catalog_answers.py` reads these files into the catalog store of a throwaway run. The wheel and the app packages leave this folder out. See the [third-party notices](../../../../THIRD_PARTY_NOTICES.md).
