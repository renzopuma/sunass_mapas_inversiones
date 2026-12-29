# 06. Frontend Dual y Estrategia de Calidad QA (`v4`)

Este documento especifica la arquitectura del frontend dual (**Mapa Interactivo** y **Lectura Ejecutiva**), la **responsividad móvil/tablet `v4`**, el panel lateral multinivel, la **Ficha 360°**, el empalme visual **Observado → Pronóstico**, la matriz de gravedad de **Interrupciones SUNASS** y la estrategia de pruebas automatizadas (**101 tests Django** + suites Playwright **QA 10–19**) de la plataforma **SUNASS Mapas de Inversiones** (`v4`).

Todas las rutas, símbolos, identificadores DOM, clases CSS, contratos y casos de prueba aquí descritos han sido verificados directamente en:
- `rust/crates/server/src/frontend.rs` (entrega de `/` y `/static/*` en `v4`) y `apps/dashboard/views.py`, `apps/dashboard/urls.py`, `frontend/index.html`
- `frontend/js/core/` (`app-state.js`, `app-router.js`, `detail-panel.js`)
- `frontend/js/services/` (`api-client.js`, `export-service.js`)
- `frontend/js/map/` (`layer-registry.js`, `map-manager.js`, `layers/*`)
- `frontend/js/executive/` (`tab-registry.js`, `executive-context.js`, `tabs/tab-panorama.js`, `tab-inversiones.js`, `tab-lluvias.js`, `tab-interrupciones.js`)
- `frontend/js/olmoearth.js`, `rainfall-banner.js`, `main.js`
- `frontend/css/tokens.css`, `olmoearth.css`
- `apps/api/test_interrupciones_dept.py`
- `tests/qa/test_qa_10_ficha360_panel_executive.spec.js`, `test_qa_11_executive_composite_kpis.spec.js`, `test_qa_12_executive_tables_ux.spec.js`, `test_qa_13_rainfall_forecast.spec.js`, `test_qa_14_interrupciones_matriz.spec.js`, `test_qa_15_lambayeque_and_future_alerts.spec.js`, `test_qa_16_interrupciones_dept_bug.spec.js`, `test_qa_17_lluvias_and_exec_nav.spec.js`, `test_qa_18_executive_ui_ux_contract.spec.js`, `test_qa_19_v4_responsive.spec.js`

---

## 1. Guía para lectores no técnicos

La interfaz de la plataforma está diseñada como un **visor dual**: con un solo clic en la barra superior se alterna entre explorar el territorio sobre un mapa cartográfico o analizar tablas, indicadores financieros y alertas climáticas en formato de informe gerencial, manteniendo siempre el mismo ámbito territorial seleccionado.

### 1.1 Mapa Interactivo vs. Lectura Ejecutiva

En la esquina superior derecha de la barra de navegación se encuentran los dos modos principales:

- **Mapa interactivo (`#btn-mode-map`)**: Muestra el mapa del Perú con polígonos territoriales a la izquierda y un **panel lateral** a la derecha. Es ideal para ubicar geográficamente una región, zona o subzona, activar la capa de lluvias observadas y consultar el detalle de un territorio específico. En este modo, la página permanece fija al alto de la pantalla para que el mapa nunca se pierda al desplazarse.
- **Lectura ejecutiva (`#btn-executive`)**: Oculta el mapa y despliega una vista de página completa con desplazamiento vertical normal, encabezada por una única barra canónica de navegación territorial (`#exec-nav-bar`: botón `#exec-btn-back-level`, migas `#exec-breadcrumb` y selectores `#exec-sel-n1` / `#exec-sel-n15`) sincronizada bidireccionalmente con la Vista Mapa (`window.appState` / `appRouter`), y **4 pestañas temáticas** (el antiguo bloque duplicado `#executive-canonical-kpis` permanece oculto de forma permanente):
  1. **`1. Panorama territorial`**: Resumen demográfico, financiero, gráfico de cuadrantes (avance de obra vs. presión hídrica), priorización de zonas críticas, tabla comparativa de subunidades y brechas censales INEI 2017.
  2. **`2. Inversiones`**: Cartera de proyectos de saneamiento (MEF / SSI), indicadores de ejecución, filtros por función/tipo/estado, búsqueda y tabla paginada con acceso directo a la Ficha 360°.
  3. **`3. Lluvias`**: Monitoreo hidrometeorológico desacoplado de inversiones, con alertas orientadas a futuro (`+1..+15d`), índice SPI empírico, gráfico continuo **Observado → Pronóstico** con anclas de normal histórica CPC y tabla priorizada de nodos.
  4. **`4. Interrupciones`**: Matriz de gravedad 5×5 (duración del corte × conexiones afectadas) sobre la base SUNASS (`saneada` o `cruda`), filtros por año/fecha/estado/tipo, detalle por celda, resumen por macrorregión y filtrado geoespacial `N1`/`N1.5`.

### 1.2 Navegación por el Panel Lateral de 5 niveles

El territorio peruano se organiza en **5 niveles jerárquicos** que pueden recorrerse desde los filtros superiores (`Macro`, `Región`), haciendo clic en el mapa o usando los botones del panel lateral derecho:

1. **Nacional (`PERU`)**: Vista inicial del país (`Perú · Regiones Oficiales`) con acceso a las 5 macroregiones (`Macro Norte`, `Macro Centro`, `Macro Sur`, `Macro Oriente` y `Ámbito Lima – Callao (SEDAPAL)`).
2. **Macroregión (`macro`)**: Muestra las regiones/departamentos que integran la macro seleccionada.
3. **Región / Departamento (`region`)**: Resume provincias, distritos, población, CCPP, brechas del Censo 2017, lluvias e inversiones de la región, y permite descender a sus zonas operativas.
4. **Zona Operativa (`N1`)**: Subdivisión intrarregional en zonas operativas (por ejemplo, `CUSCO_1`).
5. **Subzona Operativa (`N1.5`)**: Nivel operativo fino para focalización de inversiones y monitoreo hidrometeorológico (por ejemplo, `CUSCO_1.1`).

En cada nivel, el panel lateral muestra **migas de pan (*breadcrumbs*)** en la parte superior para volver con un clic a cualquier nivel padre, un botón **`↑ Subir a ...`**, un botón **`Explorar ... →`** para descender al siguiente nivel y el acceso **`Ver en vista ejecutiva →`**.

### 1.3 La Ficha 360° (Proyectos CUI y Centros Poblados CCPP)

Al hacer clic en **`Ver Ficha 360°`** dentro de la tabla de inversiones o en los resultados de búsqueda, se abre una ventana modal centrada (`#entity-360-dialog`) con cabecera fija y desplazamiento interno:

- **Ficha 360° de Proyecto (`CUI`)**: Presenta el Código Único de Inversiones, estado (incluyendo cierre F9 si aplica), prestador, 6 KPIs financieros (Costo Actualizado, PIM Actual, Devengado Acumulado, Avance Financiero, Avance Físico y Beneficiarios), cronograma de viabilidad y ejecución (D.L. 1280 / MEF), enlace al SSI oficial del MEF, la tabla de **Centros Poblados vinculados** (con nivel de evidencia `A`, `B` o `C`), la franja de pronóstico de lluvia de su nodo territorial y el botón **`📍 Ubicar en el mapa`**.
- **Ficha 360° de Centro Poblado (`CCPP`)**: Muestra el código INEI, puntaje de urgencia SUNASS, ubicación política y cuenca, nodos `T2` asignados, población y viviendas censadas, prestador y mecanismo de OyM, los **4 indicadores de brecha del Censo INEI 2017** (agua por red pública, continuidad 24h, alcantarillado por red y NBI, advirtiendo cuando la muestra es reducida `n < 30`), la lista de **Proyectos de Inversión vinculados** (desde donde se puede saltar a la Ficha 360° de cada CUI) y su franja de pronóstico.

