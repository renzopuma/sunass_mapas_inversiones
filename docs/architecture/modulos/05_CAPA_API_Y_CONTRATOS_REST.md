# Módulo 05 — Capa API y Contratos REST (`v4`)

> **Versión de contrato OlmoEarth (`API_VERSION`)**: `20261102-06` (`rust/crates/olmoearth/src/common.rs` · paridad con `apps/api/olmoearth_common.py`)  
> **Runtime activo (`v4`)**: Servidor **Rust (`rust/crates/server/` `4.0.0` + `rust/crates/olmoearth/` `0.1.0`)** sobre **`Axum 0.8.9` + `Tokio 1.54.1` + `SQLx 0.8.6`** (`docker-compose.v4.yml`, puerto `:8082` → `:8081`), que expone **45 endpoints** (`21` en `core_api.rs`, `8` en `maps_api.rs` y `16` en `rust/crates/olmoearth/src/lib.rs`) con total paridad de contrato frente a `apps/api/urls.py`.

---

## 1. Guía para lectores no técnicos

### ¿Qué es una API?
Una **API** (Interfaz de Programación de Aplicaciones) funciona como una ventanilla de consultas estandarizada entre el servidor que almacena los datos (PostgreSQL/PostGIS y artefactos geográficos) y las aplicaciones que los muestran (el mapa web, el panel ejecutivo, o scripts de análisis). En lugar de descargar bases de datos completas, el navegador o cliente envía una pregunta concreta por dirección web (URL) y el servidor responde con un paquete de texto estructurado (**JSON** o **GeoJSON** para mapas, y **CSV** para descargas tabulares).

### ¿Qué tipo de preguntas responde este servidor?
La API del Observatorio de Inversiones y Riesgo Hídrico SUNASS responde seis grandes familias de preguntas:

1. **¿Qué territorios existen y cómo se dibujan en el mapa? (Capas del mapa)**  
   Entrega los polígonos y puntos de macros regiones, departamentos, provincias, distritos, centros poblados (CCPP), cuencas hidrográficas, ejes OlmoEarth, celdas Voronoi y la jerarquía territorial **T-v2** (`N1`, `N1.5`, `N2`).
2. **¿Cómo está un territorio hoy? (Fichas territoriales y KPIs)**  
   Resume población, cantidad de centros poblados (urbanos, pequeñas ciudades, rurales), brechas censales de agua y saneamiento (INEI 2017), cartera de inversiones y estado de lluvias en un único bloque jerárquico con desglose de subunidades hijas.
3. **¿Qué proyectos de inversión existen y a qué comunidades atienden? (Carteras de proyectos y vínculos)**  
   Permite buscar proyectos del MEF (Invierte.pe / SSI), consultar su presupuesto (costo actualizado, PIM, devengado, avance financiero), identificar al prestador responsable de Operación y Mantenimiento (`EPS`, `UGM`, `ATM`, `JASS`, municipalidad) y verificar qué centros poblados se vinculan con cada obra según una escalera de evidencia (**Niveles A, B, C y D**).
4. **¿Cuánto ha llovido recientemente frente a lo normal? (Lluvias pasadas / Monitor)**  
   Publica series diarias y acumulados móviles de `1`, `7`, `15` y `30` días por unidad territorial T-v2, comparados contra su línea base histórica mediante anomalía porcentual y el Índice Estandarizado de Precipitación empírico (**SPI**), cruzando las alertas con población e inversiones expuestas.
5. **¿Cuánto podría llover en los próximos días? (Lluvias futuras / Pronóstico)**  
   Entrega pronósticos a `+1`, `+3`, `+7` y `+15` días empalmados con el último corte observado (`1d`, `7d`, `15d`) para mostrar continuidad entre lo observado y lo proyectado.
6. **¿Dónde y con qué gravedad se interrumpe el servicio de agua y saneamiento? (Interrupciones SUNASS)**  
   Expone la matriz 5×5 de gravedad (`duración × conexiones afectadas`) sobre eventos reportados por SUNASS (base saneada o cruda), con resumen en las 5 macrorregiones (`Norte`, `Centro`, `Sur`, `Oriente`, `Lima`) y drilldown territorial hasta niveles `N1`/`N1.5` mediante conciliación geoespacial (`SectorConciliacion`).

---

## 2. Convenciones transversales, cabeceras HTTP, caché y manejo de errores

### 2.1 Decorador `olmoearth_view` y cabeceras HTTP
Todos los endpoints bajo `/api/olmoearth/*` y `/api/v1/olmoearth/*` están envueltos por `@olmoearth_view` (`apps/api/olmoearth_common.py`):

| Aspecto | Comportamiento exacto |
|---|---|
| Métodos permitidos | `GET`, `HEAD`, `OPTIONS`. Cualquier otro método responde `405 Method Not Allowed` (`HttpResponseNotAllowed(["GET", "HEAD", "OPTIONS"])`) con `X-API-Version` y `Access-Control-Allow-Origin: *`. |
| Preflight `OPTIONS` | Responde `204 No Content` con `Allow: GET, HEAD, OPTIONS`. |
| CORS | `Access-Control-Allow-Origin: *`, `Access-Control-Allow-Methods: GET, HEAD, OPTIONS`, `Access-Control-Allow-Headers: Content-Type, Authorization, If-None-Match, X-API-Version`. |
| Versión de API | Cabecera `X-API-Version: 20261102-06` en todas las respuestas (incluyendo errores y `204`/`304`). |
| Negociación de caché (`ETag`) | `_response()` y `olmoearth_layer()` calculan `etag = hashlib.sha256(body).hexdigest()[:24]` (JSON compacto `separators=(",", ":")`). Si `If-None-Match` (quitando comillas `"`) coincide con `etag`, devuelve `304 Not Modified`. En otro caso devuelve `ETag: "<etag>"` y `Cache-Control: no-cache`. |
| Errores OlmoEarth | `_json_error(detail, status=400, **extra)` devuelve JSON `{"detail": "...", ...}` con códigos `400`, `404`, `500` o `503` según el caso. |

### 2.2 Endpoints clásicos (`apps/api/views.py` y `views_lote.py`)
Los endpoints clásicos usan `@require_GET` (solo `GET`, `405` en otros métodos) y `JsonResponse` / `HttpResponse`:
- Paginación estándar (`page_params`): `limit` por defecto `50` (máximo `MAX_PAGE_SIZE = 100`, mínimo `1`), `offset` por defecto `0` (mínimo `0`). Si `limit` u `offset` no son enteros válidos, retorna silenciosamente `(default, 0)` (salvo `priorizacion_list` y `priorizacion_geojson`, que devuelven `400` con `{"detail": "Invalid limit or offset parameter."}`).
- Límite de mapas clásicos: `MAX_MAP_FEATURES = 5000`.
- `ccpp_choropleth_geojson` fuerza `Cache-Control: no-store`.
- `territorio_analytics` y `territorio_lote_analytics` devuelven errores con llave `{"error": "..."}` (a diferencia del resto, que usa `{"detail": "..."}`).

### 2.3 Estrategia de caché y compresión en servidor (`v4` Rust + referencia Django)

En **`v4`**, `rust_server` y `rust_olmoearth` implementan caché en memoria de proceso y compresión HTTP nativa sin requerir Redis para lecturas web:

| Mecanismo (`v4` Rust) | Dónde se aplica | Alcance / TTL |
|---|---|---|
| **Cachés en memoria TTL 30 min** (`CACHE_TTL_SECS = 1800`) | `rust/crates/olmoearth/src/handlers.rs` (`olmoearth_metadata`, `olmoearth_layer`, `olmoearth_executive` / nodos T2) | `1800` s (30 min) en memoria de proceso |
| **Mapa financiero TTL 30 min** (`FIN_MAP_TTL_SECS = 1800`) | `rust/crates/olmoearth/src/inversiones.rs` | `1800` s (30 min) en memoria de proceso |
| **Precalentamiento al arranque** (`prewarm_caches`) | `rust/crates/server/src/main.rs` (`tokio::spawn`) → `rust_olmoearth::handlers::prewarm_caches` | Precarga metadatos y capas frecuentes al iniciar el proceso |
| **Compresión `gzip` HTTP** (`gzip_middleware`) | `rust/crates/server/src/lib.rs` (`flate2`) | Comprime respuestas `>= 256` bytes si `Accept-Encoding: gzip` |
| **Estáticos con `ETag` + `304`** (`static_handler`) | `rust/crates/server/src/frontend.rs` (`/static/{*path}`) | `ETag` SHA-256, `If-None-Match` → `304 Not Modified`, `Cache-Control: public, max-age=3600` |

