import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

MIN_PYTHON = (3, 11)

def fail(msg):
    print(msg)
    raise SystemExit(1)

def run(cmd):
    subprocess.run(cmd, check=True)

def check_python():
    if sys.version_info < MIN_PYTHON:
        fail(f"Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ required. Found {sys.version_info.major}.{sys.version_info.minor}.")

def check_tool(name, hint):
    if shutil.which(name) is None:
        fail(f"Missing dependency: {name}. {hint}")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-install", action="store_true", help="Skip poetry install")
    parser.add_argument("--no-update", action="store_true", help="Skip poetry update")
    args = parser.parse_args()

    check_python()
    check_tool("poetry", "Install from https://python-poetry.org/docs/#installation")
    check_tool("ffmpeg", "Install FFmpeg and add it to PATH")

    if not args.no_install:
        run(["poetry", "install"])

    env_update = os.getenv("DISC_MUSIC_UPDATE", "1").strip().lower() not in ("0", "false", "no")
    if env_update and not args.no_update:
        run(["poetry", "update"])

    cache_dir = Path(os.getenv("DISC_MUSIC_CACHE_DIR", Path.cwd() / "cache"))
    cache_dir.mkdir(parents=True, exist_ok=True)

if __name__ == "__main__":
    main()