### 1.4 Cómo leer el gráfico «Observado → Pronóstico» y las Alertas Combinadas

En la pestaña **`3. Lluvias`** aparece la tarjeta **«Empalme Observado → Pronóstico»**:

- **Línea vertical de corte (`Corte observado`)**: Separa el pasado real medido por satélite/estaciones (izquierda) de la predicción numérica del tiempo (derecha).
- **Zona izquierda — Pasado observado (mm)**: Tres barras y una línea sólida que muestran la lluvia acumulada reciente en el ámbito: últimos `15 días` (`-15d`), últimos `7 días` (`-7d`) y último día (`-1d`) hasta la fecha de corte (`observed_cutoff_date`).
- **Zona derecha — Futuro pronosticado (mm)**: Cuatro barras y una línea discontinua que muestran la lluvia acumulada esperada para los próximos `+1d`, `+3d`, `+7d` y `+15d` según el modelo meteorológico activo (`ECMWF-IFS-0.25` o `NOAA-GFS-0.25`).
- **Anclas de normal histórica CPC**: Detrás de las barras observadas y pronosticadas se dibujan barras semitransparentes con tope superior (`.exec-fcst-bar-normal` y `.exec-fcst-normal-cap`) que representan la normal histórica CPC para cada ventana/horizonte.
- **Franja compacta en Panel Lateral y Ficha 360°**: Debajo de los acumulados históricos del nodo aparece una franja con 4 tarjetas (`+1d`, `+3d`, `+7d`, `+15d`) indicando los milímetros pronosticados, el multiplicador frente a su normal histórica (por ejemplo, `2.1x`) y un punto de color según severidad.
- **Badge «Referencia climatológica cruzada vs. CPC»**: Informa con transparencia que el pronóstico proviene de un modelo atmosférico distinto al producto satelital histórico (`CPC`) usado como línea base climatológica (`mixed_product=true`).
- **Alerta combinada**: En la tabla de `3. Lluvias`, un nodo recibe la etiqueta **`Alerta combinada`** cuando **simultáneamente** ya presenta una anomalía observada activa (severidad `> 0` o estado de lluvia intensa/extrema o sequía) **y** al menos uno de sus horizontes pronosticados (`+1d`, `+3d`, `+7d` o `+15d`) proyecta lluvia intensa/extrema o una razón `ratio >= 1.5` respecto a su normal histórica. Esto señala territorios donde una situación hídrica ya crítica podría agravarse en los próximos días.

---

## 2. Arquitectura modular Frontend

### 2.1 Entrega en `v4` (Rust) / Django y carga sin *bundler*

El frontend no utiliza compiladores ni empaquetadores (*Webpack*, *Vite*, *Rollup*). Todo el código JavaScript se escribe en **ES6+ Vanilla** encapsulado en funciones autoejecutables (**IIFE**) que exponen APIs explícitas sobre `window`.

- **Entrega en `v4` (`rust/crates/server/src/frontend.rs`)**:
  - `home_handler` sirve `/` leyendo `frontend/index.html`, eliminando `{% load static %}` y reescribiendo `{% static '...' %}` a `/static/...` con cabecera `Cache-Control: no-store, no-cache, must-revalidate, max-age=0`.
  - `static_handler` sirve `/static/{*path}` con `ETag` (SHA-256), validación `If-None-Match` (`304 Not Modified`), `Cache-Control: public, max-age=3600` y compresión `gzip` (`gzip_middleware` en `rust/crates/server/src/lib.rs`).
- **Ruta y vista Django (referencia / stack legado `:8080`)**:
  - `apps/dashboard/urls.py` define `path("", home, name="dashboard-home")`.
  - `apps/dashboard/views.py` define `home(request)` decorado con `@require_GET`, renderizando `"dashboard/home.html"` con cabecera `Cache-Control: no-store, no-cache, must-revalidate, max-age=0`.
- **Orden estricto de carga en `frontend/index.html`**:
  1. Hojas de estilo: fuentes Google (`Plus Jakarta Sans` y `JetBrains Mono`), `leaflet@1.9.4/dist/leaflet.css`, `dashboard/css/tokens.css?v=20261114-01` y `dashboard/css/olmoearth.css?v=20261114-01`.
  2. Librería externa: `leaflet@1.9.4/dist/leaflet.js`.
  3. **Core y Servicios**:
     - `js/core/app-state.js` (`OlmoCore`, `window.appState`, `APP_VIEWS`, `APP_EXECUTIVE_TABS`)
     - `js/core/app-router.js` (`OlmoRouter` / `window.appRouter`)
     - `js/core/detail-panel.js` (`OlmoDetailPanel`)
     - `js/services/api-client.js` (`OlmoApi`, `window.apiFetch`)
     - `js/services/export-service.js` (`OlmoExport`)
  4. **Mapa y Capas**:
     - `js/map/layer-registry.js` (`OlmoLayerRegistry`)
     - `js/map/map-manager.js` (`OlmoMapManager`)
     - `js/map/layers/layer-macros.js`, `layer-region.js`, `layer-t2.js` (`OlmoT2Styles`), `layer-rainfall.js` (`OlmoRainfall`)
     - `js/rainfall-banner.js` (cargado con atributo `defer`)
     - `js/map/layers/layer-cuencas.js`, `layer-lluvias.js`
  5. **Lectura Ejecutiva y Pestañas**:
     - `js/executive/tab-registry.js` (`OlmoTabRegistry`)
     - `js/executive/executive-context.js` (`OlmoExecutiveContext`)
     - `js/executive/tabs/tab-panorama.js`, `tab-inversiones.js`, `tab-lluvias.js` (`?v=20261114-01`), `tab-interrupciones.js` (`?v=20261117-01`)
  6. **Orquestador y arranque**:
     - `js/olmoearth.js` (`window.applyState`, `window.openProject360`, `window.openCcpp360`, `window.olmoEarthApp`)
     - `js/main.js`: escucha `DOMContentLoaded` y ejecuta `window.olmoEarthApp.init()`.

```mermaid
flowchart TB
    HTML["home.html (Sin bundler, ?v=20261114-01)"] --> Core["Core: OlmoCore + OlmoRouter + OlmoDetailPanel"]
    HTML --> Svc["Servicios: OlmoApi + OlmoExport"]
    Core --> Map["Mapa: OlmoLayerRegistry + OlmoMapManager + layers/* + OlmoRainfall"]
    Core --> Exec["Ejecutiva: OlmoTabRegistry + OlmoExecutiveContext + tabs/*"]
    Svc --> Map
    Svc --> Exec
    Map --> App["Orquestador: olmoearth.js -> main.js (init)"]
    Exec --> App
```

### 2.2 Patrón `OlmoCore` (`core/app-state.js`)

Centraliza las constantes del dominio territorial, la normalización de nombres, el formateo y el estado global reactivo (`API_VERSION = '20261105-02'`):