*Referencia legada Django (`apps/api/`, mantenida para paridad en tests unitarios):*
| Mecanismo | Dónde se aplica | Alcance / TTL |
|---|---|---|
| Django `cache` (`omnibox:cp:<md5>`) | `centro_poblado_list` cuando `search` no está vacío y `limit <= 20` | TTL `300` s (5 min), respaldado por `@lru_cache(maxsize=256)` (`_omnibox_cp_cached`). |
| Django `cache` (`omnibox:proj:<md5>`) | `project_list` cuando `search` no está vacío y `limit <= 20` | TTL `300` s (5 min), respaldado por `@lru_cache(maxsize=256)` (`_omnibox_projects_cached`). |
| Django `cache` (`dept_summary_v6_<md5>`) | `department_summary_analytics` | TTL `86400` s (24 h) por combinación ordenada de parámetros query. |
| `@lru_cache(maxsize=1024)` | `_cached_layer_payload` (capas no-T2), `_cached_enriched_node_inversiones` | En memoria de proceso. |
| `@lru_cache(maxsize=256)` | `_cached_t2_layer_payload` | Clave incluye `geometry_version` activa de PostGIS para evitar servir geometrías obsoletas. |
| `@lru_cache(maxsize=512)` | `_cached_filtered_inversiones` | Se omite automáticamente cuando `connection.in_atomic_block` o `T2_POSTGIS_ENABLED=False`. |
| `@lru_cache(maxsize=32)` / `(maxsize=8)` | `_cached_node_population`, `_dept_projects_financial_map`, `_cached_level_investments`, `_t2_metadata_source` | En memoria de proceso. |

---

## 3. Catálogo completo de endpoints

Todos los endpoints están definidos en `apps/api/urls.py` bajo el prefijo `/api/` de `water_monitor/urls.py`.

### 3.1 Salud, territorios, centros poblados y cuencas (`views.py`)

| Ruta exacta | Método(s) | Parámetros Query (tipo, default, validación) | Descripción |
|---|---|---|---|
| `GET /api/health/` | `GET` | Ninguno | Verifica conectividad DB (`SELECT 1`). `200` `{"status":"ok","database":"ok"}` o `503` `{"status":"error","database":"..."}`. |
| `GET /api/territorios/departamentos/` | `GET` | Ninguno | Lista ordenada de nombres de departamentos (`AdministrativeUnit` nivel `DEPARTMENT`). |
| `GET /api/territorios/provincias/` | `GET` | `departamento` (`str`, opcional) | Lista ordenada de provincias; si se indica `departamento`, filtra por `parent__name__iexact` (con fallback a `InvestmentProject`). |
| `GET /api/centros-poblados/` | `GET` | `limit` (`int`, default `50`, `1..100`), `offset` (`int`, default `0`, `>=0`), `search` (`str`, busca en `nombre`, `codigo_inei`, `ubigeo`), `departamento` (`str`), `provincia` (`str`), `distrito` (`str`), `tipo` (`str`), `with_censo` (`"1"\|"true"\|"yes"`) | Listado paginado de CCPP (`include_censo=False`). Activa caché omnibox si `search` y `limit <= 20`. |
| `GET /api/centros-poblados/<codigo_inei>/` | `GET` | Ninguno | Ficha completa del CCPP: datos base, `censo_2017`, `indicators`, `coverage_geojson`, `vinculos` y asignación T-v2 (`t2_assignment`, `n1_id`, `n1_5_id`, `n2_id`). `404` si no existe. |
| `GET /api/centros-poblados/<codigo_inei>/indicadores/` | `GET` | `code` (`str`, minúsculas), `date_from` o `from` (`YYYY-MM-DD`), `date_to` o `to` (`YYYY-MM-DD`), `limit` (`int`, default `100`, `1..100`), `offset` (`int`, default `0`) | Serie de `IndicatorValue` del CCPP. `400` si fecha inválida (`YYYY-MM-DD`). |
| `GET /api/centros-poblados/<codigo_inei>/prioridad/` | `GET` | Ninguno | Puntaje y desglose de prioridad multicriterio (`priority_for_cp`). `404` si no existe. |
| `GET /api/centros-poblados/<codigo_inei>/proyectos/` | `GET` | Ninguno | Proyectos activos vinculados al CCPP (`codigo_inversion`, `nombre`, `estado`, ubicación, `costo_actualizado`, `avance_ejecucion`, `nivel`, `funcion`). |
| `GET /api/cuencas/` | `GET` | `limit` (`int`, default `50`, `1..100`), `offset` (`int`, default `0`) | Listado paginado de cuencas (`id`, `codigo_hydrosheds`, `nombre`, `nivel`, `demanda_futura`, `oferta_futura`, `bivar_cls`). |

### 3.2 Proyectos de inversión MEF (`views.py`)

Los endpoints de listado/resumen/exportación/mapa de proyectos comparten `filtered_projects(request)`, que **por defecto** restringe a inversiones de Agua y Saneamiento (`funcion="SANEAMIENTO"` o palabras clave en `nombre`), salvo que se envíe `funcion=ALL` o una función específica.

| Ruta exacta | Método(s) | Parámetros Query (tipo, default, validación) | Descripción |
|---|---|---|---|
| `GET /api/proyectos/` | `GET` | `limit` (`1..100`, default `50`), `offset` (`>=0`, default `0`), `search` (`str`: CUI, nombre, entidad, SNIP, ubigeo), `departamento`, `provincia`, `distrito`, `nivel`, `estado`, `funcion` (`"ALL"` desactiva filtro saneamiento), `operador` (`EPS\|JASS\|ATM\|MUNICIPAL\|MUNICIPALIDAD\|NACIONAL\|MVCS`), `cierre` (`SI\|CON_CIERRE\|CERRADO\|NO\|SIN_CIERRE\|EN_EJECUCION`), `avance_min` (`float`), `avance_max` (`float`), `only_geo` (`1\|true\|yes\|on`) | Listado paginado de proyectos activos (`project_dict`, incluye `operador` D.L. 1280, `mef` y `raw_payload`). Caché omnibox si `search` y `limit <= 20`. |
| `GET /api/proyectos/resumen/` | `GET` | Mismos filtros que `GET /api/proyectos/` | Agregado SQL único: `total`, `local`, `regional`, `national`, `eps_count`, `jass_count`, `cierre_count`, `con_coordenadas`, `costo_total` (`str`). |
| `GET /api/proyectos/funciones/` | `GET` | Ninguno | Valores distintos de `funcion` en proyectos activos. |
| `GET /api/proyectos/estados/` | `GET` | Ninguno | Valores distintos de `estado` en proyectos activos. |
| `GET /api/proyectos/operadores/` | `GET` | Ninguno | Catálogo fijo de filtros de operador (`""`, `EPS`, `JASS`, `ATM`, `MUNICIPAL`, `NACIONAL`). |
| `GET /api/proyectos/export.csv` | `GET` | Mismos filtros que `GET /api/proyectos/` + filtros T-v2 opcionales: `macro`, `n1`, `n1_5`, `n2`, `nodo` | Descarga CSV UTF-8 con BOM (`inversiones_mef.csv`), máximo `50000` filas, sanitizado contra CSV injection (`=`, `+`, `-`, `@`, `\t`, `\r`). |
| `GET /api/proyectos/<codigo_inversion>/` | `GET` | Ninguno | Ficha detallada de proyecto activo: `project_dict`, `centros_poblados`, últimos `20` `changes`, `vinculos`, `area_influencia`, `nodos_t2` y `territorial_indicators` (por ubigeo 6→4→2 dígitos). `404` si no existe. |
| `GET /api/proyectos/<codigo_inversion>/ssi/` | `GET` | Ninguno | Consulta en vivo al SSI MEF (`fetch_ssi_data`) enriquecida con `operador` (`detect_operator`). `404` si `codigo_inversion` no existe en BD. |

