#!/bin/bash
# Oracle: apply the reference implementation to the repository.
set -euo pipefail
SOL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${REPO_DIR:-/app}"
git apply "$SOL_DIR/solution.patch"
