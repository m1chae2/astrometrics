# Documentation conventions

*Version 2.1 · 2026-12-20 · Status: current*

## Abstract

This file, kept with the `documentation-style` skill for AI assistants, is the reference for how the Astrometrics documentation is organized and written. The two style skills (`.claude/skills/documentation-style/` and `.claude/skills/code-documentation-style/`) summarize it and point back to it.

## 1. Where content lives

| Content | Home |
| --- | --- |
| The app and its stored data, in plain language | `documentation/introduction/` |
| Astronomy concepts, in plain language, with no code names | `documentation/basics/` |
| What each pipeline does and how it generally works | `documentation/pipelines/`, `documentation/observatory/` |
| Definitions of terms | `documentation/Glossary.md` |
| Installation, a first session, one page per view | `documentation/Installation.md`, `documentation/Getting_Started.md`, `documentation/user_interface/manual/` |
| Project tutorials | `documentation/tutorials/` |
| Using the libraries page with examples, generated reference | `documentation/api/` |
| Tuned values, their `status` and `measured_on` | The `TunedParameter` declarations in the code |
| What a folder of code is for, its parts, and why | `README.md` next to the code |

Rules:

- The code and its docstrings are the reference. A document does not repeat what the code states.
- Each `TunedParameter` records its `status` (Measured, Partly measured or Design estimate) and `measured_on`. Changing a value or its method updates those fields.
- Tuned values do not appear on the site.

### 1.1 The site's sections

The site has seven navigation groups: Introduction, Astronomy basics, Pipelines, Observatory, Desktop user guide, Tutorials and Python libraries. The reader is a person with a passing interest in astronomy, not an astronomer or a developer. Pages teach how to use the desktop app, how to use the Python libraries, and what each pipeline does and how it generally works. They do not describe the code: no module paths, internal names, configuration keys or tuning values. An installation step may name a setting the reader must edit. Pages carry no word limit. Scope and reading level keep them in bounds: a page says what each step does and why, in general, and tuning numbers, special cases and internals belong in docstrings. `lint_docs.sh` reports each page's word count and flags a pull request that grows a page by more than about 20%, as a prompt for a scope check. The root `index.rst` holds one captioned toctree per group.

A pipeline step can carry two kinds of box directly below it. A blue "Tools used" box (`:class: tip`) names the external functions and services the step calls, each linked to its official documentation. A green "In Python" box (`:class: python-call`) names the call of the Python libraries that runs or repeats that step, linked to its reference entry. Pipeline pages have no separate Python section, and pages carry no other cross-link boxes.

- Each page belongs to one section and appears in one toctree. A page reached only by links is marked `:orphan:`.
- A page has one name. Toctree entries are bare paths, so the navigation shows the page's own title.
- `llms.txt` lists each document with a one-line description. Keep it current.

## 2. Status

The three values of `status` are Measured, Partly measured and Design estimate. Use no others. They belong to the `TunedParameter` declarations in the code. A README states neither the value nor its status.

## 3. Voice and reading level

- Neutral, formal tone. No superfluous words.
- Reading level: high school for the site and for every README. READMEs use the same level of detail as the site, usually 150 to 400 words. Vale checks the Flesch-Kincaid grade of each page (about grade 10).
- Sentences do one job. Aim for 25 words; rewrite any sentence over 40.
- Active voice, with the module or pipeline as the subject.
- No first person.
- No history narration ("used to", "previously", "now uses"). State the current behavior and its reason.

## 4. Spelling

US spelling throughout: catalog, color, center, neighbor, behavior, gray, normalize, analyze, artifact, modeling, labeled. Code identifiers keep their own spelling and appear in code format.

## 5. Terms