### 3.3 Analítica y mapas GeoJSON clásicos (`views.py`, `views_lote.py`)

| Ruta exacta | Método(s) | Parámetros Query (tipo, default, validación) | Descripción |
|---|---|---|---|
| `GET /api/analytics/priorizacion/` | `GET` | `limit` (`int`, default `25`, `1..100`), `offset` (`int`, default `0`, `>=0`), `departamento`, `provincia`, `cuenca` (id o `codigo_hydrosheds`), `solo_brecha` (`1\|true\|yes`) | Ranking de CCPP priorizados por puntaje multicriterio. `400` si `limit`/`offset` inválidos. |
| `GET /api/analytics/departamento-resumen/` | `GET` | `departamento` (`str`, default `"AMAZONAS"`) + filtros de `filtered_projects` | Diagnóstico integrado departamental (`inversiones`, `socio_brechas`, `servicio_detalle`, `hidro_ambiental`, `diagnostico_estrategico`). Cacheado 24 h. |
| `GET /api/analytics/territorio/` | `GET` | `nivel` (`DEPARTMENT\|PROVINCE\|DISTRICT`, **obligatorio**), `codigo` (`str`, **obligatorio**) + filtros de `get_territorial_rollup` | Rollup territorial v3. `400` si falta parámetro o `nivel` inválido; `404` si no existe. |
| `GET /api/analytics/territorio-lote/` | `GET` | `nivel` (`PROVINCE\|DISTRICT`, **obligatorio**), `padre` (`str`, **obligatorio**) | Rollup territorial por lote v3 para hijos de `padre`. `400` si falta parámetro o `nivel` inválido; `404` si no existe. |
| `GET /api/maps/investments-current.geojson` | `GET` | `limit` (`1..5000`, default `5000`) + filtros de `filtered_projects` | GeoJSON `Point` de proyectos con coordenadas válidas dentro de Perú (`lat` `[-19.0, 0.5]`, `lon` `[-82.0, -68.0]`, distintos de `0`). |
| `GET /api/maps/priorizacion.geojson` | `GET` | `limit` (`1..500`, default `200`), `offset` (`>=0`, default `0`), `departamento`, `provincia`, `cuenca`, `solo_brecha` | GeoJSON `Point` de CCPP priorizados. `400` si `limit`/`offset` inválidos. |
| `GET /api/maps/boundaries.geojson` | `GET` | `level` (`DEPARTMENT\|PROVINCE\|DISTRICT`, default `DEPARTMENT`), `name` (`str`), `parent` (`str`) | Límites vectoriales `AdministrativeUnit` con indicadores territoriales adjuntos. |
| `GET /api/maps/centros-poblados.geojson` | `GET` | `limit` (`1..5000`, default `5000`), `indicator` (uno de `CP_MAP_INDICATORS`, default `poblacion_censada`), `geometry` (`coverage\|point`, default `coverage`), `departamento`, `provincia`, `distrito` | GeoJSON de CCPP con población, inversión vinculada y clasificador de operador. |
| `GET /api/maps/district-choropleth.geojson` | `GET` | `layer` (`investments\|ccpp`, default `investments`), `indicator` (`CP_MAP_INDICATORS`, default `poblacion_censada`), `departamento` (`str`) + filtros de `filtered_projects` | Coropleta distrital oficial INEI simplificada (`tolerance=0.001` con filtro de departamento, `0.008` nacional). |
| `GET /api/maps/ccpp-choropleth.geojson` | `GET` | `departamento` (`str`, **obligatorio**, `400` si falta), `layer` (`investments\|ccpp\|environmental`, default `investments`), `indicator` (`CP_MAP_INDICATORS` o `ENVIRONMENTAL_MAP_INDICATORS`), `period` (`YYYY-MM`, solo `environmental`, `400` si formato inválido) | Coropleta de polígonos `coverage` de CCPP por departamento. `Cache-Control: no-store`. |
| `GET /api/maps/cuencas-aqueduct.geojson` | `GET` | `indicator` (`bivar_cls\|demanda_futura\|oferta_futura\|demand_cls\|supply_cls`, default `bivar_cls`) | GeoJSON de cuencas WRI Aqueduct 4.0 con `AsGeoJSON(..., precision=5)`. |
| `GET /api/maps/diagnostic-clusters.geojson` | `GET` | `departamento` (`str`, default `"AMAZONAS"`) + filtros de `filtered_projects` | Malla hexagonal regular (`hex_radius=0.10°`, ~11 km) de conteo descriptivo de CCPP e inversiones. |

### 3.4 Endpoints OlmoEarth y Lluvias T-v2 (`olmoearth.py`, `rainfall.py`)

Todos soportan `GET`, `HEAD`, `OPTIONS` y devuelven `X-API-Version: 20261102-06`.

