# Untangle Codebase — Decision Log (`sunass_mapas_inversiones`)

Fecha: 2026-11-16
Alcance analizado:
- Backend: `apps/api/olmoearth.py`, `apps/api/rainfall.py`
- Frontend: `apps/dashboard/static/dashboard/js/core/` (`app-state.js`, `app-router.js`, `detail-panel.js`), `apps/dashboard/static/dashboard/js/executive/` (`executive-context.js`, `tab-registry.js`, `tabs/tab-panorama.js`, `tabs/tab-inversiones.js`, `tabs/tab-lluvias.js`) y `apps/dashboard/static/dashboard/js/olmoearth.js`.

---

## 1. Problemas detectados (Decision Log)

### A. Hidden Links (lógica/constantes duplicadas, estado implícito)
1. **Formateadores numéricos, moneda y porcentajes duplicados en Frontend**:
   - `core/app-state.js` (`OlmoCore`) solo exponía `hasFiniteNum` y `fmt` (`Intl.NumberFormat`), obligando a cada módulo a reimplementar `fmtNumber`/`fmtInt`, `fmtDec`, `fmtMoney`, `fmtMoneyCompact` y `fmtPct`.
   - `core/detail-panel.js` definía `hasNum`, `fmtInt`, `fmtDec`, `fmtMoney`, `fmtPct` y un `fmt` local dentro de `renderRainfallCard`.
   - `executive/executive-context.js` definía `isFiniteNum`, `fmtNumber`, `fmtMoney`, `fmtMoneyCompact`, `fmtPct` y un `fmt` local en `rainfallCard`.
   - `executive/tabs/tab-inversiones.js` definía `finite`, `number`, `money`, `pct` locales.
   - `executive/tabs/tab-lluvias.js` definía `finite`, `number`, `money` locales.
   - `olmoearth.js` definía `hasValidNumber`, `esc` (duplicando `escapeHtml`), `fmt` locales en `renderRainfallAlerts` y `bindRainfallDetail`, `fmtPct`/`fmtNum` en `renderCensoGapsHtml`, y `money`/`number` en `loadT2InvestmentSummary`.
2. **Metadatos y badges de severidad de lluvia duplicados**:
   - `tab-panorama.js` definía `RAIN_BADGES` y `rainBadgeHtml`.
   - `tab-lluvias.js` definía `SEVERITY_META` y `severityBadge` con las mismas claves, etiquetas y clases CSS (`sev-extreme-rain`, `sev-intense-rain`, `sev-humid`, `sev-extreme-drought`, `sev-severe-drought`, `sev-moderate-drought`, `sev-normal`).
3. **Grilla de 5 KPIs territoriales duplicada en `core/detail-panel.js`**:
   - `renderTerritorialKpis`, `renderRegionDetail` y `renderT2Detail` repetían el mismo bloque HTML de 5 tarjetas (`CCPP totales`, `PC`, `Zona urbana`, `Rural / otros`, `Población`).
4. **Encabezados de tabla ordenables duplicados**:
   - `tab-panorama.js` (`sortHeader`) y `tab-inversiones.js` (`sortTh`) duplicaban el HTML de `<th ...><button class="exec-sort-btn ...">`.
5. **Serialización de query-strings y filtrado de `unit_summaries` duplicados en `executive-context.js`**:
   - `kpisUrl` e `investmentUrl` duplicaban la construcción de `URLSearchParams`.
   - `regionsInMetadata` y `regionalMetric` duplicaban el filtrado de `metadata.unit_summaries` por `snapshot.department` / `snapshot.macro`.
6. **Filtrado de consultas de lluvia duplicado en `apps/api/rainfall.py`**:
   - `query_rainfall_rows` y `rainfall_monitor` duplicaban la resolución de `geometry_version` (con nota de fallback), filtros de producto/versión/agregación/padre y expansión recursiva de `ancestor_node_id` vía `descendant_node_ids`.
7. **Alias de variables diarias y niveles T2 de lluvia duplicados entre `olmoearth.py` y `rainfall.py`**:
   - `olmoearth_metrics` en `olmoearth.py` redefinía localmente `daily_rainfall_variables` y `t2_rain_levels` en lugar de reutilizar `RAIN_INDEX_CANONICAL` y `RAIN_LEVELS` de `apps/api/rainfall.py`.

### B. Needless Links (dependencias circulares o acoplamiento innecesario)
1. **Importación circular/inversa entre `rainfall.py` y `olmoearth.py`**:
   - `rainfall.py` importa helpers HTTP de `.olmoearth` al inicio del módulo e importa `.olmoearth` dentro de `_cached_level_investments`, mientras `olmoearth.py` importa `rainfall.py` dentro de `olmoearth_metrics` y `_fetch_rainfall_nodes_for_kpi`. Se eliminó el import sin uso de `API_VERSION` en `rainfall.py`; la separación completa de `olmoearth.py` en submódulos se deja documentada como pendiente para evitar romper imports directos de tests existentes.

