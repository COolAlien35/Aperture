.PHONY: bootstrap test-unit check-compose

bootstrap:
	uv venv --allow-existing --python 3.11.15 .venv
	uv pip sync --python .venv/bin/python requirements-test.lock

test-unit:
	.venv/bin/python -m pytest -q --import-mode=importlib tests test_gateway.py test_reconciliation.py

check-compose:
	docker compose config --quiet
