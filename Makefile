.PHONY: install seed stdio remote test lint docker

install:
	python -m pip install -r requirements.txt

seed:
	python scripts/seed.py --reset

stdio:
	python -m meridian.cli --transport stdio

remote:
	python -m meridian.cli --transport remote

test:
	python -m pytest -v

lint:
	ruff check src tests scripts

docker:
	docker build -f deploy/Dockerfile -t meridian-ops .