### C. Surplus (código muerto, parámetros sin uso, wrappers triviales)
1. `core/app-router.js`: `viewParam === 'macro' ? 'macros' : viewParam` dentro de `VALID_VIEWS.includes(viewParam)` era inalcanzable (`'macro'` solo existe en `LEGACY_VIEW_MIGRATIONS`).
2. `core/app-state.js`: parámetro `prov` sin uso en `macroForDepartment(dept, prov)`; ramas redundantes para `LIMA REGION NORTE` y `LIMA REGION SUR` en `departmentLabel` que ya estaban cubiertas por `DEPARTMENT_LABELS`.
3. `executive/executive-context.js`: función `rainfallSummary(payload)` sin ningún invocador.
4. `olmoearth.js`: wrapper `esc(value)` redundante teniendo `escapeHtml` desestructurado de `OlmoCore`.
5. `apps/api/rainfall.py`: import sin uso `API_VERSION`; parámetro keyword sin uso `model: Any = None` en `active_geometry_version`.

### D. Special Cases (ramas `if/elif` reemplazables por tablas)
1. `core/app-state.js`: `canonicalMacro` usaba 5 ramas `if` en lugar de un `Set` (`VALID_MACRO_SET`).
2. `core/detail-panel.js`: `formatNodeDisplay` usaba cadena `if / else if` para `N2` / `N1.5` / `N1` en lugar del mapa `NODE_KIND_LABELS`.

---

## 2. Rediseño aplicado (First Principles)

1. **Fuente única de formateo en `OlmoCore` (`core/app-state.js`)**:
   - Se añadieron `fmtNumber`, `fmtDec`, `fmtMoney`, `fmtMoneyCompact` y `fmtPct` a `window.OlmoCore`.
   - `detail-panel.js`, `executive-context.js`, `olmoearth.js` y las pestañas ejecutivas delegan en estas funciones preservando el 100% de sus firmas públicas y comportamiento ante valores nulos (`'Sin dato'`).
2. **Fuente única de severidad climática y ordenamiento de tablas en `OlmoExecutiveContext`**:
   - Se añadieron `RAIN_SEVERITY_META`, `rainSeverityBadgeHtml` y `sortHeaderHtml` en `executive-context.js`.
   - `tab-panorama.js`, `tab-lluvias.js` y `tab-inversiones.js` consumen estos helpers compartidos.
   - Se consolidaron `filterUnitSummaries` y `buildQueryUrl` en `executive-context.js`.
3. **Grilla territorial reutilizable en `core/detail-panel.js`**:
   - `renderTerritorialKpis(territorio, gridAttr)` ahora alimenta también `renderRegionDetail` y `renderT2Detail`.
4. **Helper compartido de filtros en `apps/api/rainfall.py` y reutilización de constantes en `apps/api/olmoearth.py`**:
   - Se extrajo `_apply_rainfall_filters(...)` para `query_rainfall_rows` y `rainfall_monitor`.
   - `olmoearth_metrics` reutiliza `RAIN_INDEX_CANONICAL` y `RAIN_LEVELS` desde `.rainfall`.

---

## 3. Archivos modificados

- `apps/dashboard/static/dashboard/js/core/app-state.js`
- `apps/dashboard/static/dashboard/js/core/app-router.js`
- `apps/dashboard/static/dashboard/js/core/detail-panel.js`
- `apps/dashboard/static/dashboard/js/executive/executive-context.js`
- `apps/dashboard/static/dashboard/js/executive/tabs/tab-panorama.js`
- `apps/dashboard/static/dashboard/js/executive/tabs/tab-inversiones.js`
- `apps/dashboard/static/dashboard/js/executive/tabs/tab-lluvias.js`
- `apps/dashboard/static/dashboard/js/olmoearth.js`
- `apps/api/rainfall.py`
- `apps/api/olmoearth.py`
- `docs/architecture/UNTANGLE_DECISION_LOG.md`

---

## 4. Pendientes / Riesgos diferidos

- **Descomposición modular de `apps/api/olmoearth.py` (3,800+ líneas) y ruptura completa del ciclo `olmoearth.py <-> rainfall.py`**: No se movieron funciones públicas entre archivos Python porque múltiples suites de pruebas (`tests.py`, `test_rainfall_monitor_api.py`, `tests_t2_postgis.py`) importan y parchean símbolos directamente sobre `apps.api.olmoearth`.
- **Lectura de `window.appState.macro` dentro de `OlmoCore.canonicalDepartment`**: Se mantuvo sin cambios porque la desambiguación de `"LIMA"` sin sufijo depende del contexto activo en flujos heredados.
- **Unificación de `OlmoRainfall.CLASSES` (`map/layers/layer-rainfall.js`) con `OlmoExecutiveContext.RAIN_SEVERITY_META`**: La capa del mapa usa una escala cromática propia (`#EBF0F0`, `#fcd34d`, etc.) distinta a las clases CSS de badges ejecutivos (`sev-*`), por lo que se mantuvo separada.

---

## 5. Decisiones Arquitectónicas `v3.1.0-stable` (`2026-11-17`, commits `192728b`, `0b1d661`, `57dc563`)

1. **Desacoplamiento de Tab 3 · Lluvias respecto a Inversiones y ancla climatológica histórica**:
   - **Problema**: Tab 3 (`tab-lluvias.js`) mezclaba cartera de inversiones con el monitoreo hidrometeorológico, duplicando el dominio de Tab 2 (`tab-inversiones.js`), y el empalme Observado → Pronóstico carecía de referencia visual de la normal histórica CPC.
   - **Decisión**: Se desacopló `tab-lluvias.js` de la lógica de inversiones (manteniendo el cruce de inversiones solo en Panorama/Inversiones y en el endpoint `rainfall_monitor`). En el gráfico de empalme Observado → Pronóstico se añadieron barras de ancla normal histórica CPC (`exec-fcst-bar-normal` y `exec-fcst-normal-cap`). Además, al consultar lluvia en nivel `N1`, se mantiene el fallback automático `t2-n1_5` → `t2-n1`.