- **Constantes territoriales**:
  - `PERU_BOUNDS`: `L.latLngBounds([[-18.35, -81.33], [-0.03, -68.65]])`.
  - `APP_VIEWS` (`views`): `['macros', 'region', 't2-n1', 't2-n1_5']`. *Nota*: `t2-n2` permanece accesible vía API para agregados auditables, pero se excluye intencionalmente de las pestañas navegables principales.
  - `APP_EXECUTIVE_TABS` (`executiveTabs`): `['panorama', 'inversiones', 'lluvias', 'interrupciones']`.
  - `MACRO_REGIONS` y **Regla D1**: `NORTE` (incluye `LIMA REGION NORTE`), `CENTRO`, `SUR` (incluye `LIMA REGION SUR`), `ORIENTE` y `LIMA` (`LIMA METROPOLITANA`, `CALLAO`, `LIMA METROPOLITANA - CALLAO`). Sin macro compartida.
  - `LIMA_NORTE_PROVINCIAS` (`BARRANCA`, `CAJATAMBO`, `CANTA`, `HUARAL`, `HUAURA`, `OYON`) y `LIMA_SUR_PROVINCIAS` (`CAÑETE`, `HUAROCHIRI`, `YAUYOS`).
  - `MACRO_COLORS`: `NORTE` `#066EC8`, `CENTRO` `#05509B`, `ORIENTE` `#46A500`, `SUR` `#73CD1E`, `LIMA` `#23D2FA`.
  - `RAINFALL_CLASSES`: Diccionario congelado (`Object.freeze`) con metadatos compartidos entre mapa y vista ejecutiva (`lluvia_extrema`, `lluvia_intensa`, `humedo`, `normal`, `estacion_seca`, `sequia_moderada`, `sequia_severa`, `sequia_extrema`, `no_calculable`, `sin_dato`), definiendo `label`, `execLabel`, `mapColor`, `severity`, `execCls` y `weight`.
- **Estado global (`window.appState`) y Pub/Sub**:
  - Propiedades iniciales: `view: 'macros'`, `macro: ''`, `department: ''`, `eje: ''`, `t2Parent: ''`, `t2ParentView: ''`, `t2NodeId: ''`, `selectedT2Node: ''`, `overlayPc: true`, `overlayProv: true`, `overlayCaptured: true`, `executive: false`, `executiveTab: 'panorama'`, `execSort: 'poblacion_influencia'`, `execSeedFilter: 'ALL'`, `search: ''`.
  - `subscribe(fn)` registra observadores y devuelve una función de desuscripción; `notifyStateChange(newState)` notifica a todos los suscriptores.
- **Helpers clave**: `canonicalDepartment(value, macroHint)`, `canonicalMacro(value)`, `macroForDepartment(dept)`, `departmentLabel(value)`, `fmtNumber`, `fmtDec`, `fmtMoney`, `fmtMoneyCompact`, `fmtPct`, `hasFiniteNum`, `escapeHtml`, `isAuxiliarySeed`, `seedCategoryLabel`.

### 2.3 Enrutamiento bidireccional (`core/app-router.js`)

Expone `window.appRouter` / `window.OlmoRouter`:

- **`read()`**: Parsea `window.location.search`. Aplica `LEGACY_VIEW_MIGRATIONS` (`macro → macros`, `eje → t2-n1`, `voronoi-pc → t2-n1_5`, `t2-n2 → t2-n1_5`). Si no hay `view`, infiere `t2-n1` si existe `eje`, `region` si existe `dept`, o `macros` por defecto. Lee `macro`, `dept` (canonizado vía `OlmoCore.canonicalDepartment`), `node`/`t2NodeId`, `n1`/`n1_5`, `executive=1`, `tab` y `q`. Si `view === 't2-n1_5'` y `node` tiene formato `<DEPTO>_<N1>.<N15>`, infiere automáticamente `t2Parent = node.split('.')[0]`.
- **`write(state, replace)`**: Serializa el estado activo a query string (`macro`, `dept`, `eje` solo en modo ejecutivo, `n1`/`n1_5`, `node`, `view` si `!== 'macros'`, `executive=1`, `tab` si `!== 'panorama'`, `q`) y actualiza el historial mediante `history.pushState` (o `replaceState` si `replace === true`) solo cuando la URL difiere de la actual.
- **`onNavigate(callback)`**: Escucha el evento `popstate` del navegador y reinyecta `callback(read())`.

### 2.4 `OlmoLayerRegistry` y `OlmoMapManager`

- **`OlmoLayerRegistry` (`map/layer-registry.js`)**: Registro declarativo basado en `Map` con `registerLayer(id, config)`, `getLayer(id)`, `hasLayer(id)` y `getAllLayers()`. Cada capa declara `id`, `title`, `endpoint`, `colorFor`/`style`, `pointToLayer`, `onEachFeature`, `filter`, `legend`/`legendFor` y `fitBounds`.
- **`OlmoMapManager` (`map/map-manager.js`)**:
  - `initMap('map')`: Instancia Leaflet con `maxBounds: PERU_BOUNDS`, `maxBoundsViscosity: 0.8`, `minZoom: 4`, `maxZoom: 16`, centrado en `[-9.19, -75.01]` zoom `5`. Usa teselas raster de `512px` (`zoomOffset: -1`) de **MapTiler Outdoor v4**. Expone `window.leafletMap` y `window.__olmoMap`.
  - `loadLayer(view, department, macro, apiFetch, apiVersion, options)`: Consulta `/api/olmoearth/layers/<canonicalView>/?representacion=mapa&...&v=<apiVersion>` con caché local `layerCache` y fallback automático de `macros` a `region`. Valida que la respuesta sea `FeatureCollection`.
  - `renderMapLayer(data, view, options)`: Filtra hijos por `t2ParentId` en `t2-n1_5` / `t2-n2`, renderiza `L.geoJSON`, enlaza tooltips sticky, eventos hover/click y **accesibilidad por teclado** (`tabindex="0"`, `role="button"`, `aria-label`, activación con `Enter` o `Space`).
  - `renderT2ParentContours(features, selectedParentId)`: Crea el pane `t2ParentPane` (`zIndex: 420`, `pointerEvents: 'none'`) para dibujar contornos de los padres `N1` sobre sus subzonas sin interceptar clics.
  - `updateActiveT2Styles(view, options)`: Reestiliza dinámicamente la capa activa cuando se enciende/apaga el monitor de lluvia o cambia la métrica/ventana sin volver a descargar la geometría.

### 2.5 `OlmoTabRegistry` y `OlmoExecutiveContext`

