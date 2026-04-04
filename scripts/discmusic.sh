#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
export POETRY_CACHE_DIR="$PWD/.cache/poetry"
export VIRTUALENV_CACHE_DIR="$PWD/.cache/virtualenv"
export POETRY_VIRTUALENVS_IN_PROJECT="true"
python scripts/bootstrap.py
poetry run python -m disc_music.runner