2. **Alertas de lluvia orientadas a futuro (`+1..+15d`) y corrección de alcance regional (Lambayeque / 11 regiones)**:
   - **Problema**: Las alertas ejecutivas dependían de `&estado=alerta` sobre el monitor observado, ocultando departamentos (ej. Lambayeque y 11 regiones) que presentaban alertas en el pronóstico futuro cuando su ventana observada reciente estaba normal.
   - **Decisión**: Se reorientaron las alertas de `tab-lluvias.js` hacia los horizontes de pronóstico (`+1`, `+3`, `+7`, `+15` días) mediante `forecastAlertInfo` (clasificación extrema/intensa/sequía o `ratio >= 1.5`) y se eliminó el filtro restrictivo `&estado=alerta` en la consulta del monitor, verificado en `tests/qa/test_qa_15_lambayeque_and_future_alerts.spec.js`.
3. **Integración de Tab 4 · Interrupciones SUNASS y conciliación geoespacial `N1`/`N1.5` (`SectorConciliacion`)**:
   - **Problema**: Los datos de interrupciones SUNASS vivían aislados en PostGIS sin exposición en el dashboard ejecutivo ni en la API, y la discrepancia entre nombres departamentales/provinciales de SUNASS (ej. `APURÍMAC`, `LIMA`/`CALLAO`) y las 5 macrorregiones canónicas de T-v2 producía conteos en cero al filtrar.
   - **Decisión**: Se creó `apps/api/interrupciones.py` (`/api/olmoearth/metrics/interrupciones/matriz/` y `/api/v1/...`) y `apps/dashboard/static/dashboard/js/executive/tabs/tab-interrupciones.js` (Tab 4), alineando `MACRO_BY_DEPT` y `MACROS_ORDER = ("Norte", "Centro", "Sur", "Oriente", "Lima")` con `olmoearth_common.MACRO_BY_DEPARTMENT` y normalizando Lima/Callao en `_canonical_region`. Se estableció un doble modo explícito en `scope_meta.matching_mode`: `"territorial_texto"` en `nacional`/`macro`/`region` (incluye eventos sin geometría confiable) y `"geoespacial_t2"` en `n1`/`n1_5` filtrando por `SectorConciliacion.estado == 'asignado'`. Verificado en `apps/api/test_interrupciones_dept.py`, `tests/qa/test_qa_14_interrupciones_matriz.spec.js` y `tests/qa/test_qa_16_interrupciones_dept_bug.spec.js`.
4. **KPIs canónicos (`#executive-canonical-kpis`) exclusivos de Tab 1 · Panorama**:
   - **Problema**: La barra `#executive-canonical-kpis` se mostraba de forma persistente en todas las pestañas ejecutivas, generando ruido visual sobre las vistas especializadas de Inversiones, Lluvias e Interrupciones.
   - **Decisión**: En `apps/dashboard/static/dashboard/js/olmoearth.js` (`renderExecutiveTab`), `#executive-canonical-kpis` se oculta automáticamente (`canonicalKpis.hidden = (tab !== 'panorama')`) en cualquier pestaña distinta a `panorama`.

---

## 6. v4 Codebase Untangle Review (2026-11-18)

Alcance revisado:
- Rust v4: `rust_server/src/` (`lib.rs`, `main.rs`, `config.rs`, `db.rs`, `error.rs`, `frontend.rs`, `contract.rs`, `operator.rs`, `core_api.rs`, `maps_api.rs`) y `rust_olmoearth/src/` (`lib.rs`, `common.rs`, `handlers.rs`, `t2.rs`, `rainfall.rs`, `inversiones.rs`, `interrupciones.rs`).
- Frontera Python ↔ Rust: `apps/api/` (`urls.py`, `contract.py`, `views.py`, `interrupciones.py`, `rainfall.py`, `olmoearth_common.py`, `olmoearth_t2.py`, `olmoearth_inversiones.py`, `olmoearth.py`) y `apps/catalog/models.py`.
- Frontend JS: `apps/dashboard/static/dashboard/js/` (`core/app-state.js`, `services/api-client.js`, `rainfall-banner.js`, `executive/executive-context.js`, `executive/tabs/tab-lluvias.js`, `executive/tabs/tab-inversiones.js`, `olmoearth.js`).

> **Estado**: Refactorización estructural parcial ejecutada el `2026-11-18` (ver **§ 6.4 Items resueltos**). Los cambios mayores de arquitectura (unificación total de `AppState`/`AppError` entre `rust_server` y `rust_olmoearth`, política unificada de caché/errores SQL y retiro de vistas HTTP Python en `apps/api/`) permanecen pendientes de aprobación/fase siguiente.

### 6.1 Problemas detectados (Step 2)

