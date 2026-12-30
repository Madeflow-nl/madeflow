.PHONY: help check hooks migrate runserver test-cov test-isolation docker-test-pg \
	install bakkerij demo demo-weg up down logs backup i18n-extract security

help:
	@echo "Available commands:"
	@echo ""
	@echo "  Eigen installatie (docker-compose.yml, docs/features/zelf-installeren.md):"
	@echo "    make install     - Maak .env met eigen sleutels (eenmalig) en start alles"
	@echo "    make bakkerij NAAM=\"Bakkerij X\" EMAIL=jij@example.com - Lege bakkerij + beheerder"
	@echo "    make demo        - Losse demo met een fictieve bakkerij op poort 8090 (demo-weg ruimt op)"
	@echo "    make up / down / logs - Starten, stoppen (data blijft), logs volgen"
	@echo "    make backup      - Databasedump naar ./backups/"
	@echo ""
	@echo "  Development:"
	@echo "    make check       - Pre-commit + tests op Postgres (standaard check)"
	@echo "    make hooks       - Installeer git-hooks (commit-guardrails + pre-push bevestiging)"
	@echo "    make migrate     - Run makemigrations + migrate"
	@echo "    make runserver   - Start development server"
	@echo "    make test-cov    - Tests + coverage rapport (drempel 70%)"
	@echo "    make i18n-extract - Herhaalbare gettext-extractie voor NL/EN/DE/FR"
	@echo "    make security    - Trivy op repo (HEAD) en web-image; zelfde gate als CI"
	@if [ -f deploy/madeflow.mk ]; then $(MAKE) --no-print-directory help-madeflow; fi

# --- Development ---

i18n-extract:
	python scripts/i18n_extract.py

check:
	pre-commit run --all-files
	make docker-test-pg

# Trivy-gate (trivy.yaml, .trivyignore): HIGH/CRITICAL met fix breekt. De repo-scan
# draait op een export van HEAD, zodat lokale .env en venvs niet als lek meetellen.
security:
	@command -v trivy >/dev/null || { echo "trivy ontbreekt: brew install trivy"; exit 1; }
	@tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
	git archive HEAD | tar -x -C "$$tmp" && \
	trivy fs --skip-version-check --config trivy.yaml "$$tmp"
	docker build -q -t bakery_backoffice-web:security .
	trivy image --skip-version-check --config trivy.yaml bakery_backoffice-web:security

hooks:
	@ORIG=$$(git config --local --get core.hooksPath || true); \
	git config --unset-all core.hooksPath 2>/dev/null || true; \
	pre-commit install --install-hooks --hook-type pre-commit --hook-type pre-merge-commit --hook-type pre-push; \
	if [ -n "$$ORIG" ]; then git config core.hooksPath "$$ORIG"; fi
	@echo "Hooks geinstalleerd: pre-commit + pre-merge-commit (gates, ook bij merge) + pre-push (push met bevestiging, fail-closed zonder tty)."

migrate:
	python manage.py makemigrations
	python manage.py migrate

runserver:
	python manage.py runserver

test-cov:
	DJANGO_SETTINGS_MODULE=bakery_backoffice.settings.test coverage run --source=core,orders,production,branding,customers,products,payments,shop,notifications,pricing,site_settings,api,accounts,alerts,recipes,landing,onboarding,pages,website_agenda manage.py test
	coverage report --show-missing --fail-under=70
	coverage html
	@echo "HTML report: htmlcov/index.html"

test-isolation:
	DJANGO_SETTINGS_MODULE=bakery_backoffice.settings.test python manage.py test core.tests_two_tenant shop.tests_checkout_flow orders.tests_tenant_isolation accounts.tests_password_reset_tenant accounts.tests_shop_login -v2

# Postgres parity: tests draaien in Docker met echte Postgres
docker-test-pg:
	docker compose -f docker-compose.dev.yml build web
	docker compose -f docker-compose.dev.yml run --rm \
		-e DJANGO_SETTINGS_MODULE=bakery_backoffice.settings.test \
		-e DATABASE_URL=postgres://bakery:bakery@db:5432/bakery_backoffice \
		web sh -lc 'python -c "import django; django.setup(); from django.conf import settings; db=settings.DATABASES[\"default\"]; print(\"DB_ENGINE=\"+str(db.get(\"ENGINE\"))); print(\"DB_NAME=\"+str(db.get(\"NAME\"))); print(\"DB_HOST=\"+str(db.get(\"HOST\"))); print(\"DB_PORT=\"+str(db.get(\"PORT\")))" && python manage.py test --exclude-tag=slow --parallel'
	@bash scripts/check_stamp.sh write

# --- Eigen installatie ---
# Zie docs/features/zelf-installeren.md. MadeFlow-beheer (deploy, secrets, staging) staat in
# deploy/madeflow.mk; die staat niet in de open versie en wordt alleen geladen als hij er is.

ZELF = docker compose -f docker-compose.yml

install:
	@bash scripts/zelf/install.sh
	$(ZELF) up -d --build
	@echo ""
	@echo "Draait. Maak je bakkerij aan met: make bakkerij NAAM=\"Bakkerij X\" EMAIL=jij@example.com"
	@echo "Mail die de software verstuurt zie je op http://localhost:8025"

bakkerij:
	@test -n "$(NAAM)" && test -n "$(EMAIL)" || { echo "Gebruik: make bakkerij NAAM=\"Bakkerij X\" EMAIL=jij@example.com" >&2; exit 2; }
	@bash scripts/zelf/bakkerij.sh "$(NAAM)" "$(EMAIL)"

demo:
	@bash scripts/zelf/demo.sh

demo-weg:
	@bash scripts/zelf/demo.sh weg

up:
	$(ZELF) up -d

down:
	$(ZELF) down

logs:
	$(ZELF) logs -f --tail=200

backup:
	@bash scripts/zelf/backup.sh

-include deploy/madeflow.mk

# Schermharnas (ADR-0027): het echte receptscherm tegen de echte views, 83 recepten. Traag.
# make harnas-scherm            -> het scherm rekent zelf
# make harnas-scherm REKENBLAD=1 -> met het rekenblad van de server
harnas-scherm:
	HARNAS_SCHERM=1 HARNAS_REKENBLAD=$(REKENBLAD) python manage.py test recipes.tests.harnas.test_harnas_scherm