| Use | For | Not |
| --- | --- | --- |
| frame | one camera exposure file | picture, sub-exposure, sub |
| light frame | a frame of the sky, when contrasting it with calibration frames | |
| image | a processed product such as a stack | |
| stack | the combined image of many frames | |
| spectrum trail | the star's spread-out spectrum in a slitless frame | streak (for spectra) |
| streak | a line drawn by a satellite, meteor or fast mover | trail (for these) |
| quality check | a pass or fail test that a pipeline runs on its own result | gate, checkpoint, tier |
| flag | a soft warning string | |
| session | one run of a program, such as a first session with the app or an imaging session | frames of one target |
| observation | one target, planned and photographed in one night | session (for one target's frames) |
| observation package | the ordered list of observations for one night (the app's Observation Manager term) | observing session, night plan |
| plate solution | the mapping from pixel positions to sky positions; WCS may follow in parentheses once | sky solution, sky map |
| point source | a star-like dot in an image | dot |
| night | the time from noon to noon, also for "the frames of one night" | session (for one target's frames) |
| pixel scale | arcseconds per pixel | plate scale (as a synonym) |
| FWHM | full width at half maximum, defined once per document | |
| grating | the transmission grating, written Star Analyzer 200 as the app shows it | grism, Star Analyser |
| user interface label | plain text in the exact spelling of the app, no bold or quotes | |

## 6. Mechanics

### 6.1 Units and numbers

| Quantity | Write | Not |
| --- | --- | --- |
| Wavelength | `4861 Å` | `4861 A` |
| Percent | `5%` | `5 %`, `5 percent` |
| Angle on the sky | `3 arcsec`, `2 arcmin`, `20°` | `3"`, `20 deg` |
| Standard deviations | `5σ` after a number | `5 sigma`, `5-sigma` |
| Time | `30 s`, `4 h`, `2 min` | `30s` |
| Thousands | `50,000` for 10,000 and above, except inside code | |
| Ranges | `5 to 13` | `5–13` |

### 6.2 Headings and paragraphs

- Sentence case in headings, with `&` written as "and". A page title is short, because it is also its name in the navigation.
- One line per paragraph; no hard wrapping.
- A lead-in is `**Label.**` followed by the text. Bold is for lead-ins only.
- Italics mark a term where it is defined.
- **Opening and summary.** Every page and notebook, except the home page, the Glossary and the generated reference, states what the reader will learn and ends with a recap. The opening paragraph ends with one sentence that names the topics in page order, in the form "This page explains A, B and C." ("This notebook shows ..." in a notebook). A `## Summary` section comes directly before `## Sections`. It holds two to five one-sentence bullets that restate the main points of the page and add no new facts.

### 6.3 Tables

Separator row `| --- |`.

### 6.4 Links

Relative links with anchors to other documents and sections, not quoted section names or bare paths.

### 6.5 Textbook references

A general fact, one that the software does not decide, agrees with a free OpenStax textbook:

- A general astronomy fact agrees with *Astronomy 2e*.
- A general statistics fact agrees with *Introductory Statistics 2e*, a college textbook that gives readers more detail than our pages do. Examples are error bars, the normal distribution, p-values, chi-square, regression and outliers.
- How a method is checked agrees with *Principles of Data Science*. Examples are validation, classification and time series.
- A physics fact agrees with *University Physics Volume 3*. Examples are diffraction gratings, the Doppler effect for light, and atomic and molecular spectra.
- Python basics on notebook and tutorial pages point to *Introduction to Python Programming*.

Each step of a pipeline's `## Process` list ends with a plain "Learn more:" sentence (not a box) that links a section teaching the idea the step rests on. Link only where a section genuinely teaches the idea, and check the section's content first. A step with no fitting section has no link, and the pull request lists those steps. The step's "Tools used" box links the function's own documentation, so the two together cover why and how.

A topic ends with a line that points the reader to the section that teaches it, for example:

> Learn more: [*Astronomy 2e*, 17.1 The Brightness of Stars](https://openstax.org/books/astronomy-2e/pages/17-1-the-brightness-of-stars).

The link text names the book, then gives the section number and title exactly, so a reader can also find the section in a printed or downloaded copy. These files in `build/documentation/` list the sections: `astronomy2e_sections.tsv`, `introductory_statistics_2e_sections.tsv`, `principles_of_data_science_sections.tsv`, `university_physics_volume_3_sections.tsv` and `introduction_to_python_programming_sections.tsv`. A fact about what the software does is checked in the code, not in a book. Text and figures from a book are not copied without the attribution that its CC BY 4.0 license requires.

### 6.6 The glossary line

Near the top of every README:

> Terms are defined in the [glossary](<relative path>/documentation/Glossary.md).

## 7. Diagrams

Six diagrams exist: the system overview on `introduction/overview.md` and one on each pipeline page (stacking, astrometry, photometry, spectroscopy, asteroid detection). Another page gets one only when it clearly needs one. A diagram replaces words, so the step text does not repeat the links between steps that the diagram shows. Engineering diagrams belong in issues, not on the site.

**Files.** A diagram is a hand-kept SVG text file in `documentation/_static/diagrams/`, shown with a `figure` directive that has alt text and a one-line caption. `diagram_template.svg`, next to this file, holds the classes and boxes to copy.

**Placement.** The diagram sits at the top of its page, directly after the opening paragraph and before the first section (for a pipeline page, before `## Process`). The opening paragraph stays first, because it says what the page teaches.

**Steps.** A pipeline diagram has one row or column of steps, the inputs on one side and the results on the other. Mark each step as `<g class="step" data-step="3" data-name="Calibrate the light frames">`.

- Every step number and name matches a step of the page's `## Process` list, in the same order.
- Branches by kind of object are side-by-side boxes under one step number, lettered `3a`, `3b`. On the page each branch opens with a bold lead-in inside its step, for example **3a. Extended object.**
- Show steps, their branches, inputs, set-asides and where results are stored, and nothing else.
- A set-aside is a dashed outlet box from the step that drops the items.
- An upstream pipeline is a heavy dashed "another pipeline" box, `<g class="pipeline" data-page="astrometry">`. The overview draws each link between pipelines as `<g class="flow" data-from="stacking" data-to="astrometry">`, and the two must agree.

**Three kinds of data**, drawn the same way on every diagram:

| Kind | Color | Examples |
| --- | --- | --- |
| Measured data | Orange | Frames, stacks, star records, camera responses |
| Reference data | Teal | Spectra of known star types, the spectrum of Vega |
| Catalog data | Slate | SIMBAD and Gaia; arrows from it are dashed "check only" arrows |

The star record is drawn with its three parts: Measured, Quality (checks and catalog comparisons) and Catalog values. Purple marks "Pipeline steps" on pipeline diagrams. A diagram has a transparent background; `custom.css` inverts its colors in dark mode, so draw it in light colors.

**Wording.** Reader words, no code names (no function, module or class names, underscores or parentheses). A box says what a thing is or what a step produces. It carries no side comment about how the thing is used and says nothing about what it leaves out. Tools appear in italics inside the steps that use them; only the overview has a tools row.

**Planning.** An issue whose change moves boxes puts a before and after diagram in its `## Analysis and Plan`, where engineering wording is allowed. The pull request updates the diagram on the site.

## 8. File names

- Guides: `Title_Case.md`.
- Collections (how-to guides, introduction pages): `snake_case.md`.
- Tutorials: `NN_snake_case.ipynb`.

## 9. What enforces these rules

| Rule | Enforced by |
| --- | --- |
| Section structure, one place and one name per page; links in `llms.txt` resolve; textbook links name a real section; every pipeline page shows its diagram before its first section, every SVG is used and renders, diagram labels match the page, diagram text has no code names | `astrometricslib/test/test_documentation_site.py` |
| README layout, glossary line, relative links and anchors, matching `.claude` and `.agent` skill copies | `astrometricslib/test/test_documentation_style.py` |
| Spelling, terms, units, voice, reading level | Vale (`.vale.ini`, `build/documentation/vale/`) |
| Markdown mechanics | markdownlint (`.markdownlint-cli2.jsonc`) |
| Docs site builds with no warnings | `build/linux/build_docs.sh` (`sphinx-build -W`) |

`build/documentation/lint_docs.sh` runs both linters locally and reports page growth.
