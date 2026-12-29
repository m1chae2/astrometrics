#!/bin/bash
# scripts/generate-types.sh
#
# Generates the TypeScript types of the backend's calls and events. The phone
# app's Kotlin types come from build/codegen/generate_kotlin.py <file>.

# Ensure we're in the project root
cd "$(dirname "$0")/../.."

# Set PYTHONPATH to include the project root so backend modules can be imported
export PYTHONPATH=.

# Run the generator script using the virtual environment's python
./.venv/bin/python build/codegen/generate_types.py