#### A. Hidden Links (constantes, lógica y contratos duplicados)
1. **Doble implementación completa del backend HTTP (Python Django vs Rust Axum) sin contrato compartido**:
   - `docker-compose.v4.yml:5-24` levanta `rust_server` (`8081`), mientras `docker-compose.yml:176,273` y `docker-compose.prod.yml:59,119` siguen apuntando a Django (`app:8000`).
   - Cada endpoint en `apps/api/urls.py:19-65` tiene un espejo manual en `rust_server/src/core_api.rs:22-45`, `rust_server/src/maps_api.rs:20-29` y `rust_olmoearth/src/lib.rs:19-88`, duplicando `apps/api/contract.py:12-100` en `rust_server/src/contract.rs:5-112` y el directorio EPS (`apps/api/views.py:365,556` vs `rust_server/src/operator.rs:14-64,124`).
   - Ya existe deriva de versiones entre capas: `rust_olmoearth/src/common.rs:17` (`API_VERSION = "20261102-06"`), `apps/dashboard/static/dashboard/js/core/app-state.js:8` (`'20261105-02'`), `olmoearth.js:4` (`20261105-06`) y `services/api-client.js:3` (`20261102-07`).
2. **Normalización territorial y reglas de Lima/Callao replicadas en 5+ módulos**:
   - `rust_olmoearth/src/common.rs:19-26,115-180,386-422` (`LIMA_*`, `macro_by_department`, `t2_unit_prefixes`, `normalize`, `department_map`), `rust_olmoearth/src/interrupciones.rs:57-107` (`canonical_region`, `normalize_dept_filter`), `rust_server/src/operator.rs:66-77` (`norm_text`, `norm_unit_name`), `apps/api/olmoearth_common.py:132-139`, `apps/api/interrupciones.py:25-85` y `apps/dashboard/static/dashboard/js/core/app-state.js:23-54,236-284`.
   - **Deriva activa**: ante `"LIMA"` sin provincia ni `macroHint`, `app-state.js:252-258` resuelve `'LIMA REGION NORTE'`, mientras `rust_olmoearth/src/interrupciones.rs:92` y `apps/api/interrupciones.py:80` resuelven `LIMA_METROPOLITANA_CALLAO`.
3. **Alias, umbrales y severidades de lluvia duplicados en Rust, Python y JS**:
   - `rust_olmoearth/src/handlers.rs:782-785` (`olmoearth_metrics`) vuelve a listar literalmente `"lluvia" | "precipitacion" | "precipitacion_diaria_mm" | "rainfall_daily_mm" | "rainfall"` en lugar de reutilizar `RAIN_INDEX_ALIASES` / `canonical_index_code` de `rust_olmoearth/src/rainfall.rs:25-63` (mismo bug ya corregido en Python el `2026-11-16`).
   - `rust_olmoearth/src/rainfall.rs:16-114,1514-1518` duplica `RAIN_LEVELS`, `SEVERITY` y umbrales SPI de `apps/api/rainfall.py:16,557-559,801-802`.
   - En JS, `executive/tabs/tab-lluvias.js:79-126` mantiene una copia local de `FORECAST_ALERT_RANK` y `forecastAlertInfo` idéntica a `executive/executive-context.js:95-139`.
4. **Utilidades internas duplicadas o inconsistentes dentro de Rust**:
   - `round2`: duplicada en `rust_server/src/contract.rs:37-39` y `rust_olmoearth/src/common.rs:574-576`.
   - Parseo de fechas ISO: triplicado en `rust_olmoearth/src/rainfall.rs:232-244` (`parse_iso_date`), `rust_olmoearth/src/interrupciones.rs:179-186` (`parse_iso_date_default`) y `rust_olmoearth/src/handlers.rs:788-798` (`parse_opt_date`).
   - Consulta de versión geométrica T2 activa: `rust_olmoearth/src/t2.rs:599-611` (`active_t2_geometry_version`) consulta `catalog_t2geometry` sin `ORDER BY updated_at DESC`, mientras `rust_olmoearth/src/rainfall.rs:246-260` (`active_geometry_version`) sí ordena por `updated_at DESC` y mapea niveles no-T2 a `"t2-n1"`.
   - TTLs de caché dispersos e inconsistentes: `CACHE_TTL_SECS = 1800` (`rust_olmoearth/src/handlers.rs:35`) y `FIN_MAP_TTL_SECS = 1800` (`rust_olmoearth/src/inversiones.rs:14`), frente a cachés sin expiración en `rust_olmoearth/src/t2.rs:51-53` (`read_geojson`) y `rust_olmoearth/src/common.rs:553-557` (`AppCaches`).
5. **Mensaje de timeout desacoplado del parámetro en Frontend**:
   - `apps/dashboard/static/dashboard/js/services/api-client.js:68` hardcodea `'La solicitud superó el tiempo de espera (20 s).'` aunque `opts.timeout` sobrescriba `API_TIMEOUT_MS` (`api-client.js:17`).

#### B. Needless Links (acoplamiento a internos volátiles / mezcla de responsabilidades)
1. **Doble `AppState` y doble formato de errores HTTP en el binario Rust**:
   - `rust_server/src/db.rs:7-10` define `AppState { pool, config }` y `rust_server/src/error.rs:8-65` define `AppError`, mientras `rust_olmoearth/src/common.rs:482-496,560-563` define otro `AppState { pool, caches }` y `json_error` (con `X-API-Version` y CORS), integrados en `rust_server/src/lib.rs:29-31,93-105`.