- **`OlmoTabRegistry` (`executive/tab-registry.js`)**: Registro basado en `Map` con `registerTab(id, config)`, `getTab(id)`, `hasTab(id)` y `getAllTabs()` (filtra `tab.enabled !== false`).
- **`OlmoExecutiveContext` (`executive/executive-context.js`)**:
  - **Resolución de ámbito**: `stateSnapshot()`, `kpisContext()` (resuelve `nacional`, `macro`, `region`, `n1`, `n1_5`), `investmentContext()` (incluye soporte para `t2-n1`, `t2-n1_5`, `t2-n2` y herencia de `t2Parent`).
  - **Consultas API**: `fetchKpis(opts)` contra `/api/olmoearth/<nivel>/<id>/kpis/`, `investmentUrl(ctx, params)` contra `/api/olmoearth/<nivel>/<id>/inversiones/`, `fetchRainfallForecast(options)` contra `/api/v1/olmoearth/metrics/rainfall/forecast/`.
  - **Barra única territorial (`#exec-nav-bar`) y sincronización bidireccional**: La navegación territorial en Lectura Ejecutiva se consolida en `#exec-nav-bar` (`#exec-btn-back-level`, `#exec-breadcrumb`, `#exec-sel-n1`, `#exec-sel-n15`), sincronizada en doble vía con `window.appState` y `appRouter` al alternar con la Vista Mapa.
  - **KPIs superiores (`renderCanonicalKpis`)**: `#executive-canonical-kpis` permanece permanentemente oculto (`hidden` en `home.html` y `renderCanonicalKpis()`), evitando duplicación visual. Para la integración de alertas futuras `+1..+15d` en `tab-panorama.js`, `scopedRainfallSummary` enriquece `data.lluvia.nodos_en_alerta` combinando el monitor observado con `fetchRainfallForecast`.
  - **Cálculos derivados (`computeDerivedMetrics`)**: Calcula en cliente cuando no vienen precalculados: `avanceFinancieroPct`, `avanceCostoPct`, `brechaFinanciera`, `pimPorCcpp`, `proyectosPor100Ccpp`, `ruralidadPct`, `pcPct`, `urbanoPct`, `costoPerCapita`, `brechaPerCapita`, `pimPerCapita` y `ratioDevengadoPim`.
  - **Regla estricta de datos faltantes**: Ningún dato ausente se sustituye por `0`; se muestra explícitamente `'Sin dato'`.
  - **Navegación cruzada (`navigateToScope`)**: Permite saltar entre niveles en modo ejecutivo o volver al mapa (`executive: false`) actualizando `window.applyState`.

### 2.6 `OlmoApi` (`ApiClient`) y `OlmoExport`

- **`OlmoApi` (`services/api-client.js`)**:
  - `apiFetch(url, opts)`: Timeout fijo de `20000 ms` (`API_TIMEOUT_MS`), cancelación automática de solicitudes previas con la misma `key` mediante `AbortController` (`apiInflight`), y caché de sesión en memoria `apiSessionCache` controlada por `ttl` en milisegundos.
  - `apiErrorMessage(error)`: Silencia `AbortError` (retorna `''`), prioriza `error.detail` del cuerpo JSON o devuelve mensaje HTTP/conexión legible.
  - `clearCache()`: Limpia `apiSessionCache`.
- **`OlmoExport` (`services/export-service.js`)**:
  - `exportMapGeoJson(activeData, view, department, macro)`: Descarga `olmoearth_<view>_<dept|macro|peru>.geojson`.
  - `exportExecutiveCsv(metadata, macro, department)`: Genera `resumen_ejecutivo_<ambito>.csv` desde `metadata.unit_summaries`.
  - `exportInvestmentsCsv(stateOrProjects, scopeId)`: Si recibe un arreglo de filas, genera un CSV con BOM UTF-8 (`\ufeff`); si recibe `appState`, redirige al endpoint servidor `/api/proyectos/export.csv?...`.

---

## 3. Especificación funcional de vistas

### 3.1 Vista Mapa (`#map-view`)

#### Capas cartográficas registradas
| ID de capa | Archivo | Endpoint | Estado por defecto | Estilo / Simbología |
| :--- | :--- | :--- | :--- | :--- |
| `macros` | `layer-macros.js` | `/api/olmoearth/layers/macros/` | Activa inicial | Color por macro (`MACRO_COLORS`), más contorno blanco de regiones superpuesto (`renderOverlays`). |
| `region` | `layer-region.js` | `/api/olmoearth/layers/region/` | Activa al filtrar macro o elegir pestaña | Color determinista por hash del departamento sobre `REGION_PALETTE`. |
| `t2-n1` | `layer-t2.js` | `/api/olmoearth/layers/t2-n1/` | Activa al descender a región/N1 | Relleno por departamento (`regionColor`), borde por macro (`regionOutline`) y 5 patrones de trazo (`N1_VARIANTS`). |
| `t2-n1_5` | `layer-t2.js` | `/api/olmoearth/layers/t2-n1_5/` | Activa al descender a N1.5 | Mismo color base regional, borde discontinuo `4 3` (`weight: 1.9`), contornos padre `N1` en `t2ParentPane`. |
| `t2-n2` | `layer-t2.js` | `/api/olmoearth/layers/t2-n2/` | Solo programática / API | Resalta hijos enfocados (`#23D2FA`) y marca subzonas terminales con trazo `5 3`. |
| `cuencas` | `layer-cuencas.js` | `/api/olmoearth/layers/cuencas/` | `enabled: false` | Punto de extensión preparado (ANA / Aqueduct). |
| `lluvias` | `layer-lluvias.js` | `/api/olmoearth/layers/lluvias/` | `enabled: false` | Punto de extensión preparado (avisos SENAMHI Rojo/Naranja/Amarillo). |

#### Monitor hidrometeorológico sobre el mapa (`OlmoRainfall` en `layer-rainfall.js` + `olmoearth.js`)
- **Activación**: Disponible cuando la vista es `t2-n1`, `t2-n1_5` o `t2-n2` mediante el checkbox `#chk-rainfall` en `#rainfall-controls` (o desde el banner superior `#rainfall-freshness` gestionado por `rainfall-banner.js`).
- **Controles (`home.html`)**:
  - Serie temporal (`#rainfall-mode`): `observed` (*Observado histórico*, por defecto) o `forecast` (*Pronóstico +1 a +15 días*). Al cambiar a `forecast`, `olmoearth.js` oculta `[data-rainfall-observed-row]`, muestra `[data-rainfall-forecast-row]` y deshabilita las métricas `zscore` y `percentile` en `#rainfall-metric`.
  - En modo **Observado**: fecha observada (`#rainfall-date` + botón `#rainfall-latest` para `'latest'`) y ventana acumulada (`#rainfall-window`: `1`, `7` defecto, `15` o `30` días).
  - En modo **Pronóstico**: horizonte (`#rainfall-forecast-horizon`: `+1`, `+3`, `+7` defecto, `+15` días) y etiqueta de emisión (`#rainfall-forecast-meta` con `model_name · issue_date · issue_cycle`).
  - Métrica de color (`#rainfall-metric`): `classification` (defecto), `anomaly_pct` (escala `-100..100%` divergente), `zscore` (`-3..3` SPI empírico divergente), `percentile` (`0..100` secuencial), `anomaly` (mm divergente) y `value_mm` (mm secuencial).
- **Reglas de datos**: Una sola llamada a `/api/olmoearth/metrics/rainfall/monitor/?nivel=<level>&fecha=<date>&limite=5000` (y `&ancestro=<parentId>` obligatorio en `t2-n2`) trae las 4 ventanas; cambiar de ventana o métrica recalcula en memoria (`rebuildRows`) sin nueva petición HTTP. Los nodos sin fila publicada se pintan en gris `#C6CBCB` (`RAINFALL_MISSING_COLOR`) y nunca se interpretan como `0 mm`.

### 3.2 Lectura Ejecutiva (`#executive-view`)

Al activar `#btn-executive`, se agrega la clase `body.is-executive`, lo que oculta `#map-view`, `#rainfall-freshness` y, en móvil (`390×844`), el botón `.drawer-toggle` (`body.is-executive .drawer-toggle { display: none; }`), desbloquea el scroll vertical en `#main-content` (`overflow-y: auto`) y garantiza cero desbordamiento horizontal. La navegación territorial única reside en `#exec-nav-bar` (`#exec-btn-back-level`, `#exec-breadcrumb`, `#exec-sel-n1`, `#exec-sel-n15`) con sincronización bidireccional contra `window.appState` / `appRouter`. En accesibilidad y tokens (`tokens.css`, `olmoearth.css`), `.executive-tab.is-active` alcanza contraste WCAG AA (`6.95:1`) y el foco visible usa `--sunass-blue-deep` / `--app-focus`.

