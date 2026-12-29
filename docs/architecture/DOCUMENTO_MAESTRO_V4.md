# Documento Maestro de Arquitectura y Reproducción — SUNASS Mapas de Inversiones (`v4.1`)

> [!NOTE]
> **Versión:** `v4.1` (etiquetada `v4.1.0-stable` + consolidación colaborativa) · **Contrato API OlmoEarth:** `20261102-06`
> Este documento consolida la visión funcional, la arquitectura técnica híbrida end-to-end (**Rust HTTP/API + Python Celery ETL/PostGIS**) y el plano de reproducción de la plataforma **SUNASS Mapas de Inversiones** (`water-monitor`).

> [!TIP]
> **Arquitectura activa (`v4.1`):**
> 1. **Servidor HTTP y API en Rust (`rust/`):** workspace Cargo (`rust/crates/server` + `rust/crates/olmoearth`) sobre **`Axum 0.8` + `Tokio` + `SQLx`**, expuesto por `docker-compose.v4.yml` (`water-monitor-rust-v4` en `:8082 -> :8081`). Sirve `frontend/index.html` (`/`), estáticos (`/static/*` con `ETag`/`304` y `gzip`) y los **45 endpoints REST/GeoJSON** con cachés TTL en memoria (30 min) y precalentamiento al arranque (`prewarm_caches`).
> 2. **Pipelines Python/Celery y esquema PostGIS (`backend/`):** `docker-compose.yml` ejecuta únicamente `db` (`postgis/postgis:16-3.4`), `redis` (`redis:7.4-alpine`), `worker` (Celery worker en colas `default,ingestion,processing`) y `beat` (Celery Beat). **Sin servidor HTTP Django ni MinIO.**
> 3. **Frontend estático (`frontend/`):** HTML5 puro (`frontend/index.html`), CSS (`tokens.css` + `olmoearth.css`) y JS modular sin bundler (`Leaflet` + lectura ejecutiva de 4 pestañas + Ficha 360°), con *bottom sheet* móvil, `AbortController`, `content-visibility: auto` y clave opcional `MAPTILER_API_KEY` inyectada por Rust (con fallback a OpenStreetMap).

---

## Índice de Documentación Modular

| Módulo | Archivo | Alcance |
| :--- | :--- | :--- |
| **01** | [`01_INFRAESTRUCTURA_Y_DESPLIEGUE.md`](modulos/01_INFRAESTRUCTURA_Y_DESPLIEGUE.md) | Runtime híbrido (`docker-compose.yml` + `docker-compose.v4.yml`), `rust-api` (`:8082`), Celery `worker`/`beat`, redes y seguridad |
| **02** | [`02_MODELO_DATOS_Y_ZONIFICACION_T2.md`](modulos/02_MODELO_DATOS_Y_ZONIFICACION_T2.md) | Esquema PostGIS (`backend/apps/core`, `backend/apps/catalog`), embeddings OlmoEarth, hojas Voronoi y árbol T2 FORMA |
| **03** | [`03_MOTOR_INVERSIONES_Y_VINCULACION.md`](modulos/03_MOTOR_INVERSIONES_Y_VINCULACION.md) | Pipeline MEF/SSI, `avance_costo_pct`, cascada `vincular_v3` (`ProjectLinkV3` A/B/C/D) y KPIs Censo 2017 × Cartera |
| **04** | [`04_LLUVIAS_OBSERVADAS_Y_PRONOSTICO.md`](modulos/04_LLUVIAS_OBSERVADAS_Y_PRONOSTICO.md) | CPC / CHIRPS 0.05° (`1/7/15/30d`, climatología `±7d`, SPI empírico), pronóstico ECMWF/GFS (`+1..+15d`) y agregación zonal directa |
| **05** | [`05_CAPA_API_Y_CONTRATOS_REST.md`](modulos/05_CAPA_API_Y_CONTRATOS_REST.md) | Catálogo de 45 endpoints REST/GeoJSON en `rust/crates/server` + `rust/crates/olmoearth`, cachés TTL 30m, `ETag`/`304` y `gzip` |
| **06** | [`06_FRONTEND_DUAL_Y_QA.md`](modulos/06_FRONTEND_DUAL_Y_QA.md) | Frontend ES6+ sin bundler (`frontend/`), responsividad móvil/tablet/desktop, pruebas unitarias y suites Playwright (`tests/e2e/`) |
| **Log** | [`UNTANGLE_DECISION_LOG.md`](UNTANGLE_DECISION_LOG.md) | Registro histórico de refactorizaciones estructurales y decisiones `untangle-codebase` |