2. **Archivos monolíticos que mezclan HTTP, SQL, fallback GeoJSON y caché**:
   - `rust_olmoearth/src/handlers.rs` (2,275 líneas), `rust_olmoearth/src/t2.rs` (2,227 líneas), `rust_server/src/core_api.rs` (2,603 líneas), `rust_server/src/maps_api.rs` (1,479 líneas) y `apps/dashboard/static/dashboard/js/olmoearth.js` (2,950 líneas).
   - `rust_olmoearth/src/t2.rs:80-100` exporta `get_query_params` / `form_urlencoded_parse` (parser manual de query-string), obligando a `interrupciones.rs:6` y `rainfall.rs:5` a acoplarse al módulo `t2` para leer query params.
3. **Bypass del cliente HTTP central en Frontend**:
   - `apps/dashboard/static/dashboard/js/rainfall-banner.js:18-54` usa `fetch(...)` directo en lugar de `OlmoApi.apiFetch`, perdiendo `AbortController`, timeout y caché de sesión.

#### C. Surplus (código muerto, wrappers triviales, capas redundantes)
1. **Vistas HTTP Python en `apps/api/` superadas por Rust en v4**:
   - `apps/api/views.py`, `views_lote.py`, `olmoearth.py`, `rainfall.py` e `interrupciones.py` quedan redundantes frente a `rust_server` + `rust_olmoearth` una vez completado el corte a v4 (solo `apps/catalog/` y `apps/core/` siguen siendo necesarios para ORM/migraciones/loaders).
2. **Exportaciones y fallbacks muertos en Frontend JS**:
   - `apps/dashboard/static/dashboard/js/core/app-state.js:31-32,347-348`: `LIMA_NORTE_PROVINCIAS` y `LIMA_SUR_PROVINCIAS` se definen y exportan en `OlmoCore`, pero ningún archivo JS los consume.
   - `apps/dashboard/static/dashboard/js/executive/tabs/tab-lluvias.js:79-126`: bloque fallback de 36 líneas para `FORECAST_ALERT_RANK` / `forecastAlertInfo` cuando `executive-context.js` siempre se carga antes.
   - `apps/dashboard/static/dashboard/js/executive/executive-context.js:336-340`: fallback local en `fmtPct` (y formateadores hermanos) ya provistos por `OlmoCore`.
   - `apps/dashboard/static/dashboard/js/olmoearth.js:16,39-45`: alias `hasValidNumber = hasFiniteNum` y wrappers triviales `apiErrorMessage` / `apiFetch`.

#### D. Special Cases (ramas ad-hoc, defaults silenciosos, errores tragados)
1. **Departamento por defecto hardcodeado**:
   - `rust_server/src/maps_api.rs:1262-1264` (`diagnostic_clusters_geojson`) asigna `"AMAZONAS"` si falta el parámetro `departamento`.
2. **Fallback silencioso a `'NORTE'` en JS**:
   - `apps/dashboard/static/dashboard/js/core/app-state.js:271-280` (`macroForDepartment`) devuelve `'NORTE'` para cualquier departamento no reconocido, ocultando errores de normalización.
3. **Errores de base de datos tragados silenciosamente**:
   - `rust_olmoearth/src/interrupciones.rs:205-206,214`: `latest_load_meta` convierte errores SQL en `Value::Null` (`.ok().flatten()`) y errores al decodificar `summary` en `json!({})` (`.unwrap_or_else(|_| json!({}))`), ocultando posibles discrepancias de tipo/esquema en `catalog_interrupcioncarga.summary` (`models.JSONField` en `apps/catalog/models.py:470`).
   - `rust_olmoearth/src/rainfall.rs:257-259,281-283,291-293,325-326,341-342` y `rust_olmoearth/src/t2.rs:608-610,619`: usan `.ok().flatten()` / `.unwrap_or_default()`, haciendo indistinguible una caída de PostgreSQL de una consulta sin filas.
   - `apps/dashboard/static/dashboard/js/rainfall-banner.js:54` y `executive/tabs/tab-inversiones.js:350`: `.catch(() => {})` descarta errores sin telemetría ni log.

---

### 6.2 Propuestas de rediseño (Step 3 · First Principles)

1. **Consolidar una única fuente de verdad para el dominio territorial y reglas climáticas (Rust + JS)**:
   - Unificar `normalize`, `canonical_region`, `macro_by_department`, `parse_iso_date`, `round2` y `active_geometry_version` en un crate/módulo compartido (`rust_olmoearth::common` o un crate interno `sunass_domain`) consumido por `rust_server` y `rust_olmoearth`.
   - En `rust_olmoearth/src/handlers.rs:782-785`, reemplazar la lista manual de alias de lluvia por `rainfall::RAIN_INDEX_ALIASES` / `canonical_index_code`.
   - En JS, eliminar las copias en `tab-lluvias.js:79-126`, las constantes sin uso `LIMA_*_PROVINCIAS` en `app-state.js:31-32` y alinear la regla de `"LIMA"` sin provincia con `interrupciones.rs`.
