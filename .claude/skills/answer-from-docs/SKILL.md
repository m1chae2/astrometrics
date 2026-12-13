---
name: answer-from-docs
description: Answer questions about how, why or where the Astrometrics software does something by reading the documentation first and the code second. Use for any question about a pipeline, method, tuned value, design choice, app view or observatory behavior, and before explaining or changing code you have not read yet.
---

# Answer from the docs first

The documents say what the software is meant to do and why. The code says what it does now. Read the documents to orient, read the code to confirm, and report any place where they disagree.

## Steps

1. **Find the topic.** Start with the introduction pages in `documentation/introduction/` or `llms.txt` at the repository root, which lists each document with its topic. Look up unfamiliar terms in `documentation/Glossary.md`.
2. **Read the right kind of document.**
   - *Concepts and why*: the introduction page.
   - *How a stage runs, step by step*: the pipeline README next to the code.
   - *How to use the app*: the user manual or the Planning, control and night review page.
3. **Confirm in the code.** Open the module and check the claim you plan to repeat: the function exists, the value matches, the steps run in that order. Tuned values, their `status` and `measured_on` are on the `TunedParameter` declarations.
4. **Answer with sources.** Cite the document and the code path (`file.py:line`). Say which parts you confirmed in the code.
5. **Report disagreements.** When a document and the code differ, the code is the current behavior. Name both places and offer to fix the document (or the code, if the document states the intended design).

## When the docs say nothing

Say that the documents do not cover the topic and answer from the code. Suggest where the missing text belongs under `.claude/skills/documentation-style/CONVENTIONS.md`, Section 1.
