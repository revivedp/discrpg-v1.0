$ErrorActionPreference = "Stop"

Set-Location (Split-Path $PSScriptRoot -Parent)
python scripts\bootstrap.py
poetry run python -m disc_music.runner
