---
name: documentation-style
description: House documentation conventions for the Astrometrics documentation. Use when writing, editing, restructuring, or reviewing any file under documentation/ to apply the repo's structure, tone, spelling and Markdown rules.
---

# Astrometrics Documentation Style

> **Source of truth.** The full conventions (sections, page kinds, spelling, terms, units, Markdown mechanics, and which test or linter enforces each rule) are in `.claude/skills/documentation-style/CONVENTIONS.md`. This skill summarizes them; when the two differ, the conventions page wins and this skill should be updated to match.

## Structure

The site has seven navigation groups: Introduction, Astronomy basics, Pipelines, Observatory, Desktop user guide, Tutorials and Python libraries. The reader is a person with a passing interest in astronomy, not an astronomer or a developer. Pages teach how to use the desktop app, how to use the Python libraries, and what each pipeline does and how it generally works. They do not describe the code: no module paths, internal names, configuration keys or tuning values. Pages have no word limit; keep to the scope line: what each step does and why, in general, with tuning numbers and internals left to docstrings. Diagram rules are in CONVENTIONS.md section 7.

- Introduction and Astronomy basics pages explain concepts in plain language and use no code names.
- Pipeline pages explain what a pipeline produces and its general steps, in order.
- The Desktop user guide holds installation, a first session and one manual page per view. Tutorials follow one project from start to finish.
- The Python libraries section shows the public entry points with short examples. The code and its docstrings are the reference.
- Tuned values and their status (`status`, `measured_on`) live in the code, not on the site.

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
