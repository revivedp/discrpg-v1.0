import atexit
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

CACHE_DIR = Path(os.getenv("DISC_MUSIC_CACHE_DIR", Path.cwd() / "cache"))
PYCACHE_DIR = Path(__file__).resolve().parent / "__pycache__"

def clean_cache():
    for d in (CACHE_DIR, PYCACHE_DIR):
        shutil.rmtree(d, ignore_errors=True)

def _start_processes():
    return [
        subprocess.Popen([sys.executable, "-m", "disc_music.app"]),
        subprocess.Popen([sys.executable, "-m", "disc_music.bot"]),
    ]

def _terminate_children(procs):
    for p in procs:
        if not p or p.poll() is not None:
            continue
        try:
            p.terminate()
            p.wait(timeout=5)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass

def main():
    clean_cache()
    atexit.register(clean_cache)

    procs = _start_processes()

    def handle_signal(signum, frame):
        _terminate_children(procs)
        clean_cache()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_signal)
    try:
        signal.signal(signal.SIGTERM, handle_signal)
    except Exception:
        pass

    try:
        for p in procs:
            p.wait()
    finally:
        _terminate_children(procs)
        clean_cache()

if __name__ == "__main__":
    main()