| Ruta exacta | Método(s) | Parámetros Query (tipo, default, validación) | Descripción |
|---|---|---|---|
| `GET /api/olmoearth/metadata/` | `GET`, `HEAD`, `OPTIONS` | Ninguno | Catálogo maestro de capas estables (`VIEW_DEFINITIONS`) y capas T-v2 (`t2_views`), alertas de calidad, resúmenes de macros/unidades e índice de búsqueda (`search_index`). |
| `GET /api/olmoearth/executive/` | `GET`, `HEAD`, `OPTIONS` | `departamento` (`str`, máx. 1 vez, regex `SAFE_DEPARTMENT`), `macro` (`NORTE\|CENTRO\|SUR\|ORIENTE\|LIMA`, máx. 1 vez), `eje` (`int` `1..5`, máx. 1 vez) | Resumen ejecutivo sin geometrías pesadas para la vista no-mapa. `400` si algún filtro es inválido. |
| `GET /api/olmoearth/layers/<view>/` | `GET`, `HEAD`, `OPTIONS` | `agrupacion` (`poligonos` convierte `macro`→`macros`), `departamento`, `unidad`, `macro`, `n1` (regex `^[A-Z_]+_[1-5]$`, solo `t2-n1_5`/`t2-n2`), `n1_5` (regex `^[A-Z_]+_\d+\.G?\d+$`, solo `t2-n2`), `representacion` (`mapa` [default] o `original`) | GeoJSON `FeatureCollection` de una capa permitida (`VIEW_ALIASES`). `404` si vista inválida, `400` si filtros inconsistentes, `503` si fuente T2 no disponible. |
| `GET /api/olmoearth/voronoi/<id_ccpp>/captured/` | `GET`, `HEAD`, `OPTIONS` | `limit` (`int >= 1`, opcional), `offset` (`int >= 0`, default `0`) | Puntos CCPP capturados y área de influencia de una celda Voronoi. `404` si `id_ccpp` no existe; `400` si `limit`/`offset` inválidos. |
| `GET /api/olmoearth/<nivel>/<id_entidad>/metricas/` | `GET`, `HEAD`, `OPTIONS` | `variable` (`str`, default `precipitacion_mensual_mm`), `desde` (`YYYY-MM-DD` o `latest`), `hasta` (`YYYY-MM-DD` o `latest`), `frecuencia` (`str`, default `mensual`) | Series temporales climáticas/ambientales + `brechas_censo_2017`. Para niveles T2 (`macro`, `region`, `t2-n1`, `t2-n1_5`, `t2-n2`) y variables de lluvia diaria consulta `TerritorialRainfallDaily`. `400` si `nivel` o fecha inválidos. |
| `GET /api/olmoearth/<nivel>/<id_entidad>/inversiones/` | `GET`, `HEAD`, `OPTIONS` | `estado`, `funcion`, `tipo`, `q` (búsqueda libre), `sort` (`costo\|devengado\|pim\|brecha\|avance\|nombre\|cui`), `order` (`desc` [default] \| `asc`), `limit` (`1..500`, default `50`), `offset` (`>=0`, default `0`) | Cartera de inversiones vinculada al ámbito territorial, agregados financieros y tabla paginada. `400` si `nivel`/`limit`/`offset` inválidos. |
| `GET /api/olmoearth/<nivel>/<id_entidad>/vinculos/` | `GET`, `HEAD`, `OPTIONS` | `cui` (`str`, opcional), `limit` (`1..500`, default `100`), `offset` (`>=0`, default `0`) | Vínculos CUI–CCPP con nivel de evidencia (`A/B/C/D`) desde `ProjectLinkV3` y `ProjectCentroPoblado`. `400` si `nivel`/`limit`/`offset` inválidos. |
| `GET /api/olmoearth/<nivel>/<id_entidad>/kpis/` | `GET`, `HEAD`, `OPTIONS` | `include_children` (`bool`, default `true`; `"false"\|"0"\|"no"` desactiva), `include_censo` (`bool`, default `false`; `"true"\|"1"\|"yes"\|"si"` activa) | Contrato unificado de KPIs territoriales, inversiones, lluvia, hijos directos y breadcrumb en los 5 niveles (`nacional`, `macro`, `region`, `n1`, `n1_5`). `400` si `nivel` inválido; `404` si entidad no existe. |
| `GET /api/olmoearth/cuencas/<codigo_cuenca>/territorio/` | `GET`, `HEAD`, `OPTIONS` | Ninguno | Cruce transversal de cuenca HydroSHEDS/ANA (`codigo_hydrosheds` o `nombre` case-insensitive) con distritos, provincias, regiones, CCPP (máx. 100 códigos) e inversiones (máx. 200 CUIs). |
| `GET /api/olmoearth/metrics/rainfall/` | `GET`, `HEAD`, `OPTIONS` | `nivel`/`level` (**obligatorio**, `RAIN_LEVELS`), `ventana`/`window` (`daily\|diaria`, default `daily`), `indice`/`index`/`metric` (`RAIN_INDEX_ALIASES`, default `rainfall`), `fecha`/`date` o `desde`/`date_from` + `hasta`/`date_to` (`YYYY-MM-DD` o `latest`/`ultima`/`última`/`actual`), `producto`/`product`, `version`/`product_version`, `agregacion`/`aggregation_scope`, `id`/`node_id`/`ids` (lista), `geometry_version`/`version_geometria`, `padre`/`parent`, `ancestro`/`ancestor` | Series diarias pre-agregadas desde `TerritorialRainfallDaily` con deduplicación y contrato de línea base (`baseline_contract`). `400` ante parámetros inválidos. |
| `GET /api/olmoearth/metrics/rainfall/monitor/` | `GET`, `HEAD`, `OPTIONS` | `nivel`/`level` (**obligatorio**, `RAIN_LEVELS`), `fecha`/`date` (**obligatorio**, `YYYY-MM-DD` o `latest`/`ultima`/`última`/`actual`), `estado`/`state` (`alerta\|lluvia\|sequia\|<clasificacion>`), `limite`/`limit` (`1..5000`, default `200`), `producto`/`product`, `version`/`product_version`, `agregacion`/`aggregation_scope`, `id`/`node_id`/`ids`, `geometry_version`/`version_geometria`, `padre`/`parent`, `ancestro`/`ancestor` | Monitor multi-ventana (`1`, `7`, `15`, `30` días) por nodo con estado SPI, población censal, cruce con inversiones y metadata de pronóstico disponible. |
| `GET /api/olmoearth/metrics/rainfall/forecast/` y `GET /api/v1/olmoearth/metrics/rainfall/forecast/` | `GET`, `HEAD`, `OPTIONS` | `level`/`nivel` (**obligatorio**, `RAIN_LEVELS`), `horizon`/`horizonte` (`1\|3\|7\|15`, opcional), `issue_date`/`fecha_emision` (`YYYY-MM-DD` o `latest`, opcional), `limit`/`limite` (`1..5000`, default `2000`), `version`/`geometry_version`/`version_geometria`, `parent_node_id`/`padre`/`parent`, `ancestor_node_id`/`ancestro`/`ancestor`, `model_name`/`modelo`, `id`/`node_id`/`ids` | Pronóstico territorial (`+1d`, `+3d`, `+7d`, `+15d`) desde `TerritorialRainfallForecast` con bloque `observed_recent` (`1d`, `7d`, `15d`) para empalme observado → pronóstico. |
| `GET /api/olmoearth/metrics/interrupciones/matriz/` y `GET /api/v1/olmoearth/metrics/interrupciones/matriz/` | `GET`, `HEAD`, `OPTIONS` | `desde` (`YYYY-MM-DD`, default `2024-01-01`), `hasta` (`YYYY-MM-DD`, default `max(2026, año_actual)-12-31`), `base` (`saneada` [default] \| `cruda`), `estados` (CSV `vigente,abierto_antiguo,cerrado,programado` o `none`), `tipos` (CSV `programado,no_programado` o `none`), `macro` (`Norte\|Centro\|Sur\|Oriente\|Lima`), `departamento`/`dep` (`str`, normaliza alias Lima/Callao), `nivel` (`n1\|n1_5\|region\|macro\|nacional` + alias `t2-n1`, `t2-n1_5`, `t2-n1.5`, `n1.5`), `node_id`/`n1`/`n1_5` (`str`, **obligatorio** si `nivel` es `n1`/`n1_5`), `cell` (`fila,columna` en `0..4,0..4`), `offset` (`>=0`, default `0`), `limit` (`1..200`, default `50`) | Matriz 5×5 de gravedad de interrupciones SUNASS, resumen por 5 macrorregiones, catálogo completo de años y detalle paginado de celda. |

---

## 4. Contratos JSON exactos (especificación OpenAPI-equivalente)

### 4.1 `/api/olmoearth/metadata/` (`olmoearth_metadata`)
**Respuesta `200 OK`**:
```json
{
  "dataset": "OlmoEarth · capas territoriales versionadas",
  "api_version": "20261102-06",
  "views": [
    {
      "view": "macro | region | eje | voronoi-pc",
      "label": "string",
      "source": "string (ruta relativa del artefacto)",
      "geometry": "Point | Polygon | Polygon/MultiPolygon",
      "feature_count": 0,
      "properties": ["string"],
      "filter": "departamento",
      "missing_metrics": ["string"]
    }
  ],
  "t2_views": [
    {
      "view": "t2-n1 | t2-n1_5 | t2-n2",
      "label": "T-v2 · N1",
      "source": "data/mapa_t2/n1.geojson",
      "geometry": "Polygon/MultiPolygon",
      "feature_count": 0,
      "properties": ["string"],
      "filter": "departamento, macro, unidad",
      "missing_metrics": ["string"],
      "dataset": "T-v2",
      "nivel": "N1 | N1.5 | N2",
      "hash_salida": "string | null",
      "particion_version": "string | null",
      "data_source": "postgis | geojson-cache",
      "fallback": false,
      "fallback_reason": "string | null",
      "geometry_versions": ["string"]
    }
  ],
  "t2_metadata": {
    "hash_salida": "string | null",
    "particion_version": "string | null",
    "canonicalizacion": {},
    "postgis_primary": true,
    "n2_navigation": "internal_only"
  },
  "departments": ["AMAZONAS", "ANCASH", "..."],
  "macros": ["NORTE", "CENTRO", "SUR", "ORIENTE", "LIMA"],
  "macro_summaries": [{}],
  "quality_alerts": ["string"],
  "voronoi_quality": {
    "expected_axis_groups": 0,
    "axis_groups_with_sites": 0,
    "axis_groups_without_sites": [],
    "point_count": 0,
    "cell_count": 0,
    "point_cell_integrity": true,
    "axis_coverage_integrity": true,
    "warnings": ["string"]
  },
  "unit_summaries": [
    {
      "departamento": "string",
      "macro": "string",
      "ejes": 0,
      "provincias": 0,
      "distritos": 0,
      "poblacion_distrital": 0,
      "pc_count": 0,
      "celdas_voronoi_count": 0,
      "pequenas_ciudades_count": 0,
      "auxiliares_count": 0,
      "ccpp_capturados_total": 0,
      "poblacion_area_influencia": 0,
      "ccpp_total": 0,
      "ccpp_urbana": "int | null",
      "ccpp_mayor_2k": 0,
      "ccpp_fallback_eje": 0,
      "t2_n1_count": 0,
      "t2_n1_5_count": 0
    }
  ],
  "search_index": {
    "macros": [{}],
    "axes": [{}],
    "sites": [{}]
  },
  "aggregation": "Solo se muestran atributos y conteos de features presentes en los archivos; no se calcula un score nuevo."
}
```
*Nota*: `t2_metadata` es `{}` si `t2_views` resulta vacío. En `unit_summaries`, si existen datos T-v2 activos, `t2_n1_count`, `t2_n1_5_count`, `ccpp_total`, `ccpp_urbana`, `pc_count` y `pequenas_ciudades_count` sobrescriben los valores heredados desde `t2-n1`.

