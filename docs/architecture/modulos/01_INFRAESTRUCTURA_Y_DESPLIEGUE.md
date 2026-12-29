# 01. Infraestructura y Despliegue (`v4`)

Este documento describe la arquitectura de infraestructura, empaquetado, redes, seguridad, variables de entorno y secuencia operativa de despliegue de la plataforma **SUNASS Mapas de Inversiones** (`water-monitor`, versión **`v4`** integrada en `main`).

En **`v4`**, la plataforma opera con un **runtime híbrido**:
- **Servidor HTTP/API en Rust (`docker-compose.v4.yml`)**: `rust-api` (`water-monitor-rust-v4`, `rust/crates/server/` `4.0.0` + `rust/crates/olmoearth/` `0.1.0` sobre `Axum + Tokio + SQLx`) atiende la web UI (`/`), estáticos (`/static/*` con `ETag`/`304` y `gzip`) y los 45 endpoints `/api/*` + `/api/olmoearth/*` + `/api/maps/*.geojson` en el puerto `:8082`.
- **Pipelines ETL/Sync en Python Celery (`docker-compose.yml`)**: `db` (PostGIS), `redis`, `minio`, `worker` y `beat` ejecutan la sincronización e ingesta programada de datos (`apps/etl`, `apps/inversiones`, `apps/territorio`, `apps/ingestion`, `apps/catalog`), mientras `app` (Gunicorn/Django) y `reverse-proxy` (Nginx `:8080`) permanecen disponibles para migraciones, `/admin/` y compatibilidad legada.

Todas las especificaciones, puertos, rutas, variables y comandos aquí documentados provienen directamente de los archivos de configuración del repositorio: `docker-compose.v4.yml`, `rust/crates/server/Cargo.toml`, `rust/crates/server/Dockerfile`, `rust/crates/olmoearth/Cargo.toml`, `Dockerfile`, `docker-compose.yml`, `docker-compose.prod.yml`, `requirements.txt`, `docker/entrypoint.sh`, `docker/healthcheck.sh`, `docker/gunicorn.conf.py`, `water_monitor/settings.py`, `water_monitor/urls.py`, `water_monitor/celery.py`, `.env.example`, `Makefile` y `docs/deployment.md`.

---

## 1. Guía para lectores no técnicos / Resumen ejecutivo

Para que el mapa interactivo, el dashboard ejecutivo y los análisis de lluvias e inversiones funcionen de manera estable y segura, la plataforma no corre como un solo programa aislado, sino como un conjunto de **servicios especializados** que se comunican entre sí dentro de contenedores Docker:

| Pieza de infraestructura | Servicio / Tecnología | ¿Qué hace en lenguaje sencillo? |
| :--- | :--- | :--- |
| **Servidor web y API v4 (Principal)** | `rust-api` (`water-monitor-rust:v4` · `Axum 0.8.9` + `Tokio 1.54.1` + `SQLx 0.8.6`) | Atiende la interfaz web (`/`), los archivos estáticos (`/static/*` con `ETag`/`304` y `gzip`) y los 45 endpoints `/api/*`, `/api/olmoearth/*` y `/api/maps/*.geojson` directamente sobre PostGIS con cachés TTL de 30 min y precalentamiento al arranque (`:8082` → `:8081`). |
| **Puerta de entrada legado (Reverse Proxy)** | `reverse-proxy` (Nginx `1.27-alpine`) | Expone el stack Django legado en `:8080` (y gestiona TLS en `docker-compose.prod.yml`). |
| **Servidor Django legado / Admin** | `app` (Django `5.2.17` + Gunicorn `23.0.0`) | Ejecuta migraciones (`manage.py migrate`), comandos CLI y atiende rutas administrativas (`/admin/`) o el stack legado en `:8000`. |
| **Base de datos espacial** | `db` (PostgreSQL `16` + PostGIS `3.4`) | Es el archivo central donde se guardan tanto las tablas de inversiones y centros poblados como la geometría geográfica (polígonos, puntos, coordenadas) necesaria para cruzar obras con territorios en el mapa. |
| **Caché y cola de mensajería** | `redis` (Redis `7.4-alpine`) | Funciona como una memoria rápida y buzón de encargos. Cuando se necesita una tarea pesada (como descargar datos del MEF o procesar lluvias), la aplicación deja un mensaje en Redis para que otro servicio lo atienda en segundo plano. |
| **Procesador en segundo plano y reloj** | `worker` y `beat` (Celery `5.6.3`) | `worker` es el operario que toma los encargos de Redis (ingestas, analítica, exportaciones) sin ralentizar la web. `beat` es el reloj despertador que programa tareas automáticas diarias (como la sincronización con el MEF). |
| **Almacenamiento de archivos (Objetos S3)** | `minio` y `minio-init` (MinIO) | Es un almacén de archivos compatible con S3 (similar a Amazon S3 pero local) donde se guardan insumos o salidas de archivos pesados en un *bucket* (`water-monitor`). `minio-init` es un auxiliar que crea ese *bucket* al arrancar. |

### ¿Cómo trabajan juntos en una operación cotidiana (`v4`)?

1. Un usuario abre el sistema en su navegador (`http://localhost:8082` en `v4` o `http://localhost:8080` vía proxy legado).
2. **`rust-api` (`water-monitor-rust-v4`)** atiende `/`, sirve `/static/*` (con `ETag`/`304` y `gzip`) y resuelve los 45 endpoints `/api/*` consultando **PostgreSQL/PostGIS (`db`)** a través de `SQLx` con cachés en memoria TTL de `30 min` (`1800 s`).
3. Para sincronizar fuentes externas (MEF, GeoPerú, NOAA CPC, pronósticos ECMWF/GFS), **Celery Beat (`beat`)** encola tareas en **Redis (`redis`)**, y **Celery Worker (`worker`)** ejecuta los pipelines Python (`apps/etl`, `apps/inversiones`, `apps/territorio`, `apps/ingestion`, etc.) persistiendo resultados en **PostGIS (`db`)** y artefactos en **MinIO (`minio`)**.

