#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
python scripts/bootstrap.py
poetry run python -m disc_music.runner