---

### 4.2 `/api/olmoearth/layers/<view>/` (`olmoearth_layer`)
**Alias de `<view>` (`VIEW_ALIASES` en `olmoearth_common.py`)**:
- `macro` → `macro` (o `macros` si `?agrupacion=poligonos`)
- `macros` → `macros`
- `region`, `regiones` → `region`
- `provincia`, `provincias` → `provincia`
- `eje`, `ejes` → `eje`
- `voronoi-pc`, `voronoi_pc` → `voronoi-pc`
- `t2-n1`, `t2_n1`, `t2n1` → `t2-n1`
- `t2-n1_5`, `t2_n1_5`, `t2-n15`, `t2_n15`, `t2n15` → `t2-n1_5`
- `t2-n2`, `t2_n2`, `t2n2` → `t2-n2`

**Reglas de validación (`400` / `404` / `503`)**:
- `404`: `<view>` no está en `VIEW_ALIASES` (`{"detail": "Vista no disponible.", "allowed_views": [...]}`).
- `400`:
  - `departamento`, `macro`, `unidad`, `n1`, `n1_5` repetidos más de una vez.
  - `departamento` y `unidad` enviados juntos con valores distintos.
  - `departamento`/`unidad` no cumplen `^[A-Z0-9][A-Z0-9 ._-]{0,63}$` o no están en `_department_map()`. (Caso especial: `LIMA REGION` se resuelve usando `macro=NORTE` → `LIMA REGION NORTE` o `macro=SUR` → `LIMA REGION SUR`).
  - `macro` fuera de `{NORTE, CENTRO, SUR, ORIENTE, LIMA}`.
  - `n1` enviado en capas distintas a `t2-n1_5` o `t2-n2`, o no cumple `^[A-Z_]+_[1-5]$`, o inconsistente con `departamento`/`macro`.
  - `n1_5` enviado en capa distinta a `t2-n2`, o no cumple `^[A-Z_]+_\d+\.G?\d+$`, o inconsistente con `departamento`/`macro`.
- `503`: archivo GeoJSON ausente o `T2_POSTGIS_ENABLED=False` / sin filas activas con `T2_GEOJSON_FALLBACK_ENABLED=False` (`_T2SourceUnavailable`).

**Respuesta `200 OK`** (`Content-Type: application/geo+json; charset=utf-8`):
```json
{
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "id": "string | int",
      "geometry": { "type": "...", "coordinates": [] },
      "properties": {
        "id_nodo": "CUSCO_1 (en T-v2)",
        "source_node_id": "string (en T-v2 PostGIS)",
        "geometry_version": "string (en T-v2 PostGIS)",
        "padre": "string (en T-v2 si parent_node_id)",
        "nivel": "N1 | N1.5 | N2 (en T-v2)",
        "departamento": "string",
        "unidad": "string",
        "macro": "string",
        "n_proyectos": 0,
        "costo_proyectos": 0.0,
        "costo_actualizado": 0.0
      }
    }
  ],
  "view": "t2-n1",
  "label": "T-v2 · N1",
  "source": "data/mapa_t2/n1.geojson",
  "department": "CUSCO | null",
  "macro": "SUR | null",
  "total": 4,
  "source_total": 4,
  "properties": ["string"],
  "missing_metrics": ["string"],
  "aggregation": "conteo de features; sin score agregado nuevo",
  "n1": "string | null (presente en T-v2 o si se filtró n1/n1_5)",
  "n1_5": "string (presente solo si se filtró n1_5)",
  "dataset": "T-v2 (solo capas T-v2)",
  "nivel": "N1 | N1.5 | N2 (solo capas T-v2)",
  "hash_salida": "string | null (solo capas T-v2)",
  "particion_version": "string | null (solo capas T-v2)",
  "data_source": "postgis | geojson-cache (solo capas T-v2)",
  "fallback": false,
  "fallback_reason": "string | null (solo capas T-v2)",
  "geometry_versions": ["string (solo capas T-v2)"],
  "t2_metadata": {
    "hash_salida": "string | null",
    "particion_version": "string | null",
    "canonicalizacion": {}
  }
}
```
*Nota*: En `t2-n1` y `t2-n1_5` servidos desde PostGIS, `n_proyectos`, `costo_proyectos` y `costo_actualizado` se enriquecen vía `_node_project_stats_by_level`. Las propiedades internas que comienzan con `_` son eliminadas antes de serializar. Si `representacion` es `"original"`, se sirve el artefacto completo sin simplificación (`VIEW_FILES_MAPA` se usa solo cuando `representacion != "original"`).

---

### 4.3 `/api/olmoearth/executive/` (`olmoearth_executive`)
**Respuesta `200 OK`** (`application/json; charset=utf-8`):
```json
{
  "type": "OlmoEarthExecutiveSummary",
  "department": "string | null",
  "macro": "string | null",
  "eje": "int | null",
  "views": {
    "macro": {
      "view": "macro",
      "label": "Macro",
      "total": 0,
      "source_total": 0,
      "properties": ["string"],
      "missing_metrics": ["string"],
      "features": []
    },
    "region": { "...": "..." },
    "eje": {
      "view": "eje",
      "label": "Eje",
      "total": 0,
      "source_total": 0,
      "properties": ["string"],
      "missing_metrics": ["string"],
      "features": [
        { "type": "Feature", "id": "CUSCO_1", "properties": {} }
      ]
    },
    "voronoi-pc": { "...": "..." }
  },
  "macro_summaries": [{}],
  "unit_summaries": [{}],
  "voronoi_summaries": [
    {
      "id_ccpp": "string",
      "nombre_ccpp": "string",
      "departamento": "string",
      "provincia": "string",
      "distrito": "string",
      "eje_olmo": 1,
      "macro_distrito": "string",
      "categoria_semilla": "string",
      "poblacion": 0,
      "ccpp_capturados_total": 0,
      "poblacion_area_influencia": 0
    }
  ],
  "aggregation": "conteo de features y atributos existentes; sin score agregado nuevo"
}
```

---

### 4.4 `/api/olmoearth/<nivel>/<id_entidad>/kpis/` (`olmoearth_kpis`)
**Niveles soportados (`KPI_LEVEL_ALIASES` en `olmoearth_common.py`)**:
- `nacional`, `pais` → canónico `nacional` (`<id_entidad>` ej. `PERU` o `all`; hijos = `macro`).
- `macro`, `macros`, `t2-macro` → canónico `macro` (`NORTE|CENTRO|SUR|ORIENTE|LIMA`; hijos = `region`). `404` si no está en `VALID_MACROS`.
- `region`, `regiones`, `departamento`, `t2-region` → canónico `region` (ej. `CUSCO`, `CALLAO`, `LIMA_PROVINCIAS`, `LIMA METROPOLITANA - CALLAO`; hijos = `n1`). `404` si no resuelve.
- `n1`, `t2-n1` → canónico `n1` (ej. `CUSCO_1`; hijos = `n1_5`; lluvia intenta `t2-n1_5` con fallback a `t2-n1`). `404` si no existe.
- `n1_5`, `n1.5`, `t2-n1_5`, `t2-n15` → canónico `n1_5` (ej. `CUSCO_1.1`; `children = []`). `404` si no existe.

