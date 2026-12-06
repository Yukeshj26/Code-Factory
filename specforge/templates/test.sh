#!/bin/bash
# Harbor verifier entrypoint. Grading logic lives in grade.py (stdlib only).
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "${VERIFIER_LOG_DIR:-/logs/verifier}"
cd "${REPO_DIR:-/app}" || exit 1
python "$HERE/grade.py"