#### Pestaña `1. Panorama territorial` (`#exec-panorama`, `tab-panorama.js`)
1. **Navegación única y enriquecimiento hídrico**: Se eliminó la barra duplicada `.exec-scope-bar` (delegando el ámbito a `#exec-nav-bar`) y `tab-panorama.js` enriquece `data.lluvia.nodos_en_alerta` con alertas de pronóstico futuro vía `scopedRainfallSummary`.
2. **Bento Grid de resumen (`.exec-bento-grid`)**:
   - *Estructura y Cobertura Territorial*: CCPP totales, PC, Zona urbana, Rural/otros, Población total, Unidades N1 / N1.5 y barra proporcional Urbano vs. Rural.
   - *Desempeño Financiero e Intensidad*: Proyectos, PIM/CCPP, Costo actualizado (+ per cápita), PIM vigente / Devengado acumulado (`ratioDevengadoPim`), Brecha / Saldo por ejecutar (+ per cápita), barra de progreso `Avance sobre Costo Act.`, avance ponderado, densidad (`proyectosPor100Ccpp`), barra apilada `Composición de cartera por tipo` (`PI / PIP`, `IOARR`, `IRI / Programas`, `Otros`) y franja de estado hídrico.
3. **Matriz Cuadrante SVG (`quadrantChartHtml`)**: Gráfico `viewBox="0 0 680 276"` que cruza **Avance sobre Costo Actualizado (%)** (eje X) vs. **|Anomalía 7d| (%)** (eje Y). El tamaño de cada burbuja es proporcional a la brecha financiera (o población), las líneas punteadas marcan las medianas y el cuadrante superior izquierdo destaca la *«Zona crítica: alta presión + bajo avance»*. Hacer clic en una burbuja navega a esa subunidad.
4. **Priorización Ejecutiva (`prioritySectionHtml`)**: Hasta 4 tarjetas ordenadas por `priorityScore(child)` (combina severidad hídrica, proporción de nodos en alerta y brecha de ejecución/ausencia de proyectos).
5. **Matriz Comparativa (`.exec-matrix-table`)**: Tabla con buscador instantáneo (`#panorama-search-input`), ordenamiento por 8 columnas (`data-exec-sort`, con `aria-sort` en `<th scope="col">`) y botones por fila (`Explorar`, `Inversiones`, `Ver en mapa`).
6. **Brechas Censo INEI 2017 × Cartera (`[data-panorama-censo]`)**: Muestra indicadores censales y calcula el indicador compuesto **«Brecha S/ por vivienda sin servicio»** (`brechaFinanciera / max(agua_sin_red_viv, desague_sin_red_viv, sin_continuidad_24h_viv)`).

#### Pestaña `2. Inversiones` (`#exec-inversiones`, `tab-inversiones.js`)
1. **Metadatos y banner nodal**: Territorio, Periodo, Unidad, Fuente y chip de disponibilidad. Si hay nodo T2 activo, muestra `#btn-clear-node-filter` (los selectores locales `#inv-select-n1` / `#inv-select-n15` fueron retirados al unificarse en `#exec-nav-bar`).
2. **Resumen de 6 tarjetas (`.investment-summary-6`)**: Proyectos (con conteo multinodo), Costo actualizado (con `% Saneamiento`), Ejecución acumulada (`PIM anual`), Avance sobre costo (con barra de progreso), Brecha por ejecutar y **Concentración Top-5 CUI** (`top5_costo_pct`). Incluye nota de cobertura (`proyectos_con_costo` de `total_proyectos`).
3. **Analítica visual (`.exec-inv-analytics-grid`)**: Dos tarjetas Bento con barras apiladas para **Mix de Cartera (PI / IOARR / IRI)** y **Calidad de Georreferenciación** (`CCPP exacto` `#46A500`, `Coordenada` `#066EC8`, `Distrito (aprox.)` `#C6CBCB`), más pills de distribución por estado (`por_estado`).
4. **Barra de herramientas y tabla paginada (`.investment-table`)**:
   - Filtros facetados dinámicos `#inv-filter-funcion`, `#inv-filter-tipo` y `#inv-filter-estado` (se renderizan cuando hay 2 o más categorías).
   - Búsqueda `#inv-search-input` (debounce `200 ms`), paginación (`PAGE_SIZE = 15`, `#inv-prev-page`, `#inv-next-page`), ordenamiento servidor (`data-inv-sort`: `cui`, `nombre`, `costo`, `devengado`, `avance`, con `aria-sort` en `<th scope="col">`), exportación CSV de la vista (`#inv-export-csv`) y botón `.btn-open-cui360` por fila.

#### Pestaña `3. Lluvias` (`#exec-lluvias`, `tab-lluvias.js`)
En `v3.2`, la pestaña `3. Lluvias` opera **desacoplada de la cartera de inversiones**, muestra todos los nodos monitoreados del ámbito (alertas primero y resaltadas) y prioriza tanto alertas observadas como orientadas a futuro (`+1..+15d`):
1. **Resumen de 6 tarjetas y glosario Popover API**: `Nodos en alerta` (`N1 · N1.5` con conteo lluvia/sequía), `Población en alerta (N1/N1.5)` (con `% del ámbito`), `Máximo acumulado 30d`, `Pico de intensidad (SPI)`, `Pronóstico máx. (+15d)` y `Alertas combinadas`. Incluye botones `.exec-glossary-btn` con `popovertarget` y `popover="auto"` para explicar **`SPI`**, **`Alerta combinada`** y **`Cobertura válida`**.
2. **Perfil de Amenazas Hídricas (`.exec-rain-mix-card`)**: Barra apilada por severidad (`Lluvia intensa/extrema`, `Sequía severa/extrema`, `Sequía moderada` con tonos diferenciados ámbar/naranja `#b45309` / `#d97706`), conteo de desacople `7d vs 30d` (`Evento súbito 7d` si `|z7|>=1.5` y `|z30|<1.0`; `Estrés persistente` si ambos `>=1.5` con mismo signo; `Acumulado 30d` si `|z30|>=1.5` y `|z7|<1.0`), promedio `30d` en alerta y cobertura válida promedio.
3. **Empalme Observado → Pronóstico (`[data-exec-forecast-block]`, `Cálculo directo del nivel`)**:
   - Usa pronóstico directo por nivel (`Cálculo directo del nivel`) en `t2-nacional`, `t2-macro`, `t2-region`, `t2-n1` y `t2-n1_5`, construyendo la serie `[-15d, -7d, -1d, +1d, +3d, +7d, +15d]` ponderada por `area_km2` cuando hay múltiples nodos. Si `selectedLevel === 't2-n1_5'` no tiene ítems de pronóstico en el ámbito, aplica **fallback al empalme `t2-n1`** (`spliceForecastPayload` / `spliceForecastItems`).
   - Renderiza un SVG responsivo `viewBox="0 0 720 205"` (`svg.exec-forecast-svg`) con fondo diferenciado para pasado (`.exec-fcst-zone-obs`) y futuro (`.exec-fcst-zone-fcst`), línea vertical de corte (`Corte observado` en `cutoffX = padL + slotW * 3`), barras ancla de normal histórica CPC (`.exec-fcst-bar-normal` y `.exec-fcst-normal-cap`), 3 barras observadas (`.exec-fcst-bar-obs`) + polilínea sólida (`.exec-fcst-line-obs`), línea puente y 4 barras pronosticadas (`.exec-fcst-bar-fcst`) + polilínea discontinua (`.exec-fcst-line-fcst`).
