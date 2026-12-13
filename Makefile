.PHONY: test test-e2e lint format

test:
	python -m pytest -q

test-e2e:
	python -m pytest -q tests/integration/test_e2e.py tests/unit/test_pipeline_units.py

lint:
	ruff check .
	ruff format --check .

format:
	ruff format .
	ruff check --fix .
