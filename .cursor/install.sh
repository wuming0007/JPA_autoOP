#!/usr/bin/env bash
# Idempotent setup for the JPA autoOP development environment.
# Installs the open-source Python scientific stack used by the notebooks.
# The proprietary quark-app / qulab libraries and the physical lab hardware
# they drive are only available on the lab intranet, so they are intentionally
# not installed here; everything that does not require hardware still works.
set -euo pipefail

cd "$(dirname "$0")/.."

# The default image ships Python 3.12 but not the venv module.
if ! python3 -c "import ensurepip" >/dev/null 2>&1; then
  sudo apt-get update -qq
  sudo apt-get install -y python3.12-venv
fi

python3 -m venv .venv
# shellcheck disable=SC1091
. .venv/bin/activate

python -m pip install --upgrade pip
pip install -r requirements.txt

echo "JPA autoOP environment ready. Activate with: source .venv/bin/activate"