---

## 2. Arquitectura técnica de despliegue

### 2.1. Diagrama de servicios, redes, volúmenes y puertos

El archivo `docker-compose.yml` define 8 servicios (`db`, `redis`, `minio`, `minio-init`, `app`, `worker`, `beat`, `reverse-proxy`), 5 volúmenes persistentes y 3 redes Docker con separación estricta de tráfico:

```mermaid
flowchart LR
    User["Usuario / Navegador"] -->|"v4: 8082 -> 8081\nLegado: 8080 -> 80"| RustAPI
    User -.-> Proxy

    subgraph EdgeNet["Red: edge (water-monitor_edge)"]
        RustAPI["rust-api\nwater-monitor-rust:v4\nAxum :8081 (host :8082)"]
        Proxy["reverse-proxy\nnginx:1.27-alpine (:8080)"]
    end

    subgraph BackendNet["Red: backend (water-monitor_backend, internal: true)"]
        RustAPI -->|"TCP 5432\nSQLx PgPool"| DB["db\npostgis/postgis:16-3.4"]
        Proxy -->|"http://app:8000\n(DNS 127.0.0.11)"| App["app\nwater-monitor-app:latest\nGunicorn :8000"]
        App -->|"TCP 5432\npostgis://"| DB["db\npostgis/postgis:16-3.4"]
        App -->|"TCP 6379\nredis://"| Redis["redis\nredis:7.4-alpine"]
        App -->|"HTTP 9000\nS3 API"| MinIO["minio\nminio:RELEASE.2024-12-18T13-15-44Z"]
        Worker["worker\nwater-monitor-app:latest\nCelery Worker"] -->|"TCP 5432"| DB
        Worker -->|"TCP 6379\nBroker/Backend"| Redis
        Worker -->|"HTTP 9000"| MinIO
        Beat["beat\nwater-monitor-app:latest\nCelery Beat"] -->|"TCP 5432"| DB
        Beat -->|"TCP 6379"| Redis
        MinioInit["minio-init\nminio/mc:latest\n(restart: no)"] -->|"HTTP 9000"| MinIO
    end

    subgraph EgressNet["Red: egress (water-monitor_egress)"]
        App -->|"HTTPS"| ExtAPIs["Fuentes Externas\nMEF / INEI GeoPerú /\nPlanetary Computer"]
        Worker -->|"HTTPS"| ExtAPIs
        Beat -->|"HTTPS"| ExtAPIs
    end

    subgraph Volumes["Volúmenes Persistentes"]
        VPG[("postgres_data\n/var/lib/postgresql/data")]
        VRed[("redis_data\n/data")]
        VMin[("minio_data\n/data")]
        VStat[("app_static\n/opt/app/staticfiles\n/var/www/static (ro)")]
        VMedia[("app_media\n/opt/app/media\n/var/www/media (ro)")]
    end

    DB --- VPG
    Redis --- VRed
    MinIO --- VMin
    App --- VStat
    App --- VMedia
    Proxy --- VStat
    Proxy --- VMedia
    Worker --- VStat
    Worker --- VMedia
    Beat --- VStat
    Beat --- VMedia
```

### 2.2. Consolidación de `app`, `worker` y `beat` en una sola imagen

Los tres servicios de aplicación comparten exactamente la misma imagen Docker (`water-monitor-app:latest`), construida a partir del `Dockerfile` mediante las anclas YAML de `docker-compose.yml`:

- **`x-app-build`**: contexto `.`, `dockerfile: Dockerfile`, argumento `PYTHON_VERSION=${PYTHON_VERSION:-3.13}`.
- **`x-app-environment`**: inyecta todas las variables comunes de Django, PostGIS, Redis/Celery, MinIO/S3, Gunicorn y control de arranque.
- **`x-app-common`**: define `image: water-monitor-app:latest`, `init: true`, `restart: unless-stopped`, `security_opt: [no-new-privileges:true]`, `cap_drop: [ALL]`, redes `[backend, egress]`, volúmenes `[app_static:/opt/app/staticfiles, app_media:/opt/app/media]` y `tmpfs: [/tmp]`.

Cada servicio se diferencia únicamente en su rol en tiempo de ejecución:

| Aspecto | `app` | `worker` | `beat` |
| :--- | :--- | :--- | :--- |
| **Comando (`command`)** | `gunicorn --config /opt/app/docker/gunicorn.conf.py water_monitor.wsgi:application` | `celery --app ${CELERY_APP:-water_monitor} worker --loglevel=${CELERY_LOG_LEVEL:-INFO} --queues=${CELERY_QUEUES:-ingestion,processing,analytics,exports} --concurrency=${CELERY_CONCURRENCY:-2}` | `celery --app ${CELERY_APP:-water_monitor} beat --loglevel=${CELERY_LOG_LEVEL:-INFO} --schedule=/tmp/celerybeat-schedule` |
| **Init de proceso** | `init: true` (heredado) | `init: true` (heredado) | `init: false` |
| **Migraciones / Estáticos** | Controlado por `RUN_MIGRATIONS` y `COLLECTSTATIC` | Forzado a `RUN_MIGRATIONS: "0"`, `COLLECTSTATIC: "0"` | Forzado a `RUN_MIGRATIONS: "0"`, `COLLECTSTATIC: "0"` |
| **Puertos internos** | `expose: ["8000"]` | Ninguno | Ninguno |
| **Dependencias (`depends_on`)** | `db` (`service_healthy`), `redis` (`service_healthy`), `minio-init` (`service_completed_successfully`) | `app` (`service_healthy`), `db`, `redis`, `minio-init` | `app` (`service_healthy`), `db`, `redis`, `minio-init` |
| **Volúmenes en dev** | `.:/opt/app:rw`, `app_static`, `app_media` | `app_static`, `app_media` (heredados) | `app_static`, `app_media` (heredados) |
| **Volúmenes en prod (`docker-compose.prod.yml`)** | `!override`: `app_static`, `app_media` (`read_only: true`) | `!override`: `app_media` (`read_only: true`) | `!override`: `app_media` (`read_only: true`) |