2. **Unificar `AppState`, manejo de errores, query-parsing y política de caché en el servidor Rust**:
   - Eliminar el segundo `AppState` y `json_error` de `rust_olmoearth/src/common.rs` integrando `AppCaches` + headers (`X-API-Version` desde una sola constante) en `rust_server::AppState` y `rust_server::AppError`.
   - Reemplazar `t2::get_query_params` por `axum::extract::Query` (o un extractor compartido) para romper el acoplamiento de `interrupciones.rs` y `rainfall.rs` hacia `t2.rs`.
   - Centralizar una política explícita de caché con TTL/invalidación para `METADATA_CACHE`, `EXECUTIVE_CACHE`, `KPIS_CACHE`, `FIN_MAP_CACHE` y `AppCaches`, y dejar de tragar errores SQL en `rainfall.rs`, `t2.rs` e `interrupciones.rs` (propagar `503`/`500` con logging estructurado).
3. **Definir frontera limpia Python ↔ Rust y plan de retiro de vistas HTTP Django**:
   - Mantener Python (`apps/catalog/`, `apps/core/`) exclusivamente para modelos, migraciones e ingesta/ETL, y retirar las vistas HTTP duplicadas de `apps/api/` (`views.py`, `olmoearth*.py`, `rainfall.py`, `interrupciones.py`) una vez que `docker-compose.yml` y `docker-compose.prod.yml` apunten a `rust_server`.
   - Mientras convivan ambos backends, generar o validar el contrato JSON mediante pruebas de paridad automáticas sobre los endpoints críticos.
4. **Completar la modularización de `olmoearth.js` y unificar el cliente HTTP en Frontend**:
   - Migrar `rainfall-banner.js` a `OlmoApi.apiFetch`, corregir el mensaje dinámico de timeout en `services/api-client.js:68` y eliminar wrappers muertos (`olmoearth.js:16,39-45`) y fallbacks redundantes (`executive-context.js:336-340`).

---

### 6.3 Recomendaciones opcionales (pendientes de confirmación del usuario)

De acuerdo con la metodología `untangle-codebase`, antes de modificar código se recomienda confirmar con el usuario:
1. **Comentarios (Comments)**: ¿Limpiar cabeceras `Version: ...` desfasadas y comentarios de transición (`"Rust port of ..."`) cuando se refactoricen los módulos, conservando los comentarios de decisiones arquitectónicas (`D1`–`D5`)?
2. **Pruebas (Tests)**: ¿Consolidar las pruebas de paridad/contrato directamente contra `rust_server` + `rust_olmoearth` y retirar las pruebas unitarias acopladas a vistas HTTP Python (`apps/api/test_olmoearth.py`, `tests.py`) una vez que se apruebe el retiro del servidor HTTP Django?

---

### 6.4 Items resueltos (2026-11-18)

- **A.1 (`API_VERSION`)**: Alineada la constante `API_VERSION` en `apps/dashboard/static/dashboard/js/core/app-state.js` (`'20261102-06'`) con `rust_olmoearth/src/common.rs` (`"20261102-06"`).
- **A.2 (Normalización territorial Lima/Callao)**: Unificadas `canonical_region`, `normalize_dept_filter` y `macro_for_canonical_region` en `rust_olmoearth/src/common.rs` (reutilizando `department_map()` y `macro_by_department()`, re-exportadas desde `rust_olmoearth/src/interrupciones.rs`), y alineado `canonicalDepartment` en `apps/dashboard/static/dashboard/js/core/app-state.js` para resolver `"LIMA"` sin provincia ni `macroHint` (o con `macroHint = "LIMA"`) y `"CALLAO"` hacia `'LIMA METROPOLITANA - CALLAO'`.
- **A.3 (Alias de lluvia y pronóstico)**: Reemplazada la lista literal de alias diarios en `rust_olmoearth/src/handlers.rs` (`olmoearth_metrics`) por `RAIN_INDEX_ALIASES` + `canonical_index_code` de `rust_olmoearth/src/rainfall.rs`; eliminada la copia local de `FORECAST_ALERT_RANK` y el fallback de `forecastAlertInfo` en `apps/dashboard/static/dashboard/js/executive/tabs/tab-lluvias.js` reutilizando `executive.forecastAlertInfo` (`executive-context.js`).
- **A.5 (Mensaje dinámico de timeout)**: Corregido `apps/dashboard/static/dashboard/js/services/api-client.js` para reportar dinámicamente `Math.round(timeoutMs / 1000)` en lugar de `20 s` fijo.
- **B.2 (`get_query_params`)**: Movidos `get_query_params` y sus helpers de decodificación desde `rust_olmoearth/src/t2.rs` hacia `rust_olmoearth/src/common.rs`, eliminando el acoplamiento de `interrupciones.rs`, `rainfall.rs` y `handlers.rs` hacia `t2`.
- **B.3 (`rainfall-banner.js`)**: Migrado `apps/dashboard/static/dashboard/js/rainfall-banner.js` a `OlmoApi.apiFetch` (con `AbortController`, timeout y caché de sesión de 5 min) y registro de errores no-abort en consola.
- **C.2 (Surplus JS)**: Eliminados los exports sin uso `LIMA_NORTE_PROVINCIAS` / `LIMA_SUR_PROVINCIAS` en `core/app-state.js` y los wrappers triviales `apiFetch` / `apiErrorMessage` en `olmoearth.js`.

---

