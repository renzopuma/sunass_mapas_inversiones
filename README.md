# Mapas de Inversiones SUNASS (`v4.1`)

Plataforma nacional para sincronizar inversiones de agua y saneamiento del MEF, vincularlas con centros poblados (CCPP) y perfiles del Censo INEI 2017, monitorear lluvias observadas y pronosticadas sobre la zonificación territorial OlmoEarth T2 FORMA, analizar interrupciones del servicio SUNASS y visualizar todo en una interfaz web dual (mapa interactivo + lectura ejecutiva).

## Arquitectura híbrida (`v4.1`)

```mermaid
flowchart LR
    Browser["Navegador Web<br/>(frontend/)"] -->|HTTP / GeoJSON / ETag+gzip| Rust["rust-api (:8082)<br/>Rust · Axum + Tokio + SQLx"]
    Rust -->|Consultas SQL/PostGIS| DB[("PostgreSQL 16 + PostGIS 3.4")]
    Rust -->|Lectura ro| Assets["data/olmoearth + data/mapa_t2"]
    Beat["Celery Beat"] -->|Cron ETL| Redis[("Redis 7.4")]
    Redis --> Worker["Celery Worker<br/>(backend/ · Django ORM)"]
    Worker -->|Ingesta y migraciones| DB
    Worker -->|MEF · INEI · CHIRPS · CPC · ECMWF/GFS · SUNASS| External["Fuentes Externas"]
```

- **Servidor web y API en Rust ([`rust/`](rust/))**: Workspace Cargo (`rust/crates/server` + `rust/crates/olmoearth`) sobre `Axum + Tokio + SQLx`. Sirve `frontend/`, archivos estáticos (`/static/*` con `ETag`/`304` y `gzip`) y los 45 endpoints REST/GeoJSON con cachés TTL en memoria y precalentamiento al arranque.
- **Backend ETL y esquema PostGIS ([`backend/`](backend/))**: Django ORM + PostGIS (migraciones y loaders institucionales) + Celery `worker`/`beat` con Redis para sincronización programada (MEF, GeoInvierte, lluvias CPC/CHIRPS, pronóstico ECMWF/GFS, interrupciones SUNASS). **No ejecuta servidor HTTP Django ni requiere MinIO.**
- **Frontend estático ([`frontend/`](frontend/))**: HTML5, CSS con design tokens (`tokens.css`) y JavaScript modular sin bundler (`Leaflet` + lectura ejecutiva en 4 pestañas + Ficha 360°), servido directamente por Rust.

## Estructura del repositorio

```text
.
├── rust/                    # Workspace Cargo: servidor HTTP/API v4 (Axum + SQLx)
│   ├── Cargo.toml           # Workspace (crates/server + crates/olmoearth)
│   ├── Dockerfile           # Imagen multi-stage del servidor Rust
│   └── crates/
│       ├── server/          # Binario HTTP, static frontend, core_api, maps_api, operator
│       └── olmoearth/       # Endpoints OlmoEarth, T2, lluvias, interrupciones, inversiones
├── backend/                 # Django ORM + migraciones PostGIS + Celery ETL/Sync
│   ├── manage.py
│   ├── water_monitor/       # settings.py (worker-only) y celery.py
│   └── apps/
│       ├── core/            # Modelos base (CCPP, proyectos, cuencas), territory.py, linking/
│       ├── catalog/         # Modelos T2/lluvias/interrupciones, tareas Celery, t2_forma/, data/
│       └── ingestion/       # Loaders MEF, INEI, Censo 2017, GeoInvierte, Aqueduct, Landsat
├── frontend/                # Interfaz web estática (index.html, css/, js/)
├── data/                    # Activos territoriales de runtime y guía de datos pesados (ver data/README.md)
├── docs/                    # Documentación de arquitectura, modelo de datos y despliegue (ver docs/README.md)
├── scripts/                 # Utilidades operativas (fichas_llm, análisis de sensibilidad)
├── tests/                   # Pruebas unitarias JS (tests/unit/) y E2E Playwright (tests/e2e/)
├── docker/                  # Entrypoint del contenedor Celery
├── docker-compose.yml       # Stack ETL: PostGIS + Redis + Celery worker + Celery beat
├── docker-compose.prod.yml  # Override de producción (sin puertos expuestos en DB/Redis, FS read-only)
├── docker-compose.v4.yml    # Servicio rust-api (:8082 -> :8081)
├── Dockerfile               # Imagen Python/GDAL para worker y beat
└── Makefile                 # Comandos unificados para levantar, migrar y probar
```

## Inicio rápido con Docker

### 1. Configurar variables de entorno

```bash
cp .env.example .env
# Reemplaza todos los valores CHANGE_ME (DJANGO_SECRET_KEY, POSTGRES_PASSWORD, REDIS_PASSWORD).
# Opcional: define MAPTILER_API_KEY si deseas el mapa base MapTiler Outdoor (sin clave usa OpenStreetMap).
```

### 2. Levantar el stack completo

```bash
# Levantar PostGIS, Redis, Celery worker y beat
make up

# Ejecutar migraciones del esquema PostGIS
make migrate

# Construir y levantar el servidor HTTP/API Rust (:8082)
make rust-up
```

O en un solo paso (tras la primera migración): `make up-all`.

- **Aplicación web**: <http://localhost:8082>
- **Healthcheck API**: <http://localhost:8082/api/health/>

### 3. Carga inicial de datos institucionales

Consulta [`data/README.md`](data/README.md) y [`docs/deployment.md`](docs/deployment.md) para el procedimiento completo de carga (CCPP INEI/GeoPerú, Censo 2017, MEF, geometrías T2 FORMA y exportación de caché GeoJSON a `data/mapa_t2/`).

```bash
# Ejemplo: sincronización nacional MEF
make sync-mef

# Ejemplo: exportar GeoJSON T2 desde PostGIS a data/mapa_t2/
docker compose --env-file .env run --rm worker python manage.py export_t2_forma_geojson
```

## Pruebas y validación

```bash
# Validar configuración de los 3 docker-compose (sin levantar contenedores)
make config-example

# Rust: pruebas unitarias y de integración del workspace
make test-rust
# o: cargo test --manifest-path rust/Cargo.toml

# Python: pruebas unitarias/ETL (requiere dependencias en requirements-dev.txt)
make test-py
# o solo motor de vinculación sin BD:
PYTHONPATH=backend python3 -m unittest discover -s backend/apps/core/linking/tests -p "test_*.py" -v

# Frontend JS: verificación de sintaxis + contrato unitario de lluvia T2
make test-js

# Playwright E2E (con rust-api levantado en :8082)
BASE_URL=http://127.0.0.1:8082/ npm run test:e2e:smoke
```

## Documentación

- [Índice completo de documentación](docs/README.md)
- [Documento Maestro de Arquitectura v4](docs/architecture/DOCUMENTO_MAESTRO_V4.md)
- [Guía de despliegue y operación](docs/deployment.md)
- [Gestión de datos y activos territoriales](data/README.md)
- [Registro de decisiones de refactorización (`Untangle Decision Log`)](docs/architecture/UNTANGLE_DECISION_LOG.md)
- [Guía de contribución](CONTRIBUTING.md) · [Política de seguridad](SECURITY.md)
