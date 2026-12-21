# Common tasks. Everything runs through uv, so no manual virtualenv is needed.
.PHONY: install lint test cov simulate demo serve web web-test e2e lab lab-quick dist clean

install:
	uv sync

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

test:
	uv run pytest

cov:
	uv run pytest --cov=diagnose/engine --cov=diagnose/probes/parsers --cov-report=term --cov-fail-under=90

simulate:
	uv run diagnose simulate --cases 10000 --seed 42

demo:
	uv run diagnose run --demo hotel_wifi

serve: web
	uv run diagnose serve

web:
	cd web && npm ci && npm run build

web-test:
	cd web && npm ci && npm test

e2e: web
	cd web && npx playwright test

# The Fault Lab needs root on Linux (network namespaces). See lab/README.md.
lab:
	sudo env "PATH=$(PATH)" uv run python lab/run_lab.py --repeats 3

lab-quick:
	sudo env "PATH=$(PATH)" uv run python lab/run_lab.py --repeats 1

# A wheel with the web UI inside: `pipx install dist/diagnose_net-*.whl`
dist: web
	rm -rf diagnose/web_dist && cp -r web/dist diagnose/web_dist
	uv build --wheel
	rm -rf diagnose/web_dist

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov dist build web/dist diagnose/web_dist lab/out
