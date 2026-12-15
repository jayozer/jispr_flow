#!/bin/bash
# Finder starts .command files with a minimal PATH and an arbitrary working directory.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.lmstudio/bin:$PATH"
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV UV_PROJECT_ENVIRONMENT
if [[ "$#" -gt 1 || ( "$#" -eq 1 && "$1" != --dry-run ) ]]; then
  echo "Usage: Install JiSpr.command [--dry-run]" >&2
  exit 2
fi
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo "JiSpr requires an Apple Silicon Mac running natively." >&2
  exit 1
fi
if ! command -v uv >/dev/null || ! command -v xcodegen >/dev/null || ! xcodebuild -version >/dev/null 2>&1; then
  echo "Install full Xcode, uv and XcodeGen first. See the JiSpr README." >&2
  exit 1
fi
if [[ "${1:-}" == --dry-run ]]; then
  exec /usr/bin/python3 -IBu script/install_local.py --dry-run
fi
echo "Preparing JiSpr from this checkout…"
# Keep the project's .venv intact and exclude unrelated development packages.
exec uv run --isolated --locked --all-extras --no-dev --managed-python --python 3.12 \
  -- python -IBu script/install_local.py