## 7. Refactor integral v4.1 (`untangle-codebase` + Comments + Tests, 2026-11-18)

### 7.1 Infraestructura, Contenedores y Celery/Redis
- **Separación `worker` vs `beat`** (`docker-compose.yml`, `docker-compose.prod.yml`, `Dockerfile`, `docker/entrypoint.sh`): eliminadas variables y restos de servidor web (`PORT=8000`, `EXPOSE 8000`, `staticfiles`, `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `HEALTHCHECK_MODE`, `RUN_MIGRATIONS`, `COLLECTSTATIC`, `boto3`, `gunicorn`); `beat` quedó desacoplado sin `depends_on: db` (`WAIT_FOR_DB=0`), solo en red `backend` (sin `egress`), con volumen dedicado `beat_data:/var/lib/celerybeat` y healthcheck por proceso en `/proc`.
- **Purga de servicios retirados**: eliminadas referencias residuales a `minio`, `app`, `reverse-proxy`, `app_static` y `Queue("exports")` en `docker-compose.prod.yml`, `Makefile`, `.env.example`, `water_monitor/settings.py` y `scripts/lluvia/actualizar_lluvia_diaria.sh`.
- **Celery unificado**: movido `redis_task_lock` a `water_monitor/celery.py` (cerrando el cliente Redis) y aplicado a `sync_mef_task` y `sync_geoinvierte_nacional_task`; `sync_chirps_observed_rainfall_task` importa `active_geometry_version` desde `apps.catalog.t2` y elimina `/tmp/chirps_*.npz` en `finally:`; eliminada `apps/analytics/tasks.py:rebuild_priority_features`.

### 7.2 Backend Rust (`rust_server/` y `rust_olmoearth/`)
- **Helpers y tablas T2 unificadas en `rust_olmoearth::common`**: consolidados `title_case`, `t2_db_nivel`, `t2_display_nivel`, `round2`, `norm_text`/`normalize`, `accepts_gzip` y `sha256_etag` (retirada la dependencia directa `sha2 = "0.10.9"` de `rust_server/Cargo.toml`). Extendido `canonical_kpi_level` para aceptar alias de `n2` y eliminado `_unused_round2_check` / ramas inalcanzables en `operator.rs`.
- **SQL y observabilidad en `rust_server`**: extraídas constantes `PERU_BBOX_SQL` y `CIERRE_STATUS_SQL`, helpers `censo_column_for_indicator` y `push_cp_admin_filters` en `maps_api.rs` (retirando el `where_qb` muerto), y añadidos `tracing::warn!` en fallbacks de consulta SQL en `core_api.rs` y `maps_api.rs`.

### 7.3 Backend Python/Django (`apps/`)
- **Dependencias en capas (`core`/`catalog` → `analytics` → `api`)**: creados `apps/core/contract.py` (`MissingReason`, `metric()`) y `apps/core/territory.py` (reglas territoriales y Lima/Callao); movidos `filtered_projects_from_params` y `extract_devengado_info` a `apps/analytics/services.py` y `active_geometry_version` a `apps/catalog/t2.py`, rompiendo la circularidad `analytics ↔ api`.
- **Desacoplamiento ETL/comandos**: movidos helpers MEF (`make_scope_key`, `fetch_all_records`, `normalize_cui`) desde `sync_inversiones_mef.py` hacia `apps/ingestion/mef.py` y lógica compartida de lluvia T2 hacia `apps/catalog/rainfall_zonal.py`, eliminando imports entre management commands; tabla `VIEW_SPEC` y logging explícito en `apps/api/olmoearth_t2.py`.

### 7.4 Frontend (`home.html`, `olmoearth.css`, `js/`)
- **Núcleo unificado en `OlmoCore` (`core/app-state.js`)**: consolidados `normalizeText`, `paletteColorFor`, `splitNodeId`, `formatNodeDisplay` y `resolveScope`, eliminando duplicados en `detail-panel.js`, `executive-context.js`, `layer-region.js`, `layer-t2.js`, `tab-panorama.js`, `tab-interrupciones.js` y `olmoearth.js`.
- **Desacoplamiento y poda**: corregido `view !== 'macros'` en `map/map-manager.js:renderOverlays`, movido `downloadCsv` a `services/export-service.js`, reemplazados `onclick` inline por listeners delegados, expuestos getters públicos en `OlmoRainfall`, retirados `#legend-overlay-wrap`, scripts muertos (`layer-cuencas.js`, `layer-lluvias.js`), `.exec-voronoi-*` y números nacionales hardcodeados.

### 7.5 Comentarios y Pruebas
- Retirados comentarios redundantes que solo repetían el código y depuradas aserciones tautológicas/`#[ignore]` obsoletos en `rust_olmoearth/tests/contract_v41.rs` y `apps/ingestion/tests.py`.
- Verificación Rust offline: `rust_olmoearth` (`contract_tests` 8/8 + `contract_v41` 5/5) y `rust_server` (`integration_tests` 12/12) en verde.


---

## 8. Consolidación estructural y preparación colaborativa GitHub (`untangle-codebase` + Comments + Tests, 2026-12-29)

### 8.1 Reordenamiento de carpetas por dominio y retiro de legado
- **Workspace Rust unificado (`rust/`)**: `rust_server/` y `rust_olmoearth/` se consolidaron bajo un único Cargo workspace (`rust/Cargo.toml`, `rust/Cargo.lock`, `rust/Dockerfile`, `rust/crates/server`, `rust/crates/olmoearth`).
- **Backend Python/Celery aislado (`backend/`)**: `manage.py`, `water_monitor/` y las apps activas (`core`, `catalog`, `ingestion`) pasaron a `backend/`. Se retiraron las capas HTTP/web superadas por Rust (`apps/api/`, `apps/analytics/`, `water_monitor/urls.py`, `apps/core/contract.py`, `admin.py`, `sync_inversiones_mef.py`, `test_sync_inversiones_mef.py`, `rest_framework`, `django_filters`, `boto3`, `gunicorn`, `Queue("analytics")`).
- **Internalización de `t2_forma/` y eliminación de duplicados (`modulos/` y `archive/`)**: los 4 módulos Python activos de `modulos/territorio_olmoearth/t2/` (`derivacion.py`, `lector_forma.py`, `agrupacion_n15.py`, `agrupacion_n15_final.py`) pasaron a `backend/apps/catalog/t2_forma/`, permitiendo retirar el espejo duplicado de 265 archivos (`modulos/`) y la carpeta histórica `archive/` (138 archivos).
- **Frontend estático desacoplado (`frontend/`)**: `apps/dashboard/templates/dashboard/home.html` y `apps/dashboard/static/dashboard/{css,js}` pasaron a `frontend/{index.html,css,js}` sin tags de plantilla Django (`{% load static %}` / `{% static %}`). Se retiraron los scripts muertos `layer-cuencas.js` y `layer-lluvias.js`.
- **Datos de runtime vs. insumos pesados (`data/`)**: los 15 activos de runtime leídos por Rust (`<= 34 MB` c/u) se consolidaron en `data/olmoearth/`. Los zips/GeoJSON históricos >50 MB (`insumos_colab.zip`, `peru_limites_provincial.geojson`) y las capturas QA (36 MB) salieron de Git, manteniendo los activos regenerables locales en `data/mapa_t2/` y `data/local/` (ignorados por `.gitignore` y documentados en `data/README.md`).

### 8.2 Problemas estructurales y bugs resueltos
- **Seguridad (clave MapTiler)**: eliminada la clave hardcodeada en `frontend/js/map/map-manager.js`; ahora se inyecta opcionalmente desde `MAPTILER_API_KEY` vía `rust/crates/server/src/frontend.rs` (`<meta name="maptiler-api-key">`) con fallback automático a teselas OpenStreetMap.
- **Hidden links eliminados**:
  - `backend/apps/catalog/interrupciones_saneamiento_loader.py` dejó de leer un JSON dentro de `docs/`; `referencia_viviendas_eps_inei2017.json` vive ahora en `backend/apps/catalog/data/`.
  - `backend/apps/core/linking/reglas.py` dejó de autocargar implícitamente `docs/v3/vinculos/piloto2/datos/seleccion.json` antes de consultar PostGIS; los fixtures de regresión se movieron a `backend/apps/core/linking/tests/fixtures/`.
  - `backend/apps/ingestion/mef.py` ahora respeta `settings.MEF_ENDPOINT`.
  - `frontend/css/olmoearth.css` eliminó el bloque `:root` duplicado de 51 líneas, dejando `frontend/css/tokens.css` como única fuente de verdad (añadiendo `--surface`, `--border`, `--brand-primary`, `--ink-strong`).
- **Bugs reales corregidos**:
  - `backend/apps/core/territory.py`: `departments_for_region("LIMA METROPOLITANA - CALLAO")` devolvía `{"LIMA"}` omitiendo `"CALLAO"`; corregido con `r.startswith("LIMA METROPOLITANA")`.
  - `rust/crates/server/src/maps_api.rs`: filtro `solo_brecha` ahora exige `p.active = true` en paridad con `core_api.rs`; completada la clase `5` en `bivar_description` y reemplazado `"Clase None"` por `"Sin dato"`.
  - `rust/crates/olmoearth/src/t2.rs`: añadido `ORDER BY updated_at DESC LIMIT 1` en `active_t2_geometry_version` y eliminada la consulta SQL descartada (`sql_v3`) en `postgis_node_cui_costs`.
  - `rust/crates/server/src/core_api.rs`: compilación única de regex `RE_PARENS` vía `LazyLock` y corregido nombre de función en `tracing::warn!`.
  - `frontend/js/`: corregidos 4 bugs de doble ejecución de eventos (`[data-open-rainfall-map]`, `[data-open-cui-360]`/`[data-open-ccpp-360]`, `bindScopeActions` sobre `#exec-matrix-host`, y backdrop de `<dialog>`), eliminada complejidad `O(N²)` en `layer-rainfall.js:styleFor`, deduplicados `filterItemsByScope` (`tab-lluvias.js`), `bindRainfallAlertNodes` (`olmoearth.js`) y `downloadCsv` (`export-service.js`), y retirado ~100 líneas de código muerto en `executive-context.js`.
- **Colaboración GitHub**: añadidos `CONTRIBUTING.md`, `SECURITY.md`, `data/README.md`, `docs/README.md`, `.github/workflows/ci.yml` y `.github/pull_request_template.md`; saneadas todas las rutas absolutas locales de desarrollador en código y documentación.
