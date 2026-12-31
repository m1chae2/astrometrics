---
paths:
  - "documentation/**"
  - "**/README.md"
  - "llms.txt"
---

# Documentation

- Under `documentation/`, follow the `documentation-style` skill. Everywhere else, follow `code-documentation-style`. Update a README when you change the code it describes.
- The reader has a passing interest in astronomy. Pages teach the desktop app, the Python libraries, and what each pipeline does and why, in general. They name no modules, internal names, configuration keys or tuned values. The code and its docstrings are the reference.
- The site has seven groups: Introduction, Astronomy basics, Pipelines, Observatory, Desktop user guide, Tutorials and Python libraries.
- A README usually has 150 to 400 words.
- When you add, move or rename a page, update `llms.txt`. When boxes move, update the diagram in `documentation/_static/diagrams/`.
- Check with `build/documentation/lint_docs.sh`. Build with `build/linux/build_docs.sh`.
