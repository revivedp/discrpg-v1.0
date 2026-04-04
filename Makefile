.PHONY: setup update run clean

setup:
	python scripts/bootstrap.py --no-update

update:
	python scripts/bootstrap.py

run:
	python scripts/bootstrap.py
	poetry run python -m disc_music.runner

clean:
	python -c "import shutil; shutil.rmtree('cache', ignore_errors=True)"