> [!NOTE]
> Como se documenta en los comentarios de `docker-compose.yml`, el esquema de base de datos lo migra únicamente `app` para evitar condiciones de carrera donde `app`, `worker` y `beat` intenten crear o aplicar migraciones en paralelo durante un *rebuild*.

### 2.3. Construcción multi-etapa (`Dockerfile`)

El `Dockerfile` utiliza sintaxis `docker/dockerfile:1.7` y dos etapas sobre `python:3.13-slim-bookworm` (Debian 12 Bookworm):

1. **Etapa `builder`**:
   - Instala compiladores y cabeceras nativas necesarias para compilar dependencias geoespaciales y PostgreSQL: `build-essential`, `libgdal-dev`, `libgeos-dev`, `libproj-dev`, `libpq-dev`.
   - Crea un entorno virtual aislado en `/opt/venv` (`python -m venv /opt/venv`).
   - Copia `requirements.txt` e instala todos los paquetes Python dentro de `/opt/venv` sin caché (`PIP_NO_CACHE_DIR=1`).
2. **Etapa `runtime`**:
   - Instala únicamente las librerías compartidas de ejecución (sin compiladores ni cabeceras `-dev`): `curl`, `libgdal32`, `libgeos-c1v5`, `libpq5`, `libproj25`.
   - Crea el grupo y usuario sin privilegios `app` (`UID=10001`, `GID=10001`, shell `/usr/sbin/nologin`).
   - Crea `/opt/app/staticfiles` y `/opt/app/media`.
   - Copia `/opt/venv` desde la etapa `builder` y añade `/opt/venv/bin` al `PATH`.
   - Copia `docker/entrypoint.sh` a `/usr/local/bin/entrypoint.sh`, `docker/healthcheck.sh` a `/usr/local/bin/healthcheck.sh`, `docker/gunicorn.conf.py` a `/opt/app/docker/gunicorn.conf.py` y el código fuente a `/opt/app` con propietario `app:app`.
   - Cambia a `USER app`, define `STOPSIGNAL SIGTERM`, expone el puerto `8000`, configura `HEALTHCHECK` y establece `ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]`.

### 2.4. Topología de redes y aislamiento de seguridad

En `docker-compose.yml`, las redes se crean con prefijo `${COMPOSE_PROJECT_NAME:-water-monitor}`:

1. **`backend` (`water-monitor_backend`, `internal: true`)**:
   - Red completamente interna sin salida a internet.
   - Contiene a `db`, `redis`, `minio`, `minio-init`, `app`, `worker`, `beat` y `reverse-proxy`.
   - Garantiza que PostgreSQL, Redis y MinIO nunca queden expuestos a redes externas desde dentro del clúster de contenedores.
2. **`egress` (`water-monitor_egress`)**:
   - Conectada únicamente a `app`, `worker` y `beat`.
   - Permite consultar fuentes externas configuradas en `water_monitor/settings.py`:
     - MEF Datos Abiertos (`https://api.datosabiertos.mef.gob.pe/DatosAbiertos/v1/datastore_search`).
     - INEI GeoPerú ArcGIS (`https://geoservidorperu.minam.gob.pe/arcgis/rest/services/hiroambienplanificacion/elementos_expuestos/MapServer/0`).
     - Planetary Computer STAC/SAS (`https://planetarycomputer.microsoft.com/api/stac/v1` y `/api/sas/v1/sign`).
     - SUNASS GeoSUNASS ArcGIS FeatureServer (solo lectura `GET .../query`: `https://geosunass.sunass.gob.pe/gisserver/rest/services/Hosted/service_f5fafc1370944420ba18d9e682123812_form/FeatureServer/0`) y capas públicas de referencia (`Capa_Distritos`, `Capa_provincias`, `capa_limites_departamentos`) para verificación geográfica de sectores.
3. **`edge` (`water-monitor_edge`)**:
   - Conectada únicamente a `reverse-proxy` para recibir el tráfico HTTP/HTTPS entrante.

**Controles de seguridad de contenedores**:
- Todos los servicios de aplicación y `reverse-proxy` usan `no-new-privileges:true` y `cap_drop: [ALL]`.
- `reverse-proxy` añade únicamente las capacidades mínimas requeridas por Nginx: `NET_BIND_SERVICE`, `CHOWN`, `SETGID`, `SETUID`.
- `app`, `worker` y `beat` montan `/tmp` como `tmpfs` en memoria y corren con `USER app` (UID `10001`). En `docker-compose.prod.yml` añaden `read_only: true` en su sistema de archivos raíz.

### 2.5. Configuración de `entrypoint.sh`, `gunicorn.conf.py`, `reverse-proxy` y Django

