$ErrorActionPreference = "Stop"

Set-Location (Split-Path $PSScriptRoot -Parent)
$env:POETRY_CACHE_DIR = (Join-Path $PWD ".cache\poetry")
$env:VIRTUALENV_CACHE_DIR = (Join-Path $PWD ".cache\virtualenv")
$env:POETRY_VIRTUALENVS_IN_PROJECT = "true"
python scripts\bootstrap.py
poetry run python -m disc_music.runner
