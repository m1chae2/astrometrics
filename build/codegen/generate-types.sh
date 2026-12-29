#!/bin/bash
# scripts/generate-types.sh
#
# Generates the types of the backend's calls and events: TypeScript for the
# desktop app and Kotlin for the phone app.

# Ensure we're in the project root
cd "$(dirname "$0")/../.."

# Set PYTHONPATH to include the project root so backend modules can be imported
export PYTHONPATH=.

# Run the generator scripts using the virtual environment's python
set -e
./.venv/bin/python build/codegen/generate_types.py
./.venv/bin/python build/codegen/generate_kotlin.py
