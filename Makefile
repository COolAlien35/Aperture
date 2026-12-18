.PHONY: bootstrap test-unit check-compose

bootstrap:
	uv venv --allow-existing --python 3.11.15 .venv
	uv pip sync --python .venv/bin/python requirements-test.lock

PYTEST_ARGS := -q --import-mode=importlib tests test_gateway.py test_reconciliation.py

test-unit:
	.venv/bin/python -m pytest $(PYTEST_ARGS)

check-compose:
	docker compose config --quiet

PROMTOOL ?= promtool
.PHONY: test-alerts
test-alerts:
	$(PROMTOOL) check rules monitoring/alerts.yml
	$(PROMTOOL) test rules monitoring/alerts.test.yml

.PHONY: test-dashboards
test-dashboards:
	.venv/bin/python scripts/test_dashboard_queries.py "$(PROMTOOL)"

PYTHON_SERVICES := gateway consumer relay reconciliation
.PHONY: lint-python typecheck-python test-python-ci test-frontend
lint-python:
	.venv/bin/ruff check --no-cache --select E9,F $(PYTHON_SERVICES)
	.venv/bin/ruff check --no-cache --select E9,F63,F7,F82 integration scripts tests test_gateway.py test_reconciliation.py
	.venv/bin/ruff format --no-cache --check $(PYTHON_SERVICES)

typecheck-python:
	.venv/bin/mypy $(PYTHON_SERVICES)

test-python-ci: lint-python typecheck-python
	redis-server --version
	mkdir -p .reports
	.venv/bin/python -m coverage run --branch --source=gateway,consumer,relay,reconciliation -m pytest $(PYTEST_ARGS) --junitxml=.reports/junit.xml
	.venv/bin/python -m coverage xml -o .reports/coverage.xml
	.venv/bin/python -m coverage report --precision=2 --fail-under=80
	.venv/bin/python -m coverage report --precision=2 --include='gateway/budget/*,gateway/auth/*,gateway/middleware/*,consumer/handler.py' --fail-under=90

test-frontend:
	npm --prefix dashboard run lint
	npm --prefix dashboard run typecheck
	npm --prefix dashboard test
	npm --prefix dashboard run build

.PHONY: demo-up demo-down demo-url demo-smoke
demo-up:
	npm --prefix dashboard run build
	bash integration/demo.sh up

demo-down:
	bash integration/demo.sh down

demo-url:
	@bash integration/demo.sh url

demo-smoke:
	bash integration/demo.sh smoke

GITLEAKS ?= gitleaks
PIP_AUDIT ?= pip-audit
.PHONY: scan-secrets audit-python audit-frontend
scan-secrets:
	python3 scripts/verify_secret_scan.py "$(GITLEAKS)"
	"$(GITLEAKS)" git --config=.gitleaks.toml --redact=100 --ignore-gitleaks-allow --log-opts="--all" .

audit-python:
	"$(PIP_AUDIT)" --strict --no-deps --disable-pip --progress-spinner off -r requirements.lock
	"$(PIP_AUDIT)" --strict --no-deps --disable-pip --progress-spinner off -r requirements-test.lock

audit-frontend:
	npm --prefix dashboard audit --include=dev --audit-level=high

SBOM_PYTHON ?= python3
SBOM_DIR := .reports/sbom
.PHONY: sbom
sbom:
	mkdir -p $(SBOM_DIR)
	$(SBOM_PYTHON) -m cyclonedx_py requirements requirements.lock --sv 1.5 --output-reproducible -o $(SBOM_DIR)/runtime.cdx.json
	$(SBOM_PYTHON) -m cyclonedx_py requirements requirements-test.lock --sv 1.5 --output-reproducible -o $(SBOM_DIR)/test.cdx.json
	npm --prefix dashboard sbom --package-lock-only --include=dev --include=optional --sbom-format cyclonedx > $(SBOM_DIR)/dashboard.cdx.json
	$(SBOM_PYTHON) scripts/verify_sbom.py $(SBOM_DIR)
	cd $(SBOM_DIR) && shasum -a 256 runtime.cdx.json test.cdx.json dashboard.cdx.json > SHA256SUMS

.PHONY: test-staging-contract check-staging-settings
test-staging-contract:
	.venv/bin/python -m pytest -q tests/test_staging_contract.py tests/test_release_contract.py

check-staging-settings:
	.venv/bin/python -m scripts.check_staging

.PHONY: check-release-runs
check-release-runs:
	.venv/bin/python -m scripts.release_checks