- **`docker/entrypoint.sh`**:
  1. Si `WAIT_FOR_DB=1` (por defecto), espera mediante `/dev/tcp/${POSTGRES_HOST}/${POSTGRES_PORT}` hasta `WAIT_FOR_SERVICES_TIMEOUT` segundos (defecto `60`).
  2. Si `WAIT_FOR_REDIS=1` (por defecto), espera mediante `/dev/tcp/${REDIS_HOST}/${REDIS_PORT}`.
  3. Si `RUN_MIGRATIONS=1` (por defecto `0`), ejecuta `python manage.py migrate --noinput`.
  4. Si `COLLECTSTATIC=1` (por defecto `0`), ejecuta `python manage.py collectstatic --noinput`.
  5. Ejecuta `exec "$@"` (o Gunicorn por defecto si no hay argumentos).

- **`docker/gunicorn.conf.py`**:
  - Enlace: `0.0.0.0:${PORT:-8000}`.
  - Workers y concurrencia: `GUNICORN_WORKERS` (por defecto `min(4, (cpu_count * 2) + 1)`, en producción `4`), `GUNICORN_THREADS` (`2`), `GUNICORN_WORKER_CLASS` (`gthread`).
  - Timeouts y reciclaje: `GUNICORN_TIMEOUT` (`120` s), `GUNICORN_GRACEFUL_TIMEOUT` (`30` s), `GUNICORN_KEEPALIVE` (`5` s), `GUNICORN_MAX_REQUESTS` (`1000`), `GUNICORN_MAX_REQUESTS_JITTER` (`100`).
  - Logs a stdout/stderr (`accesslog = "-"`, `errorlog = "-"`, `capture_output = True`).
  - Cabeceras proxy: `forwarded_allow_ips = os.getenv("GUNICORN_FORWARDED_ALLOW_IPS", "*")` y `secure_scheme_headers = {"X-FORWARDED-PROTO": "https"}`.

- **Nginx (`reverse-proxy`)**:
  - En desarrollo (`docker-compose.yml`): escucha en puerto `80` (mapeado a `${PROXY_HOST_PORT:-8080}`), `client_max_body_size 100m`, usa `resolver 127.0.0.11 valid=10s ipv6=off` y `set $water_monitor_app app:8000` para re-resolver el DNS interno de Docker si `app` se recrea. Sirve `/static/` desde `/var/www/static/` y `/media/` desde `/var/www/media/` con `expires 1h`, expone `/nginx-health` (`204`), y hace `proxy_pass` con `proxy_read_timeout 300s` y `proxy_send_timeout 300s`.
  - En producción (`docker-compose.prod.yml`): expone puertos `${HTTP_HOST_PORT:-80}:80` y `${HTTPS_HOST_PORT:-443}:443`. Si `TLS_ENABLED=1` (valor por defecto en prod), redirige HTTP (`80`) a HTTPS (`301`), sirve `/.well-known/acme-challenge/`, monta `${TLS_CERT_DIR:-./secrets/tls}` en `/run/secrets/tls:ro` (`tls.crt` y `tls.key`), habilita `TLSv1.2 TLSv1.3`, cabecera HSTS (`max-age=31536000; includeSubDomains`) y fuerza `X-Forwarded-Proto https`.

- **Enrutamiento y configuración Django (`water_monitor/urls.py`, `water_monitor/settings.py`, `water_monitor/celery.py`)**:
  - Rutas raíz en `water_monitor/urls.py`:
    - `admin/` -> `admin.site.urls`
    - `api/` -> `include("apps.api.urls")`
    - `""` -> `include("apps.dashboard.urls")`
  - Aplicaciones instaladas: `django.contrib.admin`, `auth`, `contenttypes`, `gis`, `sessions`, `messages`, `staticfiles`, `rest_framework`, `django_filters`, `apps.core`, `apps.catalog`, `apps.ingestion`, `apps.analytics`, `apps.api`, `apps.dashboard`.
  - Base de datos: si `DATABASE_URL` inicia con `postgres://`, `postgresql://` o `postgis://`, usa `django.contrib.gis.db.backends.postgis`; de lo contrario cae a `sqlite3` en `data/water_monitor.sqlite3`.
  - Zona horaria e idioma: `LANGUAGE_CODE = "es-pe"`, `TIME_ZONE = "America/Lima"`, `USE_I18N = True`, `USE_TZ = True`.
  - Caché: usa `RedisCache` si `REDIS_URL` está definida, o `LocMemCache` en caso contrario.
  - Colas Celery (`water_monitor/settings.py` y `water_monitor/celery.py`): colas `default`, `ingestion`, `processing`, `analytics`, `exports`. Enrutamiento automático: `apps.ingestion.tasks.*` -> `ingestion`, `apps.analytics.tasks.*` -> `analytics`.
  - Programación Celery Beat: cuando `MEF_SYNC_SCHEDULE_ENABLED` es verdadero (`1`/`true`/`yes`/`on`), registra `sync-mef-daily` (`apps.ingestion.tasks.sync_mef_task`, cada `86400` s) y `sync-geoinvierte-daily` (`apps.ingestion.tasks.sync_geoinvierte_nacional_task`, cada `86400` s). En `docker-compose.yml` su valor por defecto es `0`.

### 2.6. Servidor HTTP/API Rust `v4` (`docker-compose.v4.yml`, `rust/crates/server/`, `rust/crates/olmoearth/`)

El archivo `docker-compose.v4.yml` define el servicio **`rust-api`** sobre las redes externas `${COMPOSE_PROJECT_NAME:-water-monitor}_backend` y `${COMPOSE_PROJECT_NAME:-water-monitor}_edge`:

| Parámetro (`docker-compose.v4.yml`) | Valor / Configuración | Propósito |
| :--- | :--- | :--- |
| **Imagen / Contenedor** | `water-monitor-rust:v4` / `${COMPOSE_PROJECT_NAME:-water-monitor}-rust-v4` | Compilado desde `rust/crates/server/Dockerfile` |
| **Puertos** | `${RUST_V4_PORT:-8082}:8081` (`HOST=0.0.0.0`, `PORT=8081`) | Puerto HTTP del servidor Rust `v4` |
| **Base de datos** | `DATABASE_URL=postgres://...@${POSTGRES_HOST:-db}:${POSTGRES_PORT:-5432}/...`, `DB_MAX_CONNECTIONS=${RUST_DB_MAX_CONNECTIONS:-20}` | Pool `SQLx` directo a PostGIS |
| **Frontend y estáticos** | `WATER_MONITOR_BASE_DIR=/opt/app`, `STATIC_DIR=/opt/app/apps/dashboard/static`, `HOME_TEMPLATE_PATH=/opt/app/frontend/index.html` | Montaje `.:/opt/app:ro` para servir `home.html` y `/static/*` |
| **Logs y salud** | `LOG_FORMAT=${RUST_LOG_FORMAT:-json}`; healthcheck `curl --fail --silent http://127.0.0.1:8081/api/health/` (`15s` / `5s` / `5` reintentos) | Trazabilidad JSON estructurada por petición |
| **Seguridad** | `init: true`, `restart: unless-stopped`, `security_opt: [no-new-privileges:true]`, `cap_drop: [ALL]` | Mínimo privilegio sin capacidades Linux |

**Crates Rust del workspace:**
- **`rust/crates/server/` (`water-monitor-server` `4.0.0`)**: binario `Axum 0.8.9` + `Tokio 1.54.1` + `SQLx 0.8.6` con middlewares de *tracing* JSON (`trace_middleware`), compresión `gzip` (`flate2`, `>= 256` bytes), servicio de `/` (`render_home_html` con `Cache-Control: no-store`), `/static/{*path}` (`ETag` SHA-256 / `304 Not Modified`, `max-age=3600`), 21 rutas en `core_api.rs` y 8 capas GeoJSON en `maps_api.rs`.
- **`rust/crates/olmoearth/` (`0.1.0`)**: crate de paridad OlmoEarth que monta 16 rutas (`/api/olmoearth/*` y `/api/v1/olmoearth/*`), implementa cachés en memoria con TTL de `30 min` (`CACHE_TTL_SECS = 1800`, `FIN_MAP_TTL_SECS = 1800`) y lanza `prewarm_caches` en segundo plano al arrancar `main.rs`.

---

## 3. Manual de reproducción desde cero (sin código previo)

### 3.1. Requisitos de sistema

- **Docker Engine** con soporte para BuildKit (`syntax=docker/dockerfile:1.7`) y **Docker Compose v2** (`docker compose`).
- **Puertos disponibles en el host** (en entorno de desarrollo por defecto): `8080` (reverse-proxy), `5432` (PostgreSQL), `6379` (Redis), `9000` (MinIO API) y `9001` (MinIO Console). En producción (`docker-compose.prod.yml`), los puertos de `db`, `redis` y `minio` no se publican en el host (`ports: !override []`) y solo se exponen `80` y `443`.
- **Acceso a red saliente (egress)** desde el host para descargar imágenes base (`python:3.13-slim-bookworm`, `postgis/postgis:16-3.4`, `redis:7.4-alpine`, `minio/minio:RELEASE.2024-12-18T13-15-44Z`, `minio/mc:latest`, `nginx:1.27-alpine`) y paquetes Debian/PyPI durante el `build`.

### 3.2. Dependencias exactas

#### Librerías de sistema (Debian 12 Bookworm en `Dockerfile`)

- **Etapa de compilación (`builder`)**:
  - `build-essential`
  - `libgdal-dev`
  - `libgeos-dev`
  - `libproj-dev`
  - `libpq-dev`
- **Etapa de ejecución (`runtime`)**:
  - `curl`
  - `libgdal32`
  - `libgeos-c1v5`
  - `libpq5`
  - `libproj25`

#### Paquetes Python (`requirements.txt`)

| Paquete | Versión exacta | Uso principal en el proyecto |
| :--- | :--- | :--- |
| `Django` | `5.2.17` | Framework web, ORM y GeoDjango (`django.contrib.gis`) |
| `djangorestframework` | `3.18.0` | Capa API REST (`rest_framework`) |
| `django-filter` | `25.2` | Backend de filtros para DRF (`django_filters`) |
| `celery` | `5.6.3` | Cola de tareas distribuidas (`worker`) y planificador (`beat`) |
| `redis` | `6.4.0` | Cliente Python para broker/backend de Celery y caché |
| `psycopg[binary]` | `3.3.4` | Adaptador PostgreSQL/PostGIS para Django |
| `boto3` | `1.43.83` | Cliente S3 compatible con MinIO |
| `gunicorn` | `23.0.0` | Servidor WSGI de aplicación (`gthread`) |
| `requests` | `2.34.2` | Cliente HTTP para APIs externas (MEF, GeoPerú, STAC) |
| `openpyxl` | `3.1.5` | Lectura/escritura de archivos Excel (`.xlsx`) |
| `pandas` | `2.3.3` | Procesamiento tabular de datos e ingestas |
| `rasterio` | `1.4.4` | Lectura de datos raster/GRIB (GDAL) |
| `Shapely` | `2.2.0` | Operaciones geométricas vectoriales en Python |

### 3.3. Tabla completa de variables de entorno (`.env`)