4. **Toolbar y tabla paginada (`.canonical-table`)**:
   - Selector de nivel (`Zonas N1` vs. `Subzonas N1.5`) y pills de filtro por tipo de anomalía (`Todas`, `Lluvia`, `Sequía`, `Combinada` vía `[data-lluvias-state-filter]`) con `aria-pressed`, buscador `#lluvias-search-input`, paginación en cliente (`PAGE_SIZE = 20`) y exportación CSV `#lluvias-export-csv` del conjunto filtrado completo.
   - Muestra todos los nodos monitoreados del ámbito ordenados con las alertas primero (`nodePriorityScore(node, fcstItem)` descendente) y resaltadas mediante `.exec-rain-row-alert`. Cada fila incluye badge de severidad (`effectiveAlertState`), etiqueta `Alerta combinada` cuando aplica, tag de desacople, celda `.lluvias-windows-cell` (`minmax(max-content, 1fr)`) con los 4 chips observados (`1/7/15/30 d`), chips de pronóstico, población y botón **`Ver en mapa`** (que activa `OlmoRainfall.setEnabled(true)` y navega al nodo en el mapa).

#### Pestaña `4. Interrupciones` (`#exec-interrupciones`, `tab-interrupciones.js`)
1. **Sincronización con ámbito global**: Consume `GET /api/v1/olmoearth/metrics/interrupciones/matriz/` enviando `desde`, `hasta`, `base` (`saneada` por defecto o `cruda`), `estados`, `tipos` y el ámbito territorial activo (`macro`, `departamento`, o `nivel=n1|n1_5&node_id=...`).
2. **Filtros interactivos (`.interr-filters`)**:
   - Chips de `Año de inicio` generados desde la lista completa `data.years` (no desaparecen al filtrar un único año).
   - Rango de fechas sin recorte visual (`.interr-dates`: `#interr-desde`, `#interr-hasta`).
   - `Estado del corte` (`vigente`, `abierto_antiguo`, `cerrado`, `programado`), `Tipo` (`programado`, `no_programado`) y `Base de cálculo` (`saneada` vs. `cruda`).
3. **6 tarjetas de resumen (`.interr-tiles`)**: `Crítico`, `Alto`, `Medio`, `Bajo` (con porcentaje formateado mediante `Intl.NumberFormat('es-PE')` sobre clasificados), `Sin clasificar` y `Eventos en el filtro`.
4. **Matriz de gravedad 5×5 (`#interr-matriz`) y drilldown (`#interr-detalle`)**:
   - 25 celdas con botones nativos `<button type="button" class="interr-cell-btn" aria-pressed>` dentro de cada `<td>` (filas = tiempo de corte, columnas = conexiones afectadas). Al hacer clic en una celda se abre `#interr-detalle` con `.interr-detail-table` ordenada por `conexiones_hora` descendente, paginación incremental de 50 filas (`#interr-mas-detalle`) y botón `#interr-cerrar-detalle`.
5. **Resumen por macrorregión (`#interr-resumen`) y nota geoespacial**:
   - La tabla `#interr-resumen` (5 macrorregiones incluyendo `Lima` + fila `Total`) se muestra **únicamente en ámbito nacional** (`!state.macro && !state.departamento && !state.nodeId`).
   - En niveles `N1` / `N1.5` (`scope_meta.matching_mode === 'geoespacial_t2'`), muestra la nota de cobertura geoespacial explicando el solape por `SectorConciliacion`.

### 3.3 Panel lateral multinivel y Ficha 360°

- **Panel lateral (`#detail-panel`, `detail-panel.js` + `olmoearth.js`)**:
  - En desktop ocupa `minmax(320px, 380px)` en la grilla `.map-view`.
  - Sin entidad seleccionada (`#panel-empty`), `renderScopeSummary()` muestra métricas del ámbito y `hydrateScopeSummaryKpis()` hidrata `OlmoDetailPanel.renderScopeKpiFicha` desde `/api/olmoearth/<nivel>/<id>/kpis/?include_children=false`.
  - Con entidad seleccionada (`#feature-detail`), `renderDetail()` delega en `renderMacroDetail`, `renderRegionDetail` o `renderT2Detail`, e hidrata asincrónicamente inversiones (`/inversiones/`), brechas censales (`/metricas/`), unidades N2 afectadas y la franja compacta **Pronóstico (+1d / +3d / +7d / +15d)** (`[data-t2-rainfall-forecast]`).
- **Ficha 360° (`#entity-360-dialog`, `olmoearth.css` + `olmoearth.js`)**:
  - Geometría del modal: `width: min(880px, calc(100vw - 24px))`, `max-height: min(88vh, calc(100dvh - 24px))`, `overflow: hidden`. En `[open]` usa `display: flex; flex-direction: column`.
  - Cabecera sticky `.entity-360-heading`: `padding: 16px 24px` (`14px 16px` en `<= 640px`).
  - Cuerpo desplazable `.entity-360-body`: `padding: 20px 24px 28px; margin-top: 0; overflow-y: auto` (`16px 16px 24px` en `<= 640px`), garantizando márgenes internos `>= 16px` en desktop y móvil.
  - Grillas responsivas: `.ficha-meta-grid` y `.ficha-censo-grid` (2 columnas en desktop, 1 en `<= 640px`); `.ficha-demografia-grid` (3 columnas en desktop, 1 en `<= 640px`). Tablas de vínculos contenidas con `overflow-x: auto; max-height: 220px`.
  - Incluye el slot `[data-ficha360-rainfall-forecast]` para mostrar la franja compacta de pronóstico del nodo `N1.5`/`N1` asociado.

### 3.4 UI/UX Responsiva `v4` y Resiliencia de Red (`olmoearth.css`, `home.html`, `api-client.js`)

La versión **`v4`** consolida la experiencia adaptativa en móvil (`390×844`), tablet (`768×1024`) y escritorio (`1440×900`):

- **Bottom sheet en Mapa (`@media (max-width: 800px)`, `olmoearth.css`)**:
  - `.map-view` cambia a `flex-direction: column`, reservando `min-height: 58dvh` para `#map` / `.map-stage`.
  - `#detail-panel` (`.detail-panel`) se convierte en un *bottom sheet* con barra superior colapsada (`max-height: 76px`) y expansión táctil (`is-expanded`, `max-height: min(56dvh, 460px)`, `overscroll-behavior: contain`).
- **Objetivos táctiles `>= 44×44px` (`@media (pointer: coarse), (max-width: 768px)`)**:
  - `.drawer-toggle`, `.mode-switch-btn`, `.scope-reset-btn`, `.exec-back-level-btn`, `.back-level-btn`, `.map-layer-pill`, `.executive-tab`, `.exec-zone-select`, `.button`, `.icon-button`, `.rainfall-latest`, `.exec-breadcrumb-btn` y `.footer-link` garantizan `min-block-size: 44px` (y `min-inline-size: 44px` en `.icon-button`; `.exec-glossary-btn` amplía su área táctil con `::after { inset: -10px }`).
- **Grillas KPI adaptativas**:
  - `.kpi-grid`, `.investment-summary` y `.investment-summary-6` se adaptan a `1` columna en móvil (`<= 560px`), `2` columnas en tablet (`601px..1024px`) y `>= 3` columnas en escritorio.
