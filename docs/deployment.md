# Despliegue y Operación (`v4.1`)

La plataforma opera con una **arquitectura híbrida sin MinIO ni servidor web Django**:

| Servicio | Archivo Compose | Rol |
| --- | --- | --- |
| `db` (`postgis/postgis:16-3.4`) | `docker-compose.yml` | Base geoespacial única (CCPP, Censo 2017, inversiones MEF, geometrías T2, lluvias, interrupciones). |
| `redis` (`redis:7.4-alpine`) | `docker-compose.yml` | Broker y backend de resultados de Celery. |
| `worker` (`Dockerfile`) | `docker-compose.yml` | Celery worker (`default,ingestion,processing`) y ejecutor de comandos `manage.py`. |
| `beat` (`Dockerfile`) | `docker-compose.yml` | Celery Beat para sincronizaciones programadas (MEF, GeoInvierte, CPC, CHIRPS, ECMWF/GFS, interrupciones). |
| `rust-api` (`rust/Dockerfile`) | `docker-compose.v4.yml` | Servidor HTTP/API en Rust (`Axum + Tokio + SQLx`) expuesto en `:8082` (`-> :8081`). |

## Preparación inicial

```bash
cp .env.example .env
# Reemplaza todos los valores CHANGE_ME en .env
make config-example
```

## Desarrollo local

```bash
# 1. Levantar PostGIS, Redis, Celery worker y beat
make up

# 2. Aplicar migraciones de esquema
make migrate

# 3. Construir y levantar el servidor HTTP/API Rust (:8082)
make rust-up
```

Verificación rápida:

```bash
curl -sf http://127.0.0.1:8082/api/health/
```

## Carga de datos institucionales

```bash
# Centros poblados y Censo 2017
docker compose --env-file .env run --rm worker python manage.py load_inei_geoperu --page-size 1000
docker compose --env-file .env run --rm worker python manage.py load_censo_2017_excel --file /opt/app/data/local/BD_censo2017.xlsx

# Inversiones MEF
make sync-mef

# Exportar caché GeoJSON T2 desde PostGIS (si se usa fallback en disco)
docker compose --env-file .env run --rm worker python manage.py export_t2_forma_geojson --out /opt/app/data/mapa_t2
```

## Producción

El override `docker-compose.prod.yml` elimina los puertos expuestos de PostgreSQL y Redis, activa `restart: always` y monta los contenedores Python en modo solo lectura:

```bash
make prod-build
make prod-up
make rust-up
```

Variables recomendadas en producción (`.env`):
- `DJANGO_DEBUG=0`
- `CELERY_SYNC_SCHEDULE_ENABLED=1`
- `CELERY_CONCURRENCY=4`
- `RUST_LOG_FORMAT=json`
- `MAPTILER_API_KEY` (opcional; restringida por dominio en MapTiler; si queda vacía el mapa usa OpenStreetMap).

Publica `:8082` únicamente detrás de un reverse proxy TLS (Nginx/Caddy/Traefik) con HTTPS habilitado.

## Respaldos PostGIS

```bash
docker compose --env-file .env exec -T db \
  pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB" > backup_water_monitor.dump
```
