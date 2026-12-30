SHELL := /bin/sh

COMPOSE ?= docker compose
ENV_FILE ?= .env
COMPOSE_FILE ?= docker-compose.yml
RUST_COMPOSE_FILE ?= docker-compose.v4.yml
WORKERS ?= 1
PROD_COMPOSE_FILES := -f docker-compose.yml -f docker-compose.prod.yml
DC := $(COMPOSE) --env-file $(ENV_FILE) -f $(COMPOSE_FILE)
DC_PROD := $(COMPOSE) --env-file $(ENV_FILE) $(PROD_COMPOSE_FILES)
DC_RUST := $(COMPOSE) --env-file $(ENV_FILE) -f $(RUST_COMPOSE_FILE)

.PHONY: help env-check config config-example config-prod config-rust \
        build up down restart logs ps migrate shell sync-mef \
        sync-trass import-mef-gasto precompute-trass seed-trass-demo \
        rust-build rust-up rust-down rust-logs up-all down-all \
        prod-build prod-up prod-down prod-logs scale-worker \
        test-py test-rust test-js

help:
	@printf '%s\n' 'Comandos disponibles (stack híbrido v4.1):'
	@printf '%s\n' '  make env-check      Verifica que exista .env'
	@printf '%s\n' '  make config-example Valida todos los docker-compose con .env.example'
	@printf '%s\n' '  make up             Levanta PostGIS, Redis, Celery worker y beat'
	@printf '%s\n' '  make rust-up        Construye y levanta el servidor HTTP/API Rust (:8082)'
	@printf '%s\n' '  make up-all         Levanta stack completo (ETL + Rust API)'
	@printf '%s\n' '  make down-all       Detiene stack completo sin borrar volúmenes'
	@printf '%s\n' '  make migrate        Ejecuta migraciones Django en PostGIS'
	@printf '%s\n' '  make sync-mef       Ejecuta sincronización nacional MEF'
	@printf '%s\n' '  make sync-trass     Ejecuta sincronización Oracle TRASS/GSF y recálculo'
	@printf '%s\n' '  make import-mef-gasto  Importa gasto Saneamiento MEF desde HuarzuDocs/dataset'
	@printf '%s\n' '  make precompute-trass  Recalcula focos semanales y reincidencia TRASS'
	@printf '%s\n' '  make seed-trass-demo   Carga datos demo TRASS/GSF para pruebas locales'
	@printf '%s\n' '  make test-py        Ejecuta pruebas Python (pytest)'
	@printf '%s\n' '  make test-rust      Ejecuta pruebas Rust (cargo test)'
	@printf '%s\n' '  make test-js        Ejecuta pruebas unitarias JS y sintaxis'

env-check:
	@test -f "$(ENV_FILE)" || { printf '%s\n' "Falta $(ENV_FILE). Copia .env.example a .env y reemplaza los secretos." >&2; exit 1; }

config: env-check
	$(DC) config --quiet
	$(DC_RUST) config --quiet

config-example:
	$(COMPOSE) --env-file .env.example -f $(COMPOSE_FILE) config --quiet
	$(COMPOSE) --env-file .env.example $(PROD_COMPOSE_FILES) config --quiet
	$(COMPOSE) --env-file .env.example -f $(RUST_COMPOSE_FILE) config --quiet

config-prod: env-check
	$(DC_PROD) config --quiet

config-rust: env-check
	$(DC_RUST) config --quiet

build: env-check
	$(DC) build worker beat

up: env-check
	$(DC) up -d

down: env-check
	$(DC) down

restart: env-check
	$(DC) restart

logs: env-check
	$(DC) logs --follow --tail=200

ps: env-check
	$(DC) ps

migrate: env-check
	$(DC) run --rm worker python manage.py migrate --noinput

shell: env-check
	$(DC) run --rm worker python manage.py shell

sync-mef: env-check
	$(DC) run --rm worker python manage.py sync_inversiones_mef

sync-trass: env-check
	$(DC) run --rm worker python manage.py sync_trass_oracle
	$(DC) run --rm worker python manage.py sync_gsf_oracle
	$(DC) run --rm worker python manage.py precompute_trass_analytics

import-mef-gasto: env-check
	$(DC) run --rm worker python manage.py import_mef_saneamiento_distrital

precompute-trass: env-check
	$(DC) run --rm worker python manage.py precompute_trass_analytics

seed-trass-demo: env-check
	$(DC) run --rm worker python manage.py seed_trass_demo

rust-build: env-check
	$(DC_RUST) build rust-api

rust-up: env-check
	$(DC_RUST) up -d --build

rust-down: env-check
	$(DC_RUST) down

rust-logs: env-check
	$(DC_RUST) logs --follow --tail=200

up-all: up rust-up

down-all: rust-down down

prod-build: env-check
	$(DC_PROD) build worker beat

prod-up: env-check
	$(DC_PROD) up -d

prod-down: env-check
	$(DC_PROD) down

prod-logs: env-check
	$(DC_PROD) logs --follow --tail=200

scale-worker: env-check
	$(DC) up -d --scale worker=$(WORKERS)

test-py:
	pytest -q

test-rust:
	cargo test --manifest-path rust/Cargo.toml

test-js:
	npm run check:js && npm run test:unit