**Respuesta `200 OK`**:
```json
{
  "nivel": "nacional | macro | region | n1 | n1_5",
  "id": "CUSCO",
  "nombre": "CUSCO",
  "parent": { "nivel": "macro", "id": "SUR", "nombre": "Macro Sur" },
  "breadcrumb": [
    { "nivel": "nacional", "id": "PERU", "nombre": "Perú" },
    { "nivel": "macro", "id": "SUR", "nombre": "Macro Sur" },
    { "nivel": "region", "id": "CUSCO", "nombre": "CUSCO" }
  ],
  "territorio": {
    "ccpp_total": 0,
    "pc_total": 0,
    "urbano_total": 0,
    "rural_total": 0,
    "poblacion_total": "int | null",
    "ruralidad_pct": "float | null",
    "pc_pct": "float | null",
    "urbano_pct": "float | null",
    "n_n1": 0,
    "n_n1_5": "int | null",
    "n_regiones": 0,
    "n_macros": 0
  },
  "inversiones": {
    "disponible": true,
    "total_proyectos": "int | null",
    "costo_actualizado_total": "float | null",
    "pim_total": "float | null",
    "devengado_total": "float | null",
    "beneficiarios_total": "int | null",
    "brecha_financiera": "float | null",
    "avance_financiero_pct": "float | null",
    "avance_costo_pct": "float | null",
    "avance_ponderado_pct": "float | null",
    "pim_por_ccpp": "float | null",
    "proyectos_por_100_ccpp": "float | null",
    "por_tipo": {},
    "por_estado": {}
  },
  "lluvia": {
    "disponible": true,
    "nivel_fuente": "t2-n1 | t2-n1_5",
    "fecha": "YYYY-MM-DD | null",
    "nodos_total": 0,
    "nodos_en_alerta": 0,
    "nodos_criticos": 0,
    "promedio_7d": "float | null",
    "max_7d": "float | null",
    "promedio_30d": "float | null",
    "max_30d": "float | null",
    "anomalia_pct_promedio_7d": "float | null",
    "severidad": 0,
    "estado": "normal | sin_dato | lluvia_intensa | lluvia_extrema | sequia_moderada | sequia_severa | sequia_extrema",
    "por_estado": {}
  },
  "children": [
    {
      "nivel": "string",
      "id": "string",
      "nombre": "string",
      "territorio": {},
      "inversiones": {},
      "lluvia": {}
    }
  ],
  "api_version": "20261102-06",
  "brechas_censo_2017": { "... (solo incluido si include_censo=true)" }
}
```

---

### 4.5 `/api/olmoearth/<nivel>/<id_entidad>/inversiones/` (`olmoearth_inversiones`)
**Niveles permitidos (`VALID_INVERSION_LEVELS`)**: `nacional`, `pais`, `macro`, `macros`, `region`, `provincia`, `t2-n1`, `t2-n1_5`, `t2-n2`, `eje`, `voronoi-pc`, `distrito`.  
**Resolución de datos**: Para `nacional`, `pais`, `t2-n1`, `t2-n1_5`, `t2-n2`, `macro`, `macros`, `region` combina `inversiones_nodo.json` con PostGIS (`T2CcppAssignment` + `ProjectCentroPoblado` + `ProjectLinkV3` niveles `A`/`B` + `core_investmentproject`, incluyendo hidratación de `raw_payload` cuando faltan `PIM` o `DEVENGUE`).

**Respuesta `200 OK` (cuando hay datos)**:
```json
{
  "nivel": "t2-n1",
  "id": "CUSCO_1",
  "filtros": { "estado": null, "funcion": null, "tipo": null, "q": "" },
  "total_proyectos": 0,
  "total_filtrado": 0,
  "costo_actualizado_total": 0.0,
  "presupuesto_ejecutado_total": 0.0,
  "devengado_total": 0.0,
  "pim_total": 0.0,
  "beneficiarios_total": "int | null",
  "brecha_financiera": 0.0,
  "avance_financiero_pct": "float | null",
  "avance_costo_pct": "float | null",
  "avance_ponderado_pct": "float | null",
  "proyectos_con_costo": 0,
  "multinodo_count": 0,
  "top5_costo_pct": "float | null",
  "por_tipo": {},
  "por_estado": {},
  "por_funcion": {},
  "por_ubicacion": {},
  "periodo": "string | null",
  "unidad": "string | null",
  "fuente": "MEF / SSI + PostGIS",
  "hash_salida": "string | null",
  "particion_version": "string | null",
  "limit": 50,
  "offset": 0,
  "proyectos": [
    {
      "cui": "string",
      "nombre": "string",
      "entidad": "string",
      "formulador": "string",
      "monitorea": "string",
      "tipo": "string",
      "estado": "string",
      "funcion": "string",
      "ubicacion": "coordenada | ccpp | distrito | v3 | nacional",
      "n_nodos": 1,
      "costo_actualizado": "float | null",
      "presupuesto_ejecutado": "float | null",
      "pim": "float | null",
      "devengado": "float | null",
      "avance_pct": "float | null"
    }
  ],
  "disponible": true,
  "mensaje": "string"
}
```
*Fallback cuando la fuente no está disponible o el nivel no tiene asignación (`provincia`, `eje`, `voronoi-pc`, `distrito`)*: devuelve `200 OK` con `"disponible": false`, `"proyectos": []`, `"total_filtrado": 0` y valores numéricos agregados en `null` (nunca inventa ceros).

---

### 4.6 `/api/olmoearth/metrics/rainfall/` (`rainfall_batch`)
**Niveles (`RAIN_LEVELS`)**: `t2-nacional` (`PERU`, `parent_node_id=None`), `t2-macro`, `t2-region`, `t2-n1`, `t2-n1_5`, `t2-n2`.  
**Normalización de `node_id` (`_normalize_node_id_variants`)**: para `t2-region`, `t2-macro` y `t2-nacional`, normaliza variantes de etiqueta (p. ej. `LIMA METROPOLITANA - CALLAO` → `LIMA_METROPOLITANA`, mayúsculas y guiones bajos) al filtrar por `id`/`node_id`/`ids`.  
**Índices (`RAIN_INDEX_ALIASES`)**: `rainfall`, `lluvia`, `precipitacion`, `precipitacion_diaria_mm`, `rainfall_daily_mm` (todos se canonizan a `rainfall`), `rainfall_acc07d`, `rainfall_acc15d`, `rainfall_acc30d`.  
**Deduplicación (`dedupe_rainfall_rows`)**: si existen múltiples productos/agregaciones para la misma tupla `(node_id, observed_date, index_code)`, prioriza filas no mixtas (`mixed_product=False`) y la más reciente (`updated_at`), salvo que se filtre explícitamente `producto` o `agregacion`.

**Respuesta `200 OK`**:
```json
{
  "type": "TerritorialRainfallDailyBatch",
  "available": true,
  "disponible": true,
  "status": "available | unavailable",
  "level": "t2-n1",
  "indice": "rainfall",
  "index": "rainfall",
  "ventana": "daily",
  "producto": "string | null",
  "product_version": "string | null",
  "agregacion": "string | null",
  "periodo": { "desde": "YYYY-MM-DD", "hasta": "YYYY-MM-DD" },
  "variable": "precipitacion_diaria",
  "unit": "mm/día",
  "kpi_principal": "anomaly_pct",
  "kpi_label": "Variación vs histórico",
  "kpi_unit": "%",
  "source_families": ["string"],
  "mixed_product": false,
  "baseline_contract": {
    "same_product": "bool | null",
    "source_families": ["string"],
    "mixed_product": false,
    "comparability_status": "same_product | mixed_product_no_calibration | legacy_or_undeclared",
    "window_days_each_side": "int | null",
    "statistic": "string | null",
    "low_baseline_threshold_mm": "float | null",
    "start": "YYYY-MM-DD | null",
    "end": "YYYY-MM-DD | null",
    "zeros_included": true,
    "leap_day_rule": "Feb 29 se asigna a Feb 28",
    "relative_formula": "100 * (value_mm - baseline) / baseline; NULL si baseline <= umbral",
    "declared_by_rows": true
  },
  "node_ids": ["string"] ,
  "n_registros": 0,
  "series": [
    {
      "level": "t2-n1",
      "node_id": "CUSCO_1",
      "parent_node_id": "SUR",
      "observed_date": "YYYY-MM-DD | null",
      "index": "rainfall",
      "indice": "rainfall",
      "product": "string",
      "product_version": "string",
      "source_family": "string | null",
      "baseline_product": "string | null",
      "mixed_product": false,
      "comparability_status": "same_product_or_legacy | mixed_product_no_calibration",
      "aggregation_scope": "string",
      "unit": "mm/día",
      "value_mm": "float | null",
      "baseline": "float | null",
      "baseline_mm": "float | null",
      "anomaly": "float | null",
      "anomaly_mm": "float | null",
      "anomaly_pct": "float | null",
      "variation_pct": "float | null",
      "ratio": "float | null",
      "percentile": "float | null",
      "zscore": "float | null",
      "classification": "string | null",
      "valid_area_pct": "float | null",
      "n_cells": "int | null",
      "quality": "string | null",
      "missing_reason": "string | null",
      "data_as_of": "YYYY-MM-DD | null",
      "formula_version": "string",
      "geometry_version": "string",
      "area_km2": "float | null",
      "source_asset_id": "int | null",
      "source_asset": { "id": 0, "source": "...", "product": "...", "version": "...", "acquisition_date": "...", "storage_uri": "...", "size_bytes": 0, "checksum": "...", "license": "...", "crs": "...", "resolution": "...", "status": "...", "process_version": "...", "metadata": {} },
      "baseline_start": "YYYY-MM-DD | null",
      "baseline_end": "YYYY-MM-DD | null",
      "baseline_window_days": "int | null",
      "baseline_statistic": "string | null",
      "low_baseline_threshold_mm": "float | null"
    }
  ],
  "mensaje": "string"
}
```