- **`#entity-360-dialog` como *bottom sheet* móvil + `closedby="any"`**:
  - En `@media (max-width: 640px)`, `#entity-360-dialog.entity-360-dialog` ocupa `100vw` (`max-height: 92dvh`, `border-radius: 16px 16px 0 0`, `padding-bottom: env(safe-area-inset-bottom, 0px)`).
  - Tanto `#methodology-dialog` como `#entity-360-dialog` en `home.html` declaran `closedby="any"` para cierre nativo por *backdrop* o tecla `Esc`, con `overscroll-behavior: contain` en `dialog:modal` y `dialog::backdrop`.
- **Optimización de renderizado (`content-visibility: auto`)**:
  - `.exec-bento-card`, `.interr-panel`, `.exec-table-wrap`, `.ficha-360-section`, `.exec-forecast-card` y `#search-results .detail-card` aplican `content-visibility: auto` y `contain-intrinsic-size: auto none auto 280px` para diferir el costo de pintado fuera de pantalla.
- **Cancelación y deduplicación de peticiones (`AbortController`, `api-client.js`)**:
  - `OlmoApi.apiFetch(url, opts)` mantiene `apiInflight` (por `key`, abortando la petición anterior si cambia la `url` o reutilizando la promesa si es idéntica), `apiInflightByUrl` (deduplicación compartida cuando `ttl > 0`), `apiSessionCache` en memoria, timeout de `20 s` (`API_TIMEOUT_MS = 20000`) y helpers `abortKey(key)` / `abortPrefix(prefix)` para evitar condiciones de carrera durante cambios rápidos de filtro o pestaña.

---

## 4. Estrategia de Calidad y Pruebas Automatizadas

### 4.1 Suite Backend Django (`101` tests en 5 módulos principales)

El núcleo de contratos REST, modelos PostGIS, agregación territorial, pronóstico de lluvias e interrupciones SUNASS se valida con **101 tests unitarios e integración** de Django distribuidos en 5 módulos:

| Módulo de prueba | Cantidad de tests | Cobertura principal |
| :--- | :---: | :--- |
| `apps.api.test_olmoearth` | `48` | Endpoints `/api/olmoearth/metadata/`, `/layers/*`, `/kpis/`, `/inversiones/`, `/metricas/`, `/executive/`, filtros por macro/región/nodo y contratos JSON. |
| `apps.api.tests` | `32` | Endpoints de proyectos `/api/proyectos/`, `/ssi/`, `/export.csv`, centros poblados `/api/centros-poblados/`, `/prioridad/` y búsqueda. |
| `apps.api.test_interrupciones_dept` | `10` | Normalización `_norm_dept`, alineamiento `MACRO_BY_DEPT` vs. `olmoearth_common.MACRO_BY_DEPARTMENT`, `Lima` en `MACROS_ORDER`, filtros de Apurímac/Ayacucho/Ica/Lima/Callao, lista completa `years`, jerarquía `N1`/`N1.5` y validación `400`. |
| `apps.api.tests_t2_postgis` | `6` | Consultas espaciales PostGIS para la jerarquía `T2` (`N1`, `N1.5`, `N2`), filtros de ancestro y consistencia geométrica. |
| `apps.api.test_rainfall_forecast` | `5` | Contrato de `GET /api/v1/olmoearth/metrics/rainfall/forecast/`, horizontes `+1/+3/+7/+15d`, `observed_recent`, `mixed_product` y metadata de pronóstico en monitor. |
| **Total** | **`101`** | **Ejecución íntegra sin fallos (`OK`)**. |

**Comando de ejecución (dentro del contenedor `app` o entorno con Django/PostGIS configurado):**
```bash
docker compose exec app python manage.py test \
  apps.api.test_olmoearth \
  apps.api.tests \
  apps.api.test_interrupciones_dept \
  apps.api.tests_t2_postgis \
  apps.api.test_rainfall_forecast
```

*(Adicionalmente, el repositorio incluye `apps/api/test_rainfall_monitor_api.py` (`9` tests) y pruebas `pytest` de lógica pura y zonificación en `apps/catalog/test_postgis_t2_contract.py`, `apps/catalog/test_rainfall_monitor.py` y `apps/catalog/test_rainfall_zonal.py`.)*

### 4.2 Suites E2E Playwright (`QA 10` – `QA 19`)

Las suites E2E están escritas en Node.js usando `playwright` (`^1.64.1` declarado en `package.json`) y se ejecutan contra el servidor en vivo (`http://127.0.0.1:8082/` para Rust `v4` o `http://127.0.0.1:8080/` para el proxy legado, configurable vía `BASE_URL`). Generan capturas de evidencia en `test-results/reverification/` y fallan con código de salida `1` ante cualquier aserción incumplida o error de página (`pageerror`).