> [!IMPORTANT]
> Como indica `.env.example`, las contraseñas usadas dentro de `DATABASE_URL` (`POSTGRES_PASSWORD`) y `CELERY_BROKER_URL`/`CELERY_RESULT_BACKEND` (`REDIS_PASSWORD`) deben ser **URL-safe** (letras, números, `-`, `_` o `.`) o estar debidamente URL-encoded.

#### Variables generales y de Django

| Variable | Por defecto (`docker-compose.yml` / `.env.example`) | Obligatoria | Descripción |
| :--- | :--- | :--- | :--- |
| `COMPOSE_PROJECT_NAME` | `water-monitor` | No | Prefijo para nombres de redes y volúmenes Docker |
| `PYTHON_VERSION` | `3.13` | No | Versión de la imagen base `python:${PYTHON_VERSION}-slim-bookworm` |
| `DJANGO_SETTINGS_MODULE` | `water_monitor.settings` | No | Módulo de configuración Django |
| `DJANGO_SECRET_KEY` | *(sin defecto en Compose)* | **Sí** (`:?`) | Clave criptográfica de Django |
| `DJANGO_DEBUG` | `0` | No | Modo debug (`0` en producción, `1` solo desarrollo local) |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | En prod **Sí** (`:?`) | Lista separada por comas de hosts permitidos |
| `CSRF_TRUSTED_ORIGINS` | `http://localhost:8080` | No | Orígenes confiables para CSRF (separados por comas) |
| `LOG_LEVEL` | `INFO` | No | Nivel de logging raíz de Django |

#### Variables de base de datos (PostgreSQL / PostGIS)

| Variable | Por defecto | Obligatoria | Descripción |
| :--- | :--- | :--- | :--- |
| `POSTGRES_DB` | `water_monitor` (en `.env.example`) | **Sí** (`:?`) | Nombre de la base de datos |
| `POSTGRES_USER` | `water_monitor` (en `.env.example`) | **Sí** (`:?`) | Usuario de PostgreSQL |
| `POSTGRES_PASSWORD` | *(sin defecto en Compose)* | **Sí** (`:?`) | Contraseña URL-safe de PostgreSQL |
| `POSTGRES_HOST` | `db` | No | Host del servicio PostgreSQL |
| `POSTGRES_PORT` | `5432` | No | Puerto interno de PostgreSQL |
| `POSTGRES_HOST_PORT` | `5432` | No | Puerto publicado en host (deshabilitado en prod) |
| `DB_CONN_MAX_AGE` | `60` | No | Duración máxima en segundos de conexiones persistentes |
| `DATABASE_URL` | `postgis://${POSTGRES_USER}:${POSTGRES_PASSWORD}@${POSTGRES_HOST}:${POSTGRES_PORT}/${POSTGRES_DB}` | Calculada en Compose | Cadena de conexión GeoDjango PostGIS |

#### Variables de Redis y Celery

| Variable | Por defecto | Obligatoria | Descripción |
| :--- | :--- | :--- | :--- |
| `REDIS_PASSWORD` | *(sin defecto en Compose)* | **Sí** (`:?`) | Contraseña URL-safe de Redis (`--requirepass`) |
| `REDIS_HOST` | `redis` | No | Host del servicio Redis |
| `REDIS_PORT` | `6379` | No | Puerto interno de Redis |
| `REDIS_HOST_PORT` | `6379` | No | Puerto publicado en host (deshabilitado en prod) |
| `CELERY_APP` | `water_monitor` | No | Módulo de la aplicación Celery |
| `CELERY_BROKER_URL` | `redis://:${REDIS_PASSWORD}@${REDIS_HOST}:${REDIS_PORT}/0` | Calculada en Compose | Broker Redis (DB 0) |
| `CELERY_RESULT_BACKEND` | `redis://:${REDIS_PASSWORD}@${REDIS_HOST}:${REDIS_PORT}/1` | Calculada en Compose | Backend de resultados Redis (DB 1) |
| `CELERY_LOG_LEVEL` | `INFO` | No | Nivel de log para `worker` y `beat` |
| `CELERY_CONCURRENCY` | `2` (`4` en prod) | No | Número de procesos concurrentes del `worker` |
| `CELERY_QUEUES` | `ingestion,processing,analytics,exports` | No | Colas atendidas por el `worker` |
| `MEF_SYNC_SCHEDULE_ENABLED` | `0` | No | `1` habilita tareas diarias MEF/GeoInvierte en `beat`; `0` las desactiva |

#### Variables de almacenamiento MinIO / S3

| Variable | Por defecto | Obligatoria | Descripción |
| :--- | :--- | :--- | :--- |
| `MINIO_ROOT_USER` | *(sin defecto en Compose)* | **Sí** (`:?`) | Usuario administrador de MinIO (usado por `minio` y `minio-init`) |
| `MINIO_ROOT_PASSWORD` | *(sin defecto en Compose)* | **Sí** (`:?`) | Contraseña administrador de MinIO |
| `MINIO_ACCESS_KEY` | *(sin defecto en Compose)* | **Sí** (`:?`) | Clave de acceso S3 (se mapea también a `AWS_ACCESS_KEY_ID`) |
| `MINIO_SECRET_KEY` | *(sin defecto en Compose)* | **Sí** (`:?`) | Clave secreta S3 (se mapea también a `AWS_SECRET_ACCESS_KEY`) |
| `MINIO_BUCKET` | `water-monitor` | No | Nombre del bucket S3 (se mapea a `AWS_STORAGE_BUCKET_NAME`) |
| `MINIO_REGION` | `us-east-1` | No | Región S3 |
| `MINIO_ENDPOINT` | `http://minio:9000` | No | URL interna S3 (se mapea a `AWS_S3_ENDPOINT_URL`) |
| `MINIO_API_HOST_PORT` | `9000` | No | Puerto API S3 publicado en host (deshabilitado en prod) |
| `MINIO_CONSOLE_HOST_PORT` | `9001` | No | Puerto consola web MinIO publicado en host (deshabilitado en prod) |