---

### 4.7 `/api/olmoearth/metrics/rainfall/monitor/` (`rainfall_monitor`)
Evalúa las 4 ventanas (`MONITOR_INDEX_BY_WINDOW`: `1`→`rainfall`, `7`→`rainfall_acc07d`, `15`→`rainfall_acc15d`, `30`→`rainfall_acc30d`) sobre los 6 niveles directos de `RAIN_LEVELS` (`t2-nacional`..`t2-n2`, con normalización `_normalize_node_id_variants`), calcula el estado peor-caso sobre `ALERT_WINDOWS = (7, 15, 30)`, ordena por `(-severidad, -poblacion, node_id)` y cruza inversiones para los primeros `investments_limit = 5000` nodos.

**Respuesta `200 OK`**:
```json
{
  "type": "TerritorialRainfallMonitor",
  "available": true,
  "level": "t2-n1",
  "aggregation_mode": "direct_level",
  "source_method": "direct_level",
  "fecha": "YYYY-MM-DD",
  "geometry_versions": ["string"],
  "ventanas_dias": [1, 7, 15, 30],
  "ventanas_alerta": [7, 15, 30],
  "umbrales": {
    "spi_empirico": {
      "humedo": 1.0,
      "lluvia_intensa": 1.5,
      "lluvia_extrema": 2.0,
      "sequia_moderada": -1.0,
      "sequia_severa": -1.5,
      "sequia_extrema": -2.0
    },
    "piso_lluvia_mm_dia": 1.0,
    "baseline_minimo_sequia_mm_dia": 0.5,
    "baseline_bajo_pct_mm_dia": 0.1,
    "referencia": "McKee et al. 1993 (SPI); SPI empírico = Phi^-1(percentil de rango medio)"
  },
  "resumen": {
    "nodos": 0,
    "por_estado": { "normal": { "nodos": 0, "poblacion": 0 } },
    "poblacion_en_alerta": 0,
    "poblacion_total": 0
  },
  "n_resultados": 0,
  "inversiones_calculadas_para": 0,
  "nodos": [
    {
      "node_id": "CUSCO_1",
      "parent_node_id": "SUR",
      "geometry_version": "string",
      "product": "string",
      "baseline_product": "string | null",
      "estado": "normal | lluvia_intensa | lluvia_extrema | sequia_moderada | sequia_severa | sequia_extrema | sin_dato",
      "severidad": 0,
      "poblacion": "int | null",
      "windows": {
        "7": {
          "value_mm": "float | null",
          "baseline": "float | null",
          "anomaly": "float | null",
          "anomaly_pct": "float | null",
          "ratio": "float | null",
          "percentile": "float | null",
          "zscore": "float | null",
          "classification": "string | null",
          "quality": "string | null",
          "valid_area_pct": "float | null",
          "missing_reason": "string | null"
        }
      },
      "inversiones": {
        "n_proyectos": 0,
        "costo_actualizado": 0.0,
        "devengado": 0.0,
        "pim": 0.0,
        "brecha_financiera": 0.0,
        "avance_costo_pct": "float | null",
        "avance_financiero_pct": "float | null"
      }
    }
  ],
  "notas": ["string"],
  "forecast_available": true,
  "forecast_issue_date": "YYYY-MM-DD (presente si forecast_available=true)",
  "forecast_model": "string (presente si forecast_available=true)",
  "mensaje": "string (presente si no hay filas)"
}
```

---

### 4.8 `/api/olmoearth/metrics/rainfall/forecast/` y `/api/v1/olmoearth/metrics/rainfall/forecast/` (`rainfall_forecast`)
Selecciona la emisión más reciente (`issue_date`, `issue_cycle`, `model_name`, `model_version`) que cumpla los filtros en `TerritorialRainfallForecast` sobre los 6 niveles de `RAIN_LEVELS` (`t2-nacional`..`t2-n2`, con normalización `_normalize_node_id_variants`), agrupa horizontes (`1`, `3`, `7`, `15` días) por `node_id` y adjunta `observed_recent` (`1`, `7`, `15` días) en la fecha `observed_cutoff_date`.

**Respuesta `200 OK`**:
```json
{
  "type": "TerritorialRainfallForecast",
  "available": true,
  "level": "t2-n1",
  "aggregation_mode": "direct_level",
  "source_method": "direct_level",
  "geometry_version": "string | null",
  "issue_date": "YYYY-MM-DD | null",
  "issue_cycle": "string | null",
  "model_name": "string | null",
  "model_version": "string | null",
  "observed_cutoff_date": "YYYY-MM-DD | null",
  "mixed_product": true,
  "baseline_product": "string | null",
  "horizons_days": [1, 3, 7, 15],
  "n_items": 0,
  "items": [
    {
      "node_id": "CUSCO_1",
      "parent_node_id": "SUR",
      "area_km2": "float | null",
      "horizons": {
        "1": {
          "horizon_days": 1,
          "target_date": "YYYY-MM-DD",
          "index_code": "string",
          "value_mm": "float | null",
          "baseline": "float | null",
          "anomaly": "float | null",
          "anomaly_pct": "float | null",
          "ratio": "float | null",
          "classification": "string | null",
          "valid_area_pct": "float | null",
          "n_cells": "int | null",
          "mixed_product": false
        }
      },
      "observed_recent": {
        "1": {
          "observed_date": "YYYY-MM-DD",
          "index_code": "rainfall",
          "value_mm": "float | null",
          "baseline": "float | null",
          "anomaly": "float | null",
          "anomaly_pct": "float | null",
          "ratio": "float | null",
          "classification": "string | null",
          "product": "string"
        }
      }
    }
  ],
  "notas": ["string"],
  "mensaje": "string (presente solo si items está vacío)"
}
```

---

### 4.9 Contratos de `/vinculos/*` (`olmoearth.py`, `vinculos.py`, `views.py`)

El sistema expone vínculos proyecto–CCPP en tres puntos complementarios con niveles de evidencia `A`, `B`, `C`, `D` (`classify_relation` en `apps/api/vinculos.py`):
- **Nivel A**: `BENEFICIARIO_EXPLICITO` (*"Beneficiario directo (mencionado en expediente)"*, o en `_build_ccpp_vinculos`: *"mencionado en la ficha del proyecto"*).
- **Nivel B**: `GEOMETRIA` (*"Coordenada de la obra coincide geométricamente con el CCPP"*) o `PROXIMIDAD`/`GEOINVIERTE_PROXIMIDAD` con `distance_m <= 2000`.
- **Nivel C**: `PROXIMIDAD` / `GEOINVIERTE_PROXIMIDAD` (> 2 km o sin distancia) (*"Cercano al punto de la obra; no confirmado"*).
- **Nivel D**: `AREA_INFLUENCIA` o fallback (*"Solo se sabe que la obra está en el mismo distrito"*).

