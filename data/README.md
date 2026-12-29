# Datos y Activos Territoriales (`data/`)

Este directorio separa los activos cartográficos livianos necesarios en tiempo de ejecución de los insumos pesados o regenerables desde PostGIS.

## 1. Versionado en Git (`data/olmoearth/`)

Activos leídos en tiempo de ejecución por `rust_olmoearth` (todos por debajo de 35 MB para mantener el repositorio compatible con GitHub sin LFS):

- `data/olmoearth/resultados_voronoi/`:
  - `macros_olmoearth.geojson` / `macros_olmoearth.mapa.geojson`
  - `regiones_olmoearth.geojson` / `regiones_olmoearth.mapa.geojson`
  - `provincias_olmoearth.geojson` / `provincias_olmoearth.mapa.geojson`
  - `ejes_olmoearth.geojson` / `ejes_olmoearth.mapa.geojson`
  - `voronoi_ccpp_ejes_olmoearth.geojson` / `voronoi_ccpp_ejes_olmoearth.mapa.geojson`
  - `ccpp_puntos.geojson`
  - `resultado_voronoi_olmoearth.json`
  - `voronoi_capturados_por_celda.json`
- `data/olmoearth/diagnostico_extra/`:
  - `features_distrito.csv`
  - `diagnostico_eje.csv`

Además, la tabla de referencia de viviendas por EPS utilizada por el ETL diario de interrupciones vive junto a su módulo en `backend/apps/catalog/data/referencia_viviendas_eps_inei2017.json`.

## 2. Generado localmente / fuera de Git (`data/mapa_t2/`)

Ignorado por `.gitignore` debido a su tamaño (~230 MB, principalmente `n2.geojson` de ~160 MB). En un entorno operativo con PostGIS cargado, `rust-api` consulta primero PostGIS (`T2_POSTGIS_ENABLED=1`) y usa `data/mapa_t2/` como caché/fallback GeoJSON y para `inversiones_nodo.json`.

Para regenerar `n1.geojson`, `n1_5.geojson`, `n2.geojson` e `indice.json` desde PostGIS:

```bash
docker compose --env-file .env run --rm worker \
  python manage.py export_t2_forma_geojson --out /opt/app/data/mapa_t2
```

Para generar `inversiones_nodo.json` a partir de las salidas del pipeline LLM (`scripts/fichas_llm/`):

```bash
python scripts/fichas_llm/asignar_nodos.py --datos data/mapa_t2
```

## 3. Insumos locales pesados (`data/local/` y raíz local)

Ignorados por `.gitignore`. Aquí se pueden almacenar localmente (sin versionar en Git):
- Paquetes Colab/T2 (`data/local/t2_colab/`: `t2_paquete.zip`, `decisiones_t2.csv`, `n2_a_n15_final.csv`).
- Insumos censales INEI 2017 (`BD_censo2017.xlsx`, `cpv2017_*.dta`, `DISTRITO.geojson`).
- Exportaciones ad-hoc (`data/local/exports/`).