| Suite | Archivo | Casos / Verificaciones | Viewports probados | Qué verifica exactamente |
| :--- | :--- | :---: | :--- | :--- |
| **QA 10** | `tests/qa/test_qa_10_ficha360_panel_executive.spec.js` | `3` | `1440×900`, `390×844` | **`QA-360-001`**: Ficha 360° abierta (`[open]`), padding horizontal `>= 16px` en `.entity-360-heading` y `.entity-360-body`, contención de tabla CCPP sin desbordamiento.<br>**`QA-PANEL-5LVL`**: Recorrido dinámico de los 5 niveles (`Nacional → Macro → Región → N1 → N1.5`) verificando cero overflow en `#panel-content`, breadcrumbs sin solapamiento y presencia de KPIs.<br>**`QA-EXEC-PANORAMA-LLUVIAS`**: Vista Ejecutiva (`1. Panorama` + `3. Lluvias`) sin interferencia ni visibilidad de `#map` en desktop y móvil. |
| **QA 11** | `tests/qa/test_qa_11_executive_composite_kpis.spec.js` | `4` | `1440×900`, `390×844` | **`QA-EXEC-COMPOSITE-001`**: Tab 1 Panorama con KPIs per cápita, barra apilada de mix, burbujas en `.exec-quad-svg` (`>= 2`), tarjetas Censo 2017 (`>= 4`) y `Brecha S/ por vivienda sin servicio`.<br>**`QA-EXEC-COMPOSITE-002`**: Tab 2 Inversiones con 6 tarjetas, Pareto Top-5 CUI, `% Saneamiento`, 2 tarjetas analíticas (Mix + Georref), filtros facetados, ordenamiento y CSV.<br>**`QA-EXEC-COMPOSITE-003`**: Tab 3 Lluvias desacoplada con filtros `Lluvia / Sequía`, `% del ámbito`, barra de perfil de amenazas, SPI, 4 chips `1/7/15/30d` y CSV.<br>**`QA-EXEC-SCROLL-001`**: Scroll vertical real con rueda del ratón en `.app-main` (`overflow-y: auto` en `body.is-executive`) y bloqueo (`overflow-y: hidden`) al volver al mapa. |
| **QA 12** | `tests/qa/test_qa_12_executive_tables_ux.spec.js` | `3` (× 3 viewports) | `1440×900`, `1280×800`, `390×844` | **`QA-EXEC-TABLE-001`** (`.exec-matrix-table` en Panorama), **`QA-EXEC-TABLE-002`** (`.investment-table` en Inversiones) y **`QA-EXEC-TABLE-003`** (`#lluvias-table-container .canonical-table` en Lluvias): cero desbordamiento horizontal del documento, `.exec-table-wrap` contenido con `overflow-x: auto/scroll`, padding vertical `>= 10px`, celdas numéricas `td.num` alineadas a la derecha con `tabular-nums` en 1 sola línea, botones de acción sin recorte ni solapamiento, y celdas de nombre/proyecto `>= 160px` en desktop. |
| **QA 13** | `tests/qa/test_qa_13_rainfall_forecast.spec.js` | `5/5 PASS` | `1440×900`, `1280×800`, `390×844` | **`QA-FCST-001`**: `GET /api/v1/olmoearth/metrics/rainfall/forecast/?level=t2-macro` responde `200 OK`, `available: true`, `observed_cutoff_date`, `issue_date` y horizontes `1..15`.<br>**`QA-FCST-002`** (`desktop-1440`, `desktop-1280`, `mobile-390`): Tarjeta `[data-exec-forecast-block]` en `3. Lluvias` con `svg.exec-forecast-svg` visible y contenido, etiqueta `Corte observado`, `3` barras observadas + `4` barras pronosticadas, chips `.exec-forecast-chip` en tabla y cero `NaN`/`undefined`.<br>**`QA-FCST-003`**: Al hacer clic en `Ver en mapa` desde `3. Lluvias`, el panel lateral renderiza `[data-forecast-strip]` con 4 celdas (`+1/+3/+7/+15d`), etiqueta `Obs ... → Pron ...` y contención dentro de `#detail-panel`. |
| **QA 14** | `tests/qa/test_qa_14_interrupciones_matriz.spec.js` | `5/5 PASS` | `1440×900`, `390×844` | **`QA-INTR-001`**: `GET /api/v1/olmoearth/metrics/interrupciones/matriz/` retorna `200 OK`, `available: true`, matriz `5×5` y `5` macrorregiones.<br>**`QA-INTR-002`** (`desktop-1440`, `mobile-390`): Render de `4. Interrupciones` con 6 tiles, 25 celdas, 6 filas de resumen (`5 + Total`), `#executive-canonical-kpis` oculto y sin filtros redundantes ni `NaN`.<br>**`QA-INTR-003`**: Clic en celda abre `#interr-detalle` y cambio a `Base Cruda` actualiza subtítulo y conteos.<br>**`QA-INTR-004`**: Ámbito departamental oculta `#interr-resumen`. |
| **QA 15** | `tests/qa/test_qa_15_lambayeque_and_future_alerts.spec.js` | `21/21 PASS` (dinámico, incl. `LAMBAYEQUE`) | `1440×900` | Descubre dinámicamente departamentos con `0` alertas observadas y `> 0` alertas de pronóstico `+1..+15d`. Verifica `#executive-canonical-kpis` oculto de forma permanente, que `1. Panorama` enriquezca `nodos_en_alerta` vía `scopedRainfallSummary`, que `Nodos en alerta` en `3. Lluvias` sea `> 0 N1`, que `Máximo acumulado 30d` y `SPI` no degraden a `Sin dato`, que el empalme de pronóstico renderice sin fallo y que la tabla liste los nodos monitoreados priorizando las alertas. |
| **QA 16** | `tests/qa/test_qa_16_interrupciones_dept_bug.spec.js` | Dinámico sobre todas las `t2-region` + `N1`/`N1.5` | `1440×900` | Descubre todas las regiones en `/api/olmoearth/layers/region/` y valida paridad entre `departamento` solo y `departamento + macro` en `/api/v1/olmoearth/metrics/interrupciones/matriz/` (`> 0` eventos). Verifica UI de `APURIMAC` (`> 0` eventos), persistencia de chips `2024`/`2025` al seleccionar `2026`, y filtrado geoespacial dinámico `N1` y `N1.5` (`N1.5 <= N1`). |
| **QA 17** | `tests/qa/test_qa_17_lluvias_and_exec_nav.spec.js` | `5/5 PASS` | `1440×900` | Valida pronóstico directo (`Cálculo directo del nivel`) en macro `NORTE` y `LIMA METROPOLITANA - CALLAO`, listado completo de nodos monitoreados con alertas primero y resaltado `.exec-rain-row-alert` (p. ej. `AREQUIPA`), y sincronización bidireccional de `#exec-nav-bar` (`N1` → `N1.5` y step-up desde Mapa). |
| **QA 18** | `tests/qa/test_qa_18_executive_ui_ux_contract.spec.js` | `CORE-01..06` + `UX-01..04` (`ALL PASSED`) | `1440×900`, `1280×800`, `390×844` | **`CORE-01..06`**: Deep-link y recarga, `#exec-nav-bar` y sync 2 vías con Mapa, Panorama (sort/search/drilldown), Inversiones (paginación/facetas/360°/CSV), Lluvias (pronóstico directo Nacional/Macro/Región, toggle N1/N1.5, pills, CSV) e Interrupciones (chips, fechas, matriz, `#interr-resumen` solo Nacional).<br>**`UX-01..04`**: Cero overflow horizontal y `.lluvias-win-chip` / `.interr-dates` sin recorte en 3 viewports; `PAGE_SIZE = 20` con CSV completo; navegación única sin duplicados (`#executive-canonical-kpis` oculto); Modern Web & A11y (`aria-pressed`, `aria-sort`, `<button class="interr-cell-btn">`, popovers `SPI`/`Alerta combinada`/`Cobertura válida`, contraste `>= 4.5:1` / `6.95:1` en `.executive-tab.is-active`). |
| **QA 19** | `tests/qa/test_qa_19_v4_responsive.spec.js` | Responsividad `v4` + `AbortController` | `390×844`, `768×1024`, `1440×900` | Valida cero desbordamiento horizontal en Mapa y las 4 pestañas ejecutivas en 3 viewports; altura mínima de `#map` (`>= 55%` viewport) y *bottom sheet* colapsado `#detail-panel` (`<= 85px`) en `<= 768px`; objetivos táctiles `>= 44px` (`#btn-open-drawer`, `.map-layer-pill`, `.mode-switch-btn`); apertura/cierre de `#filter-drawer`; `content-visibility: auto` en paneles pesados; columnas KPI adaptativas (`1` móvil, `2` tablet, `>= 3` desktop); geometría *bottom-sheet* de `#entity-360-dialog` en `<= 640px`; y resiliencia `AbortController` ante cambios rápidos de macro/departamento/pestaña con cero `console.error` o `pageerror`. |

**Comandos de ejecución de las suites Playwright:**
```bash
# Ejecutar contra el servidor Rust v4 en http://127.0.0.1:8082/ (o :8080/ para proxy legado)
BASE_URL=http://127.0.0.1:8082/ node tests/qa/test_qa_10_ficha360_panel_executive.spec.js
BASE_URL=http://127.0.0.1:8082/ node tests/qa/test_qa_11_executive_composite_kpis.spec.js
BASE_URL=http://127.0.0.1:8082/ node tests/qa/test_qa_12_executive_tables_ux.spec.js
BASE_URL=http://127.0.0.1:8082/ node tests/qa/test_qa_13_rainfall_forecast.spec.js
BASE_URL=http://127.0.0.1:8082/ node tests/qa/test_qa_14_interrupciones_matriz.spec.js
BASE_URL=http://127.0.0.1:8082/ node tests/qa/test_qa_15_lambayeque_and_future_alerts.spec.js
BASE_URL=http://127.0.0.1:8082/ node tests/qa/test_qa_16_interrupciones_dept_bug.spec.js
BASE_URL=http://127.0.0.1:8082/ node tests/qa/test_qa_17_lluvias_and_exec_nav.spec.js
BASE_URL=http://127.0.0.1:8082/ node tests/qa/test_qa_18_executive_ui_ux_contract.spec.js
BASE_URL=http://127.0.0.1:8082/ node tests/qa/test_qa_19_v4_responsive.spec.js
```