---

## 1. Arquitectura Híbrida End-to-End (`v4.1`)

```mermaid
flowchart TB
    subgraph Ext["1. Fuentes Externas"]
        MEF["MEF Datos Abiertos / SSI\nAPI CKAN datastore_search"]
        INEI["INEI Censo 2017 + GeoPerú\nArcGIS MapServer + Padrones"]
        RAIN["NOAA CPC 0.5° / CHIRPS 0.05°\n+ ECMWF IFS / NOAA GFS 0.25°"]
        SUN["SUNASS Interrupciones\nServicios de saneamiento"]
    end

    subgraph Async["2. Backend ETL / Sync (backend/ · Celery + Django ORM)"]
        BEAT["beat\nCelery Beat (programación diaria/semanal)"]
        WORK["worker\nCelery Worker (default, ingestion, processing)"]
        CLI["Comandos manage.py\n(apps/core, apps/catalog, apps/ingestion)"]
    end

    subgraph Data["3. Capa de Datos (Red interna: backend)"]
        PG[("db: PostgreSQL 16 + PostGIS 3.4\ncore_*, catalog_*, t2_*")]
        RED[("redis: Redis 7.4\nBroker Celery (DB 0) + Resultados (DB 1)")]
        FS["data/olmoearth + data/mapa_t2\nGeoJSON de runtime / fallback"]
    end

    subgraph WebV4["4. Servidor Web & API (rust/ · docker-compose.v4.yml)"]
        RUST["rust-api: water-monitor-rust-v4\nAxum + Tokio + SQLx (:8082 -> :8081)\n45 endpoints API + / + /static/* (ETag/304 + gzip)\nCaché TTL 30m + prewarm_caches"]
    end

    subgraph UI["5. Frontend Dual Responsivo (frontend/)"]
        CORE["OlmoCore + OlmoRouter + OlmoApi (AbortController) + OlmoExport"]
        MAP["Mapa Leaflet + OlmoMapManager\nBottom-sheet móvil <=800px + Touch >=44px"]
        EXEC["Lectura Ejecutiva (4 pestañas) + Ficha 360°\n#entity-360-dialog (closedby=any)"]
    end

    MEF --> WORK
    INEI --> CLI
    RAIN --> WORK
    SUN --> WORK
    BEAT -->|Encola tareas| RED
    RED --> WORK
    WORK --> PG
    CLI --> PG
    CLI -.->|export_t2_forma_geojson| FS
    PG -->|SQLx PgPool| RUST
    FS -->|Lectura ro| RUST
    RUST -->|HTML / Estáticos / JSON / GeoJSON / CSV| CORE
    CORE --> MAP
    CORE --> EXEC
```

---

## 2. Plano de Despliegue y Verificación

```bash
# 1. Configurar variables de entorno
cp .env.example .env

# 2. Levantar PostGIS, Redis, Celery worker y beat + aplicar migraciones
make up
make migrate

# 3. Construir y levantar el servidor HTTP/API Rust (:8082)
make rust-up

# 4. Verificar salud
curl -sf http://127.0.0.1:8082/api/health/
```

### Verificación automatizada

```bash
# Rust workspace (server + olmoearth)
cargo test --manifest-path rust/Cargo.toml

# Frontend JS (sintaxis + contrato unitario)
npm run check:js && npm run test:unit

# Python (motor de vinculación + suite pytest)
PYTHONPATH=backend python3 -m unittest discover -s backend/apps/core/linking/tests -p "test_*.py" -v
pytest -q

# Docker Compose
make config-example

# Playwright E2E (con rust-api en :8082)
BASE_URL=http://127.0.0.1:8082/ npm run test:e2e:smoke
```

Para detalles de operación en producción, respaldos y carga inicial de datos, ver [`docs/deployment.md`](../deployment.md) y [`data/README.md`](../../data/README.md).
