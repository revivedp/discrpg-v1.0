@echo off
setlocal
cd /d %~dp0\..
python scripts\bootstrap.py
poetry run python -m disc_music.runner
endlocal
