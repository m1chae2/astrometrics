---
name: documentation-style
description: House documentation conventions for the Astrometrics documentation. Use when writing, editing, restructuring, or reviewing any file under documentation/ to apply the repo's structure, tone, spelling and Markdown rules.
---

# Astrometrics Documentation Style

> **Source of truth.** The full conventions (sections, page kinds, spelling, terms, units, Markdown mechanics, and which test or linter enforces each rule) are in `.claude/skills/documentation-style/CONVENTIONS.md`. This skill summarizes them; when the two differ, the conventions page wins and this skill should be updated to match.

## Structure

The site has four sections: Introduction (which includes the Pipelines pages), Desktop user guide, Tutorials and API. Pipeline pages give semi-technical overviews of each pipeline (inputs, stages, outputs, quality checks, how to run it).

- Introduction pages explain concepts in plain language and use no code names. They describe what the system does and why.
- Using the app holds the installation guide, the tutorials and the user manual. Pair prose with examples.
- For developers holds the library quick start, the API reference and the parameter tables. The code and its docstrings are the reference.
- Tuned values and their status (`status`, `measured_on`) live in the code. Parameter tables are generated; never edit them by hand.

## Style

- Tone: neutral, formal and direct. No superfluous words, filler or marketing speak.
- Reading level: first-year college for library topics; high school for the desktop-app pages.
- Sentences do one job. Explain why before how.
- Define a term at first use and keep `documentation/Glossary.md` current.
- Describe current behavior only. No history narration.
- No bold for emphasis mid-sentence. Use italics at most.
- US spelling.
- Admonitions use MyST colon fences (`:::{note}`, `:::{warning}`), sparingly. Docstrings use Sphinx syntax (`.. warning::`).

## Verification before committing a doc change

- `.venv/bin/pytest astrometricslib/test/test_documentation_style.py astrometricslib/test/test_documentation_site.py -q`
- `build/documentation/lint_docs.sh` passes.
- Links and the `llms.txt` entries resolve.