#### A) `GET /api/olmoearth/<nivel>/<id_entidad>/vinculos/` (`olmoearth_vinculos`)
Consulta `ProjectLinkV3` y `ProjectCentroPoblado` (tope interno `[:1000]` por tabla antes de deduplicar por `(cui, codigo_inei)`).
```json
{
  "nivel": "t2-n1",
  "id": "CUSCO_1",
  "disponible": true,
  "ccpp_total_nodo": 0,
  "total_vinculos": 0,
  "por_nivel_evidencia": { "A": 0, "B": 0, "C": 0, "D": 0 },
  "limit": 100,
  "offset": 0,
  "vinculos": [
    {
      "cui": "string",
      "codigo_inei": "string",
      "nombre_ccpp": "string (cuando proviene o cruza con ProjectCentroPoblado)",
      "nivel_evidencia": "A | B | C | D",
      "metodo": "string",
      "jev_prob": "float (solo ProjectLinkV3)",
      "revisar": "bool (solo ProjectLinkV3)",
      "distance_m": "float | null (solo ProjectCentroPoblado)",
      "confidence": "float | null (solo ProjectCentroPoblado)",
      "fuente": "ProjectLinkV3 | ProjectCentroPoblado"
    }
  ]
}
```
*Errores*: `400` si `nivel` no está en `VALID_INVERSION_LEVELS` o `limit`/`offset` no son enteros; `500` si falla la consulta PostGIS; `200` con `"disponible": false` si el nodo no tiene CCPP asignados.

#### B) Vínculos en ficha de proyecto (`GET /api/proyectos/<codigo_inversion>/`, vía `get_project_vinculos_and_area`)
Incluye:
- `vinculos`: lista ordenada (Nivel `C` primero por `distance_m`, luego `D`) con `codigo_inei`, `nombre`, `distrito`, `poblacion`, `relation_type`, `confidence`, `distance_m`, `nivel_evidencia`, `etiqueta_evidencia`, `latitud`, `longitud`, `n1_id`, `n1_5_id`, `n2_id`.
- `area_influencia`: `{ "nodos_t2": {"n1_ids": [], "n1_5_ids": [], "n2_ids": [], "total_n1": 0, "total_n1_5": 0}, "n_c": 0, "n_d": 0, "poblacion_c": "int | null", "poblacion_c_n_con_dato": 0, "n_c_con_poblacion": 0, "servicio_c": {"agua_sin_red": {}, "desague_sin_red": {}}, "beneficiarios_declarados": "int | null", "ratio_beneficiarios_poblacion_c": "float | null", "nota": "Los CCPP de nivel D no se suman: no se sabe cuáles atiende la obra" }`.

#### C) Vínculos en ficha de CCPP (`GET /api/centros-poblados/<codigo_inei>/`, vía `_build_ccpp_vinculos`)
Incluye `vinculos`: lista de proyectos activos vinculados con `codigo`, `cui`, `codigo_inversion`, `nombre`, `nombre_obra`, `costo_actualizado`, `estado`, `relation_type`, `confidence`, `distance_m`, `nivel_evidencia`, `etiqueta`, `etiqueta_evidencia`.

---

### 4.10 `/api/olmoearth/metrics/interrupciones/matriz/` y `/api/v1/olmoearth/metrics/interrupciones/matriz/` (`apps/api/interrupciones.py::interrupciones_matriz`)

Endpoint de solo lectura (`@olmoearth_view`) que construye la matriz 5×5 de gravedad (`duración × conexiones afectadas`) sobre `catalog_interrupcionservicio`, `catalog_interrupcionimpactosaneado` y `catalog_sectorconciliacion`.

**Reglas de resolución territorial y validación (`400` / `500`)**:
- **Resolución canónica Lima / Callao (`_canonical_region`)**: `CALLAO` y `LIMA METROPOLITANA` resuelven a `LIMA METROPOLITANA - CALLAO`; `LIMA` resuelve por provincia a `LIMA REGION NORTE` (`BARRANCA`, `CAJATAMBO`, `CANTA`, `HUARAL`, `HUAURA`, `OYON`), `LIMA REGION SUR` (`CANETE`, `HUAROCHIRI`, `YAUYOS`, `IMPERIAL`) o `LIMA METROPOLITANA - CALLAO` para el resto.
- **5 Macrorregiones (`MACROS_ORDER`)**: `("Norte", "Centro", "Sur", "Oriente", "Lima")`, alineadas con `olmoearth_common.MACRO_BY_DEPARTMENT` (verificado en `apps/api/test_interrupciones_dept.py`).
- **Niveles y conciliación geoespacial (`scope_meta.matching_mode`)**:
  - `nacional`, `macro`, `region`: modo `"territorial_texto"`; incluye todos los eventos del ámbito (contabilizando en `unassigned_dept_events` los eventos sin `SectorConciliacion.estado == 'asignado'` cuando hay `departamento`).
  - `n1`, `n1_5` (alias `t2-n1`, `t2-n1_5`, `t2-n1.5`, `n1.5`): modo `"geoespacial_t2"`; exige `node_id` (o parámetro `n1`/`n1_5`) y filtra eventos cuyo sector tenga `SectorConciliacion.estado == 'asignado'` y `n1_node_id == node_id` o `n1_5_node_id == node_id`.
- **Lista completa de años (`years`)**: consulta `SELECT DISTINCT EXTRACT(YEAR FROM fecha_inicio)::int` sin aplicar el filtro `desde`/`hasta`, de modo que los selectores anuales permanecen completos aunque se filtre un único año.
- **Errores `400`**: fecha `desde`/`hasta` inválida, `cell` fuera de `0..4,0..4` o malformado, `nivel` fuera de `{n1, n1_5, region, macro, nacional}`, `node_id` faltante cuando `nivel` es `n1`/`n1_5`, `base` distinto de `saneada`/`cruda`, o `offset`/`limit` no enteros.

**Respuesta `200 OK`**:
```json
{
  "type": "InterrupcionesMatrizGravedad",
  "available": true,
  "base": "saneada | cruda",
  "filters": {
    "desde": "2024-01-01",
    "hasta": "2026-12-31",
    "nivel": "nacional | macro | region | n1 | n1_5",
    "node_id": "string | null",
    "macro": "Norte | Centro | Sur | Oriente | Lima | null",
    "departamento": "string | null"
  },
  "scope_meta": {
    "nivel": "nacional | macro | region | n1 | n1_5",
    "node_id": "string | null",
    "matching_mode": "territorial_texto | geoespacial_t2",
    "unassigned_dept_events": "int | null (solo presente si se filtra departamento)"
  },
  "row_labels": ["< 4 h", "4–8 h", "8–24 h", "1–3 días", "> 3 días"],
  "col_labels": ["< 100", "100–500", "500–2 000", "2 000–10 000", "> 10 000"],
  "sev_grid": [["Bajo", "..."]],
  "matrix": [[0, 0, 0, 0, 0]],
  "tiles": { "Bajo": 0, "Medio": 0, "Alto": 0, "Critico": 0, "sin": 0, "tot": 0, "clasificados": 0 },
  "by_macro": [
    { "macro": "Norte", "Bajo": 0, "Medio": 0, "Alto": 0, "Critico": 0, "sin": 0, "tot": 0 }
  ],
  "by_macro_total": { "macro": "Total", "Bajo": 0, "Medio": 0, "Alto": 0, "Critico": 0, "sin": 0, "tot": 0 },
  "departments": [{ "code": "APURIMAC", "label": "Apurimac", "macro": "Centro" }],
  "years": [2024, 2025, 2026],
  "detail": {
    "row": 1,
    "col": 1,
    "row_label": "4–8 h",
    "col_label": "100–500",
    "severity": "Medio",
    "total": 0,
    "offset": 0,
    "limit": 50,
    "events": [
      {
        "id": 101,
        "inicio": "YYYY-MM-DD HH:MM",
        "fin_estimado": "YYYY-MM-DD HH:MM | null",
        "vigencia": "activo_vigente | abierto_antiguo | cerrado | programado_futuro",
        "tipo": "IMPREVISTA | PROGRAMADA",
        "eps": "string",
        "sector": "string",
        "distrito": "string",
        "departamento": "string",
        "motivo": "string",
        "conexiones": 250,
        "horas": 6.0,
        "conexiones_hora": 1500
      }
    ]
  },
  "last_load": {
    "started_at": "ISO-8601 | null",
    "finished_at": "ISO-8601 | null",
    "status": "OK",
    "summary": {}
  }
}
```
*Nota*: `detail` es `null` cuando no se envía el parámetro `cell`. Cuando se envía `cell`, `events` se ordena de mayor a menor por `conexiones_hora`.
