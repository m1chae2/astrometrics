---
name: code-documentation-style
description: House style for prose documentation everywhere in this repo except under documentation/ (which has its own documentation-style skill). Covers README.md files and other Markdown write-ups that explain what a module, pipeline, or tool does. Use when writing, editing, restructuring, or reviewing any such file — including updating one incidentally while touching its code.
---

# Repo Documentation Style

> **Source of truth.** The full conventions (where content lives, status values, document layouts, US spelling, terms, units, Markdown mechanics, and which test or linter enforces each rule) are in `.claude/skills/documentation-style/CONVENTIONS.md`. This skill summarizes them; when the two differ, the conventions page wins and this skill should be updated to match.

Conventions for prose documentation outside `documentation/` — mainly `README.md` files under
`astrometricslib/`, `wayfindinglib/`, `backend/`, `ui/`, and similar code-adjacent write-ups that
explain what a module or pipeline does. Update the relevant README whenever you touch the code it
describes, even if that wasn't the primary task.

**Out of scope**: anything under `documentation/` follows `documentation-style` instead — it
targets a hobbyist reading level with its own citation/numbering/admonition rules, which stay as
they are. Also out of scope: docstrings and inline code comments follow the project's existing
per-language conventions (LSST-style Python docstrings, TypeScript JSDoc) and the docstring
requirement and reading levels in CLAUDE.md.

## Tone

- Strictly neutral and direct. No marketing language, no hedging, no rhetorical questions used as
  scene-setting.
- No anecdotes. Don't narrate development history ("an earlier version did X", "this used to be a
  toss-up", "on 2026-09-24 we found..."). If a past state is relevant context, state the current
  behavior and its rationale — not the story of how it changed. Provenance facts (a source URL, a
  download date, a file count) are fine as plain facts; frame them as facts, not as a story.
- Don't editorialize about how good, elegant, or clever a design is. Describe what it does.

## Active voice

Write with the module, pipeline, or script as the subject doing the action, not as the passive
recipient of one.

- Prefer: "The pipeline drops frames that fail this check."
- Avoid: "Frames that fail this check are dropped."

Passive voice is acceptable only when the actor is genuinely unknown or irrelevant to the point
being made (rare in this codebase, since almost everything here has a clear actor: a pipeline
stage, a script, a class).

## Reading level and detail

A README uses the same style and level of detail as the documentation site, in every folder: high
school reading level, short plain sentences, and what each part does and why, in general terms.
Read `documentation/pipelines/stacking.md` as a model. Docstrings and inline comments keep the
reading levels that CLAUDE.md gives.

- Define a term in a few words the first time it appears.
- Usually 150 to 400 words, and never over 600 without a good reason.
- Leave out exact limits, tuning values, configuration keys, function and class names, edge cases,
  dates and issue numbers. They belong in the code, its docstrings and the issues.
- Link to the user manual instead of describing a screen again.

## Structure

1. One short paragraph: what the folder is for and why it exists.
2. The steps or parts, in order, in general terms.
3. A table with one plain line for each file or subfolder.
4. Links to the documentation page that explains the topic, and to neighboring READMEs.

A folder of scripts also keeps the commands, and when to use each. A rule or reason that a developer
must know when changing the code (a safety rule, a surprising requirement) goes in a comment or
docstring next to that code, not only in the README.

## Tuned values

A README describes the method. The code holds the values.

- A README does not state tuned values. Each value, its `status` and `measured_on` are in its `TunedParameter`.
- READMEs that describe shipped data files (`data/` folders) may give sources, licenses and download dates.

## Verification checklist before committing a doc change

- No sentence narrates "before/after" development history as a story; current-state rationale
  replaces it where the history mattered.
- Every passive-voice sentence in the main prose has been checked for a natural active rewrite;
  only genuinely actor-less statements stay passive.
- A reader with a passing interest in astronomy could read it without stopping on an undefined term.
- It holds no function name, limit, configuration key or date, and is usually under 400 words.
- A rule or reason a developer needs is in a comment or docstring next to the code.
- The glossary line is near the top.
- The documentation tests pass:
  `.venv/bin/pytest astrometricslib/test/test_documentation_style.py -q`