#### Variables de ejecución, Gunicorn, Proxy, TLS y fuentes externas

| Variable | Por defecto | Obligatoria | Descripción |
| :--- | :--- | :--- | :--- |
| `PORT` | `8000` | No | Puerto interno de escucha de Gunicorn en `app` |
| `HEALTHCHECK_MODE` | `tcp` | No | Modo de `docker/healthcheck.sh`: `tcp` o `http` |
| `HEALTHCHECK_TIMEOUT` | `5` | No | Timeout en segundos para modo `http` del healthcheck |
| `HEALTHCHECK_URL` | `http://127.0.0.1:${PORT}/api/health/` | No | URL usada cuando `HEALTHCHECK_MODE=http` |
| `WAIT_FOR_DB` | `1` | No | `1` espera disponibilidad TCP de PostgreSQL en `entrypoint.sh` |
| `WAIT_FOR_REDIS` | `1` | No | `1` espera disponibilidad TCP de Redis en `entrypoint.sh` |
| `WAIT_FOR_SERVICES_TIMEOUT` | `60` | No | Timeout máximo en segundos de espera en `entrypoint.sh` |
| `RUN_MIGRATIONS` | `0` | No | `1` ejecuta `manage.py migrate --noinput` al arrancar `app` |
| `COLLECTSTATIC` | `0` | No | `1` ejecuta `manage.py collectstatic --noinput` al arrancar `app` |
| `GUNICORN_WORKERS` | `min(4, 2*CPU+1)` (`4` en prod) | No | Número de workers Gunicorn |
| `GUNICORN_THREADS` | `2` | No | Hilos por worker (`gthread`) |
| `GUNICORN_WORKER_CLASS` | `gthread` | No | Clase de worker Gunicorn |
| `GUNICORN_TIMEOUT` | `120` | No | Timeout de petición Gunicorn en segundos |
| `GUNICORN_GRACEFUL_TIMEOUT` | `30` | No | Timeout de apagado elegante |
| `GUNICORN_KEEPALIVE` | `5` | No | Keep-alive HTTP en segundos |
| `GUNICORN_MAX_REQUESTS` | `1000` | No | Peticiones máximas antes de reciclar worker |
| `GUNICORN_MAX_REQUESTS_JITTER` | `100` | No | Jitter aleatorio para reciclaje de workers |
| `GUNICORN_PRELOAD_APP` | `0` | No | `1` precarga la app antes de hacer fork de workers |
| `GUNICORN_FORWARDED_ALLOW_IPS` | `*` | No | IPs de proxy confiables para cabeceras `X-Forwarded-*` |
| `PROXY_HOST_PORT` | `8080` | No | Puerto del `reverse-proxy` en desarrollo |
| `TLS_ENABLED` | `0` (`.env.example`) / `1` (prod) | No | Habilita HTTPS (`443`) y redirección HTTP->HTTPS en `docker-compose.prod.yml` |
| `TLS_CERT_DIR` | `./secrets/tls` | No | Directorio del host con `tls.crt` y `tls.key` |
| `HTTP_HOST_PORT` / `HTTPS_HOST_PORT` | `80` / `443` | No | Puertos publicados en producción |
| `T2_POSTGIS_ENABLED` | `True` | No | Habilita lecturas geométricas T2 desde PostGIS |
| `T2_GEOJSON_FALLBACK_ENABLED` | `True` | No | Habilita respaldo temporal de compatibilidad GeoJSON |
| `MEF_RESOURCE_ID` | `f9cc4ba0-931a-4b70-86c9-eacbd8c68596` | No | ID de recurso en Datos Abiertos MEF |
| `MEF_ENDPOINT` | `https://api.datosabiertos.mef.gob.pe/DatosAbiertos/v1/datastore_search` | No | Endpoint API MEF |
| `INEI_GEOPERU_ARCGIS_URL` | `https://geoservidorperu.minam.gob.pe/arcgis/rest/services/hiroambienplanificacion/elementos_expuestos/MapServer/0` | No | Servicio ArcGIS GeoPerú (CCPP) |
| `LANDSAT_STAC_ENDPOINT` | `https://planetarycomputer.microsoft.com/api/stac/v1` | No | Endpoint STAC Planetary Computer |
| `PLANETARY_COMPUTER_SAS_ENDPOINT` | `https://planetarycomputer.microsoft.com/api/sas/v1/sign` | No | Endpoint de firma SAS Planetary Computer |

### 3.4. Secuencia exacta de inicialización

#### Entorno de desarrollo (o despliegue inicial estándar)

1. **Crear y configurar `.env`** a partir de `.env.example`, reemplazando todos los valores `CHANGE_ME_*`:
   ```bash
   cp .env.example .env
   ```
2. **Validar la definición de Compose** (equivalente a `make config`):
   ```bash
   docker compose --env-file .env config --quiet
   ```
3. **Construir la imagen única `water-monitor-app:latest`** (equivalente a `make build`):
   ```bash
   docker compose --env-file .env build app
   ```
4. **Iniciar los servicios base de datos y almacenamiento** (`db`, `redis`, `minio`, `minio-init`). `minio-init` espera a que `minio` esté saludable, crea el bucket `${MINIO_BUCKET}`, bloquea acceso anónimo (`mc anonymous set none`) y habilita versionado (`mc version enable`):
   ```bash
   docker compose --env-file .env up -d db redis minio minio-init
   ```
