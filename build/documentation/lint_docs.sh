#!/usr/bin/env bash
# ==============================================================================
# Purpose: Lint the library documentation for style and Markdown mechanics.
#
# Runs Vale (prose: spelling, terms, units, status labels, voice) and
# markdownlint-cli2 (Markdown mechanics) over the files listed in
# build/documentation/.markdownlint-cli2.jsonc and the same set for Vale. The rules are explained
# in .claude/skills/documentation-style/CONVENTIONS.md. Vale also checks the
# reading level of each documentation page (Flesch-Kincaid grade, about 10).
# The script then reports each documentation page's word count and warns about a
# page that grew by more than 20% against the base branch (a prompt for a scope
# check, never a failure).
#
# Usage: build/documentation/lint_docs.sh [--fix]
#   --fix   let markdownlint repair what it can (list markers, blank lines).
#
# Needs: vale (in the dev group, installed by build/linux/setup_venv.sh) and npx (Node.js).
# CI installs both.
# ==============================================================================
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${REPO_ROOT}"

VALE="${VALE:-$(command -v vale || echo "${REPO_ROOT}/.venv/bin/vale")}"
MARKDOWNLINT="${MARKDOWNLINT:-npx --yes markdownlint-cli2@0.23.3}"
SETTINGS="${REPO_ROOT}/build/documentation"

# Every Markdown page of the site, so a new folder is linted without a list
# to update. The generated parameter table is left out, as in markdownlint.
mapfile -t FILES < <(git ls-files \
    'astrometricslib/**/README.md' \
    ':(glob)documentation/**/*.md' \
    ':(exclude)documentation/api/parameters.md')

status=0
echo "== markdownlint =="
if [[ "${1:-}" == "--fix" ]]; then
    ${MARKDOWNLINT} --config "${SETTINGS}/.markdownlint-cli2.jsonc" --fix || status=1
else
    ${MARKDOWNLINT} --config "${SETTINGS}/.markdownlint-cli2.jsonc" || status=1
fi

echo "== vale =="
if [[ -x "${VALE}" ]]; then
    "${VALE}" --config "${SETTINGS}/.vale.ini" --no-wrap "${FILES[@]}" || status=1
else
    echo "vale not found; run ./build/linux/setup_venv.sh (vale is in the dev group)" >&2
    status=1
fi
# Word-count report. The base is the merge base with BASE_REF (default origin/main).
echo "== page word counts (documentation/) =="
BASE_REF="${BASE_REF:-origin/main}"
BASE="$(git merge-base HEAD "${BASE_REF}" 2>/dev/null || true)"
for page in $(git ls-files ':(glob)documentation/**/*.md' ':(exclude)documentation/api/parameters.md'); do
    now=$(wc -w < "${page}")
    before=0
    if [[ -n "${BASE}" ]]; then
        before=$(git show "${BASE}:${page}" 2>/dev/null | wc -w || true)
    fi
    note=""
    if (( before > 0 && now * 100 > before * 120 )); then
        note="  <- grew by more than 20% (was ${before}); check the scope"
    fi
    printf '%6d  %s%s\n' "${now}" "${page}" "${note}"
done | sort -rn | head -"${WORD_REPORT_ROWS:-12}"
exit "${status}"