5. **Ejecutar migraciones de base de datos** (equivalente a `make migrate`; aplica la cadena lineal `0001_initial.py` .. `0011_impacto_saneado_interrupciones.py` en `apps/catalog/migrations/`):
   ```bash
   docker compose --env-file .env run --rm --no-deps app python manage.py migrate
   ```
6. **Recolectar archivos estáticos** en el volumen `app_static` (equivalente a `make collectstatic`):
   ```bash
   docker compose --env-file .env run --rm app python manage.py collectstatic --noinput
   ```
7. **Levantar aplicación, worker, beat y reverse-proxy**:
   ```bash
   docker compose --env-file .env up -d app worker beat reverse-proxy
   ```
   La aplicación queda accesible en `http://localhost:8080` (o `${PROXY_HOST_PORT}`).

#### Cargas operativas iniciales documentadas (`docs/deployment.md` y `Makefile`)

Una vez levantados los servicios, los comandos operativos estándar para poblar datos maestros son:

- Cargar centros poblados desde GeoPerú:
  ```bash
  docker compose --env-file .env run --rm app python manage.py load_inei_geoperu --page-size 1000
  ```
- Sincronización nacional de inversiones MEF (`make sync-mef`):
  ```bash
  docker compose --env-file .env run --rm app python manage.py sync_inversiones_mef
  ```
- Generar la relación espacial inversiones–centros poblados:
  ```bash
  docker compose --env-file .env run --rm app python manage.py link_inversiones_centros_poblados --scope-key <scope_key>
  ```
- Otros comandos disponibles en `Makefile`: `make load-centros` (`load_centros_poblados`), `make load-censo` (`load_censo_2017`), `make ps`, `make logs`, `make scale-worker WORKERS=N`.

#### Pipeline operativo de interrupciones SUNASS (`v3.1.0-stable`)

Para poblar y conciliar los datos de interrupciones de servicio desde GeoSUNASS sobre PostGIS (sin modificar las geometrías T2):

```bash
# 1. Ingesta solo lectura desde GeoSUNASS (por defecto desde 2024-01-01; soporta --incremental)
docker compose --env-file .env run --rm app python manage.py import_t2_interrupciones

# 2. Verificación geográfica de polígonos por sector contra límites de referencia (--dry-run por defecto)
docker compose --env-file .env run --rm app python manage.py verificar_geo_sectores_interrupciones --aplicar

# 3. Conciliación espacial sector -> unidades T2 (t2-n1 y t2-n1_5 en ESRI:102033)
docker compose --env-file .env run --rm app python manage.py conciliar_interrupciones_t2

# 4. Saneamiento aditivo y reversible de conexiones x duración (catalog_interrupcionimpactosaneado)
docker compose --env-file .env run --rm app python manage.py sanear_impacto_interrupciones
```

#### Despliegue en producción (`docker-compose.prod.yml`)

En producción se aplica el archivo override `docker-compose.prod.yml` junto con certificados TLS (`tls.crt` y `tls.key`) montados en `TLS_CERT_DIR`:

```bash
docker compose --env-file .env -f docker-compose.yml -f docker-compose.prod.yml config --quiet
docker compose --env-file .env -f docker-compose.yml -f docker-compose.prod.yml build app worker beat
docker compose --env-file .env -f docker-compose.yml -f docker-compose.prod.yml up -d
```

> [!WARNING]
> Según `docs/deployment.md`, para un despliegue productivo real se deben usar secretos externos (sin reutilizar valores de `.env.example`), configurar HTTPS (`TLS_ENABLED=1`), y quedan como requisitos operativos externos la automatización de respaldos PostgreSQL, políticas de retención S3/MinIO y separación de usuarios IAM de MinIO.

### 3.5. Verificación de estado y Healthchecks

Cada servicio declara un `healthcheck` nativo en `docker-compose.yml` (y en `Dockerfile` / `docker-compose.prod.yml`):

| Servicio | Comando de verificación | Intervalo | Timeout | Reintentos | Start period |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`db`** | `pg_isready -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -h 127.0.0.1` | `10s` | `5s` | `10` | `20s` |
| **`redis`** | `redis-cli -a "${REDIS_PASSWORD}" --no-auth-warning ping \| grep -q PONG` | `10s` | `5s` | `10` | `10s` |
| **`minio`** | `curl --fail --silent http://127.0.0.1:9000/minio/health/live` | `10s` | `5s` | `10` | `20s` |
| **`app`** | `/usr/local/bin/healthcheck.sh` (modo `tcp` a `127.0.0.1:${PORT}` o modo `http` a `/api/health/`) | `15s` (`30s` en `Dockerfile`) | `10s` | `10` (`3` en `Dockerfile`) | `30s` (`45s` en `Dockerfile`) |
| **`worker`** | `celery --app ${CELERY_APP:-water_monitor} inspect ping --timeout=5 \| grep -q pong` | `30s` | `15s` | `5` | `45s` |
| **`beat`** | `python -c 'import os; os.kill(1, 0)'` | `30s` | `5s` | `5` | `30s` |
| **`reverse-proxy`** (dev) | `wget --quiet --spider http://127.0.0.1/nginx-health` | `15s` | `5s` | `5` | `15s` |
| **`reverse-proxy`** (prod) | Si `TLS_ENABLED=1`: `wget --no-check-certificate --quiet --spider https://127.0.0.1/nginx-health`; si no: HTTP | `15s` | `5s` | `5` | `20s` |

Para verificar el estado completo de los contenedores tras el arranque:

```bash
docker compose --env-file .env ps
```
