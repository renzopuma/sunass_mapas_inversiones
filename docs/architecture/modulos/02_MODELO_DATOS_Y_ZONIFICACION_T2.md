# Módulo 02: Modelo de Datos Territorial (PostGIS) y Zonificación Jerárquica T2 (`v3.2`)

Este documento describe de forma integral el modelo de datos espacial en PostGIS, los esquemas intermedios y la metodología matemática y algorítmica de la zonificación territorial **T2** basada en embeddings satelitales **OlmoEarth v1.3** y datos censales del INEI, así como la extensión de **interrupciones del servicio SUNASS** y su conciliación espacial sobre T2 (`v3.2`). Su objetivo es permitir la comprensión conceptual para lectores no técnicos y la reproducción exacta de la base de datos y de los algoritmos a partir de las especificaciones del código fuente.

---

## 1. Guía para lectores no técnicos

### 1.1 ¿Qué son los embeddings satelitales OlmoEarth?
Los **embeddings satelitales OlmoEarth** (versión v1.3) son representaciones numéricas compactas del territorio generadas por un modelo de inteligencia artificial entrenado sobre imágenes satelitales multiespectrales a **10 metros de resolución espacial**.

En lugar de almacenar únicamente colores visibles (rojo, verde, azul), el modelo resume cada píxel de 10 m × 10 m en un vector de **128 dimensiones (bandas)** que codifican características físicas y ambientales del paisaje: cobertura vegetal, humedad del suelo, densidad urbana, relieve, cuerpos de agua, cultivos y patrones de uso de suelo. Cada valor viene cuantizado como entero de 8 bits con signo (`int8` en `[-127, 127]`).

### 1.2 ¿Por qué no usamos solo distritos o provincias?
Los límites político-administrativos (departamentos, provincias y distritos) responden a criterios históricos y legales, pero presentan limitaciones severas para la planificación de inversiones en agua y saneamiento:
1. **Heterogeneidad interna extrema**: un solo distrito andino o amazónico puede abarcar zonas urbanas densas, valles agrícolas y punas deshabitadas, por lo que promediar indicadores a nivel distrital oculta brechas locales.
2. **Tamaños y formas desiguales**: existen distritos metropolitanos diminutos y distritos amazónicos más grandes que regiones enteras, distorsionando cualquier comparación estadística o climática.
3. **Discontinuidad biofísica**: las cuencas, pisos ecológicos y patrones de lluvia no respetan fronteras distritales.

La zonificación **T2** resuelve esto construyendo unidades territoriales **homogéneas** (tanto física como sociodemográficamente), **contiguas** y **jerárquicas**, que permiten agregar desde un centro poblado hasta el nivel nacional sin perder consistencia.

### 1.3 ¿Cómo se construyen las "hojas" y la jerarquía `Macro → Región → N1 → N1.5 → N2`?
El proceso parte de la unidad mínima territorial: la **hoja** (`T2Leaf` / tabla `t2_hoja`).
1. **De Centros Poblados a Hojas**: dentro de cada distrito, los Centros Poblados (CCPP) actúan como "semillas". El distrito se divide en polígonos exhaustivos y sin solapamientos alrededor de esas semillas (mediante diagramas de Voronoi y crecimiento de regiones). Si dos CCPP caen en el mismo punto cuantizado, comparten una misma hoja. Si un distrito no tiene CCPP registrados, el distrito completo forma una hoja especial `SINCCPP_<ubigeo>`.
2. **De Hojas a la Jerarquía de 5 Niveles**: las hojas se agrupan de forma contigua (respetando vecindades geográficas y puentes mínimos para islas) minimizando la varianza interna tanto de las 128 bandas físicas de OlmoEarth como del perfil sociodemográfico (densidad poblacional):
   - **Macro** (`macro`, profundidad 1): 5 macrorregiones canónicas (`VALID_MACROS = {"NORTE", "CENTRO", "SUR", "ORIENTE", "LIMA"}` en `apps/api/olmoearth_common.py`):
     - `NORTE`: `ANCASH`, `CAJAMARCA`, `LA LIBERTAD`, `LAMBAYEQUE`, `PIURA`, `TUMBES` y `LIMA REGION NORTE` (`LIMA_NORTE_PROVINCIAS`: `BARRANCA`, `CAJATAMBO`, `CANTA`, `HUARAL`, `HUAURA`, `OYON`).
     - `CENTRO`: `APURIMAC`, `AYACUCHO`, `HUANCAVELICA`, `HUANUCO`, `JUNIN`, `PASCO`.
     - `SUR`: `AREQUIPA`, `CUSCO`, `ICA`, `MOQUEGUA`, `PUNO`, `TACNA` y `LIMA REGION SUR` (`LIMA_SUR_PROVINCIAS`: `CAÑETE`, `HUAROCHIRI`, `YAUYOS`).
     - `ORIENTE`: `AMAZONAS`, `LORETO`, `MADRE DE DIOS`, `SAN MARTIN`, `UCAYALI`.
     - `LIMA`: `LIMA METROPOLITANA - CALLAO`.
   - **Región** (`region`, profundidad 2): 26 ámbitos regionales definidos en `decisiones_t2.csv` (`MACRO_BY_DEPARTMENT`).
   - **N1** (`n1`, profundidad 3, llamados *ejes*): partición de cada región en `K = 5` sub-regiones contiguas obtenidas agrupando distritos sobre el grafo de distritos `G_d`.
   - **N1.5** (`n1_5`, profundidad 4): nivel intermedio operativo de análisis y visualización. Existen dos variantes implementadas en el repositorio:
     - **T2 Original + D16 (Leiden + Polsby-Popper)**: agrupa los nodos terminales N2 dentro de cada N1 mediante detección de comunidades (Leiden/Louvain) con tope de tamaño (`max_n2 = 8`) y refinamiento de compacidad geométrica.
     - **T2 FORMA (`import_t2_forma`)**: usa directamente los nodos de profundidad 4 del árbol construido con `ward_forma` (`λ = 0.3`, sin refinamiento posterior) a partir de las hojas exactas.
   - **N2** (`n2`, profundidad ≥ 5 o terminales promovidos): unidades terminales del árbol de división (`K = 5` recursivo sobre el grafo de hojas `G_h`). Cuando una rama termina en profundidad ≤ 4, el nodo se promueve a N2 añadiendo sufijos `.1` (convención `<id>.1`) para mantener uniforme la profundidad de consulta.

---

## 2. Esquema Completo de Base de Datos (PostGIS)

Todos los modelos viven en PostgreSQL + PostGIS (`django.contrib.gis.db.models`) bajo SRID `4326` (WGS84), con excepción de campos `geography=True` indicados explícitamente.

### 2.1 Evolución de Migraciones (`apps/catalog/migrations/`)
1. [`0001_initial.py`](../../../backend/apps/catalog/migrations/0001_initial.py): crea `IndicatorType`, `SourceAsset` e `IndicatorValue` (con FK a `core.CentroPoblado`).
2. [`0002_t2_geometry_and_rainfall.py`](../../../backend/apps/catalog/migrations/0002_t2_geometry_and_rainfall.py): crea `T2Geometry` y `TerritorialRainfallDaily` (niveles iniciales `t2-n1`, `t2-n1_5`, `t2-n2`).
3. [`0003_t2_original_contract.py`](../../../backend/apps/catalog/migrations/0003_t2_original_contract.py): introduce el contrato estricto T2 con llaves primarias compuestas (`t2_version`, `t2_nodo`, `t2_hoja`, `t2_ccpp_asignacion`).
4. [`0004_t2_node_geom_original_nullable.py`](../../../backend/apps/catalog/migrations/0004_t2_node_geom_original_nullable.py): vuelve `geom_original` nullable en `t2_nodo` para soportar nodos N1.5 finales (D16) que no tienen geometría en el ZIP original.
5. [`0005_rainfall_forma_contract.py`](../../../backend/apps/catalog/migrations/0005_rainfall_forma_contract.py): amplía `TerritorialRainfallDaily` con niveles `t2-macro` y `t2-region`, además de `anomaly_pct`, `area_km2`, `baseline_start`, `baseline_end`, `baseline_window_days`, `baseline_statistic`, `low_baseline_threshold_mm`, `baseline_product` y `mixed_product`.
6. [`0006_alter_t2ccppassignment_pk_alter_t2leaf_pk_and_more.py`](../../../backend/apps/catalog/migrations/0006_alter_t2ccppassignment_pk_alter_t2leaf_pk_and_more.py): añade índices simples en `t2_ccpp_asignacion` (`n1_5_id`, `n1_id`, `n2_id`) y el índice compuesto `t2geo_lvl_act_parent_idx` en `T2Geometry`.
7. [`0007_territorialrainfallforecast.py`](../../../backend/apps/catalog/migrations/0007_territorialrainfallforecast.py): crea `TerritorialRainfallForecast` para pronósticos de lluvia separados de la tabla observada.
8. [`0008_interrupciones_sunass.py`](../../../backend/apps/catalog/migrations/0008_interrupciones_sunass.py): crea `InterrupcionCarga`, `InterrupcionSector` e `InterrupcionServicio` para la ingesta de eventos y sectores de GeoSUNASS.
9. [`0009_conciliacion_sector_unidad_t2.py`](../../../backend/apps/catalog/migrations/0009_conciliacion_sector_unidad_t2.py): crea `SectorConciliacion` y la tabla puente `SectorUnidadT2` para vincular sectores operacionales con unidades `t2-n1` y `t2-n1_5`.
10. [`0010_geo_verificacion_sectores.py`](../../../backend/apps/catalog/migrations/0010_geo_verificacion_sectores.py): añade campos de auditoría geográfica (`geometria_estado`, `geometria_metodo`, `geometria_referencia`, `geometria_verificada_at`, `geometria_ultimo_evento_evaluado`) a `InterrupcionSector`, amplía `SectorConciliacion.estado` con `geometria_no_confiable`, y crea `SectorGeoRevision`.
11. [`0011_impacto_saneado_interrupciones.py`](../../../backend/apps/catalog/migrations/0011_impacto_saneado_interrupciones.py): crea `InterrupcionImpactoSaneado` (1:1 con `InterrupcionServicio`) para saneamiento aditivo y reversible de conexiones × duración y variantes de sensibilidad.
12. [`0012_remove_territorialrainfalldaily_t2_rainfall_level_allowed_and_more.py`](../../../backend/apps/catalog/migrations/0012_remove_territorialrainfalldaily_t2_rainfall_level_allowed_and_more.py): amplía `LEVEL_CHOICES` y los `CheckConstraint` `t2_rainfall_level_allowed` y `t2_rain_fcst_level_allowed` en `TerritorialRainfallDaily` y `TerritorialRainfallForecast` para incluir `'t2-nacional'`.

> [!NOTE]
> Las migraciones `0001` a `0012` forman una cadena lineal única sin ramificaciones (`dependencies` apunta siempre a la migración inmediatamente anterior).

---

### 2.2 Contrato Estricto T2 (`apps/catalog/models.py`)

#### `T2Version` — tabla `t2_version`
Registro inmutable de cada versión de jerarquía T2 cargada.

| Columna | Tipo Django / SQL | Nulable | Clave / Índice / Default |
|---|---|---|---|
| `id` | `CharField(100)` / `varchar(100)` | No | `PRIMARY KEY` |
| `zip_sha256` | `CharField(64)` / `varchar(64)` | No | `db_index=True` |
| `creado_en` | `DateTimeField` / `timestamptz` | No | `auto_now_add=True` |
| `umbrales` | `JSONField` / `jsonb` | No | `default=dict` |
| `notas` | `TextField` / `text` | No | `blank=True` |

#### `T2Node` — tabla `t2_nodo`
Almacena los nodos oficiales de la jerarquía (`macro`, `region`, `n1`, `n1_5`, `n2`).
- **Llave primaria compuesta**: `CompositePrimaryKey("version_id", "nivel", "id")`.
- **Llave foránea**: `version` → `T2Version` (`db_column="version_id"`, `on_delete=CASCADE`).

| Columna | Tipo Django / SQL | Nulable | Restricciones / Notas |
|---|---|---|---|
| `version_id` | `ForeignKey(T2Version)` / `varchar(100)` | No | Parte de PK |
| `id` | `CharField(160)` / `varchar(160)` | No | Parte de PK; `CheckConstraint` no vacío |
| `nivel` | `CharField(10)` / `varchar(10)` | No | Parte de PK; `LEVELS`: `macro`, `region`, `n1`, `n1_5`, `n2` |
| `padre_id` | `CharField(160)` / `varchar(160)` | Sí | `null=True, blank=True` |
| `prof_origen` | `PositiveSmallIntegerField` / `smallint` | No | Profundidad en el árbol fuente |
| `es_terminal_promovido` | `BooleanField` / `boolean` | No | `default=False` |
| `geom_original` | `MultiPolygonField(srid=4326)` | Sí | `NULL` solo en N1.5 finales (D16); en FORMA `geom == geom_original` |
| `geom` | `MultiPolygonField(srid=4326)` | No | Geometría canónica/derivada |
| `propiedades` | `JSONField` / `jsonb` | No | `default=dict` (`pob`, `pob_ccpp`, `n_ccpp`, etc.) |

- **`CheckConstraint`**:
  - `t2_nodo_nivel_allowed`: `nivel IN ('macro', 'region', 'n1', 'n1_5', 'n2')`
  - `t2_nodo_id_nonempty`: `id <> ''`
- **Índices**:
  - `t2nodo_parent_idx`: B-tree sobre `(version_id, nivel, padre_id)`
  - `t2nodo_orig_gix`: `GistIndex` sobre `(geom_original)`
  - `t2nodo_geom_gix`: `GistIndex` sobre `(geom)`

#### `T2Leaf` — tabla `t2_hoja`
Geometrías de las hojas Voronoi originales.
- **Llave primaria compuesta**: `CompositePrimaryKey("version_id", "id_hoja")`.
- **Llave foránea**: `version` → `T2Version` (`db_column="version_id"`, `on_delete=CASCADE`).

| Columna | Tipo Django / SQL | Nulable | Notas |
|---|---|---|---|
| `version_id` | `ForeignKey(T2Version)` / `varchar(100)` | No | Parte de PK |
| `id_hoja` | `CharField(160)` / `varchar(160)` | No | Parte de PK |
| `n2_id` | `CharField(160)` / `varchar(160)` | Sí | ID del nodo N2 contenedor |
| `geom` | `MultiPolygonField(srid=4326)` | No | Polígono de la hoja |

- **Índices**:
  - `t2hoja_n2_idx`: B-tree sobre `(version_id, n2_id)`
  - `t2hoja_geom_gix`: `GistIndex` sobre `(geom)`

#### `T2CcppAssignment` — tabla `t2_ccpp_asignacion`
Asignación determinista de cada Centro Poblado a su cadena `hoja → n2 → n1_5 → n1` para una versión.
- **Llave primaria compuesta**: `CompositePrimaryKey("version_id", "ccpp_id")`.
- **Llave foránea**: `version` → `T2Version` (`db_column="version_id"`, `on_delete=CASCADE`).

| Columna | Tipo Django / SQL | Nulable | Notas |
|---|---|---|---|
| `version_id` | `ForeignKey(T2Version)` / `varchar(100)` | No | Parte de PK |
| `ccpp_id` | `CharField(160)` / `varchar(160)` | No | Parte de PK |
| `poblacion` | `BigIntegerField` / `bigint` | No | Población observada del CCPP |
| `categoria` | `CharField(32)` / `varchar(32)` | No | `urbana`, `pequeña_ciudad`, `otros` |
| `hoja_id` | `CharField(160)` / `varchar(160)` | Sí | `ccpp_id` si es semilla de hoja |
| `n2_id` | `CharField(160)` / `varchar(160)` | No | Nodo N2 asignado |
| `n1_5_id` | `CharField(160)` / `varchar(160)` | No | Ancestro N1.5 |
| `n1_id` | `CharField(160)` / `varchar(160)` | No | Ancestro N1 |
| `metodo` | `CharField(12)` / `varchar(12)` | No | `METHODS`: `contiene` o `vecindad` |
| `distancia_m` | `FloatField` / `double precision` | Sí | Distancia geodésica en metros si `vecindad`, `NULL` si `contiene` |

- **`CheckConstraint`**:
  - `t2ccpp_method_allowed`: `metodo IN ('contiene', 'vecindad')`
  - `t2ccpp_distance_nonnegative`: `distancia_m IS NULL OR distancia_m >= 0`
- **Índices**:
  - `t2ccpp_n2_idx` `(version_id, n2_id)`, `t2ccpp_n15_idx` `(version_id, n1_5_id)`, `t2ccpp_n1_idx` `(version_id, n1_id)`
  - `t2ccpp_only_n15_idx` `(n1_5_id)`, `t2ccpp_only_n1_idx` `(n1_id)`, `t2ccpp_only_n2_idx` `(n2_id)`

---

### 2.3 Geometría Publicada y Activos (`apps/catalog/models.py`)

#### `T2Geometry` — tabla `catalog_t2geometry`
Modelo de lectura autoritativo para servir geometrías versionadas/activas de `t2-n1`, `t2-n1_5` y `t2-n2`.
- **Columnas**: `id` (`BigAutoField` PK), `level` (`CharField(20)`, `db_index=True`, opciones `t2-n1`, `t2-n1_5`, `t2-n2`), `node_id` (`CharField(120)`, `db_index=True`), `parent_node_id` (`CharField(120)`, nullable, `db_index=True`), `source_node_id` (`CharField(120)`, nullable, `db_index=True`), `geometry_version` (`CharField(100)`, `db_index=True`), `geometry` (`MultiPolygonField(srid=4326)`), `properties` (`JSONField`), `metadata` (`JSONField`), `active` (`BooleanField`, `default=True`, `db_index=True`), `created_at` (`DateTimeField`), `updated_at` (`DateTimeField`).
- **`UniqueConstraint`**:
  - `unique_t2_geometry_version` sobre `(level, node_id, geometry_version)`
  - `unique_t2_active_geometry` parcial (`condition=Q(active=True)`) sobre `(level, node_id)`
- **`CheckConstraint`**:
  - `t2_geometry_level_allowed`: `level IN ('t2-n1', 't2-n1_5', 't2-n2')`
  - `t2_geometry_node_id_nonempty`: `node_id <> ''`
  - `t2_geometry_version_nonempty`: `geometry_version <> ''`
- **Índices**: `t2geo_level_active_idx` `(level, active, node_id)`, `t2geo_version_level_idx` `(geometry_version, level)`, `t2geo_lvl_act_parent_idx` `(level, active, parent_node_id)`.

#### `SourceAsset` — tabla `catalog_sourceasset`
Catálogo de insumos raster/vectoriales externos (e.g., CHIRPS, PISCO, ECMWF).
- **Columnas**: `id` (`BigAutoField` PK), `source` (`CharField(100)`, `db_index=True`), `product` (`CharField(180)`), `version` (`CharField(100)`, `blank=True`), `acquisition_date` (`DateField`, nullable), `loaded_at` (`DateTimeField`, `auto_now_add=True`), `coverage` (`MultiPolygonField(srid=4326)`, nullable), `crs` (`CharField(80)`), `resolution` (`CharField(80)`), `size_bytes` (`BigIntegerField`, nullable), `checksum` (`CharField(128)`, `db_index=True`), `license` (`CharField(300)`), `storage_uri` (`CharField(500)`), `status` (`CharField(20)`, opciones `RAW`, `PROCESSED`, `FAILED`, default `RAW`), `process_version` (`CharField(100)`), `metadata` (`JSONField`).
- **`UniqueConstraint`**: `unique_source_asset` sobre `(source, product, version, storage_uri)`.

---

### 2.4 Series Climáticas Territoriales (`apps/catalog/models.py`)

#### `TerritorialRainfallDaily` — tabla `catalog_territorialrainfalldaily`
Agregados diarios de precipitación observada por nodo T2 en los **6 niveles** (`t2-nacional`, `t2-macro`, `t2-region`, `t2-n1`, `t2-n1_5`, `t2-n2`, migración `catalog.0012`). El nivel nacional usa `node_id = "PERU"`, `parent_node_id = None` y geometría disuelta desde `macro`.
- **Llave foránea**: `source_asset` → `SourceAsset` (`null=True`, `on_delete=SET_NULL`, `related_name="t2_rainfall_daily"`).
- **Columnas**:
  - Identificación: `id` (PK), `level` (`CharField(20)`, `db_index=True`), `node_id` (`CharField(120)`, `db_index=True`), `parent_node_id` (`CharField(120)`, nullable, `db_index=True`), `observed_date` (`DateField`, `db_index=True`), `index_code` (`CharField(80)`, default `"rainfall"`, `db_index=True`), `product` (`CharField(180)`), `product_version` (`CharField(100)`), `aggregation_scope` (`CharField(80)`, default `"T2_GEOMETRY"`), `geometry_version` (`CharField(100)`, `db_index=True`), `formula_version` (`CharField(100)`).
  - Métricas: `value_mm` (`FloatField`, nullable; `0.0` es valor medido, `NULL` exige `missing_reason`), `baseline` (`FloatField`, nullable), `anomaly` (`FloatField`, nullable), `anomaly_pct` (`FloatField`, nullable), `ratio` (`FloatField`, nullable), `percentile` (`FloatField`, nullable), `zscore` (`FloatField`, nullable), `classification` (`CharField(80)`).
  - Cobertura y calidad: `valid_area_pct` (`FloatField`, nullable), `n_cells` (`PositiveIntegerField`, nullable), `area_km2` (`FloatField`, nullable, superficie del nodo en cada nivel), `quality` (`CharField(80)`), `missing_reason` (`CharField(160)`), `data_as_of` (`DateTimeField`, nullable).
  - Metadatos de línea base: `baseline_start` (`DateField`, nullable), `baseline_end` (`DateField`, nullable), `baseline_window_days` (`PositiveSmallIntegerField`, nullable), `baseline_statistic` (`CharField(30)`), `low_baseline_threshold_mm` (`FloatField`, nullable), `baseline_product` (`CharField(180)`), `mixed_product` (`BooleanField`, default `False`).
  - Auditoría: `created_at`, `updated_at`.
- **`UniqueConstraint`**: `unique_t2_rainfall_daily` sobre `(level, node_id, observed_date, index_code, product, product_version, aggregation_scope, geometry_version)`.
- **`CheckConstraint`**:
  - `t2_rainfall_level_allowed`: `level IN ('t2-nacional', 't2-macro', 't2-region', 't2-n1', 't2-n1_5', 't2-n2')`
  - `t2_rainfall_node_id_nonempty`: `node_id <> ''`
  - `t2_rainfall_missing_reason_required`: `value_mm IS NOT NULL OR missing_reason <> ''`
  - `t2_rainfall_valid_area_pct_range`: `valid_area_pct IS NULL OR (valid_area_pct >= 0 AND valid_area_pct <= 100)`
  - `t2_rainfall_n_cells_nonnegative`: `n_cells IS NULL OR n_cells >= 0`
- **Índices**: `t2rain_level_date_idx` `(level, observed_date, index_code)`, `t2rain_node_date_idx` `(node_id, observed_date)`, `t2rain_product_date_idx` `(product, product_version, observed_date)`.

#### `TerritorialRainfallForecast` — tabla `catalog_territorialrainfallforecast`
Pronósticos de lluvia por horizonte (`HORIZONS = (1, 3, 7, 15)` días; `INDEX_BY_HORIZON`: `rainfall_fcst01d`, `rainfall_fcst03d`, `rainfall_fcst07d`, `rainfall_fcst15d`) en los **6 niveles** (`t2-nacional`..`t2-n2`, migración `catalog.0012`), estrictamente separados de los datos observados.
- **Llave foránea**: `source_asset` → `SourceAsset` (`null=True`, `on_delete=SET_NULL`, `related_name="t2_rainfall_forecasts"`).
- **Columnas**: `id` (PK), `level` (`CharField(20)`), `node_id` (`CharField(120)`), `parent_node_id` (`CharField(120)`, nullable), `issue_date` (`DateField`), `issue_cycle` (`CharField(10)`, default `"00Z"`), `target_date` (`DateField`), `horizon_days` (`PositiveSmallIntegerField`), `index_code` (`CharField(80)`), `model_name` (`CharField(120)`), `model_version` (`CharField(100)`, default `"open-data-v1"`), `geometry_version` (`CharField(100)`), `value_mm`, `baseline`, `anomaly`, `anomaly_pct`, `ratio` (`FloatField`, nullable), `classification` (`CharField(80)`), `baseline_product` (`CharField(180)`), `mixed_product` (`BooleanField`, default `True`), `valid_area_pct` (`FloatField`, nullable), `n_cells` (`PositiveIntegerField`, nullable), `area_km2` (`FloatField`, nullable), `data_as_of` (`DateTimeField`, nullable), `created_at`, `updated_at`.
- **`UniqueConstraint`**: `unique_t2_rainfall_forecast` sobre `(level, node_id, issue_date, issue_cycle, horizon_days, model_name, geometry_version)`.
- **`CheckConstraint`**:
  - `t2_rain_fcst_level_allowed`: `level IN ('t2-nacional', 't2-macro', 't2-region', 't2-n1', 't2-n1_5', 't2-n2')`
  - `t2_rain_fcst_node_id_nonempty`: `node_id <> ''`
  - `t2_rain_fcst_horizon_allowed`: `horizon_days IN (1, 3, 7, 15)`
  - `t2_rain_fcst_valid_area_pct_range`: `valid_area_pct IS NULL OR (valid_area_pct >= 0 AND valid_area_pct <= 100)`
  - `t2_rain_fcst_n_cells_nonnegative`: `n_cells IS NULL OR n_cells >= 0`
- **Índices**: `t2fcst_level_issue_h_idx` `(level, issue_date, horizon_days)`, `t2fcst_node_issue_idx` `(node_id, issue_date)`, `t2fcst_ver_issue_model_idx` `(geometry_version, issue_date, model_name)`.

---

### 2.5 Modelos Core de Censo e Inversiones (`apps/core/models.py`)

#### `CentroPobladoCenso2017` — tabla `core_centropobladocenso2017`
Perfil sociodemográfico y de brechas de agua/saneamiento del Censo 2017 vinculado uno-a-uno a `CentroPoblado`.
- **Llave foránea**: `centro_poblado` → `OneToOneField(CentroPoblado, on_delete=CASCADE, related_name="censo_2017")`.
- **Columnas**:
  - Metadatos y denominadores: `id` (PK), `anio_censo` (`PositiveSmallIntegerField`, default `2017`), `nivel_geografico` (`CharField(40)`), `viviendas_ocupantes_presentes`, `hogares_particulares_ocupantes_presentes`, `poblacion_censada`, `viviendas_agua_respuesta`, `viviendas_continuidad_respuesta`, `viviendas_saneamiento_respuesta`, `hogares_nbi_evaluables`, `personas_25mas_educacion_respuesta` (`PositiveIntegerField`, nullable).
  - Indicadores de agua y saneamiento (`FloatField`, nullable): `agua_red_publica_pct`, `agua_red_publica_dentro_pct`, `agua_red_publica_fuera_pct`, `agua_pilon_pct`, `agua_fuera_red_pct`, `agua_servicio_diario_pct`, `desague_red_publica_pct`, `saneamiento_alternativo_pct`, `sin_disposicion_sanitaria_pct`.
  - Indicadores NBI y educación: `nbi_poblacion_al_menos_una_pct` (`FloatField`), `nbi_poblacion_manzanas` (`PositiveBigIntegerField`, conteo bruto), `nbi_manzanas_count` (`PositiveIntegerField`), `nbi_poblacion_dos_o_mas_pct`, `nbi_hogares_vivienda_inadecuada_pct`, `nbi_hogares_hacinamiento_pct`, `nbi_hogares_saneamiento_pct`, `nbi_hogares_inasistencia_escolar_pct`, `nbi_hogares_dependencia_economica_pct`, `educacion_promedio_anios_25mas`, `educacion_baja_25mas_pct` (`FloatField`, nullable).
  - Auditoría y payload: `distribucion_agua` (`JSONField`), `distribucion_servicio_higienico` (`JSONField`), `raw_variables` (`JSONField`), `fuente` (`URLField(500)`), `fecha_carga` (`DateTimeField`, `auto_now=True`).
- **`CheckConstraint`**: `censo_profile_year_2017` (`anio_censo = 2017`).

#### `InvestmentProject` — tabla `core_investmentproject`
Proyectos de inversión pública sincronizados desde el MEF/Invierte.pe.
- **Llave foránea / M2M**: `last_run` → `ForeignKey(InvestmentSyncRun, null=True, on_delete=SET_NULL, related_name="projects")`; `centros_poblados` → `ManyToManyField(CentroPoblado, through="ProjectCentroPoblado", related_name="proyectos")`.
- **Columnas**: `id` (PK), `scope_key` (`CharField(64)`, `db_index=True`), `codigo_inversion` (`CharField(100)`, `db_index=True`), `codigo_snip` (`CharField(100)`), `nombre` (`CharField(500)`), `descripcion` (`TextField`), `nivel` (`CharField(20)`, `db_index=True`), `entidad` (`CharField(300)`), `funcion` (`CharField(180)`, `db_index=True`), `sector` (`CharField(100)`), `subsector` (`CharField(100)`), `tipo_intervencion` (`CharField(150)`), `estado` (`CharField(150)`, `db_index=True`), `departamento` (`CharField(120)`, `db_index=True`), `provincia` (`CharField(120)`, `db_index=True`), `distrito` (`CharField(120)`, `db_index=True`), `ubigeo` (`CharField(10)`, `db_index=True`), `latitud` (`FloatField`, nullable), `longitud` (`FloatField`, nullable), `geometry` (`GeometryField(srid=4326)`, nullable), `presupuesto_planificado` (`DecimalField(18, 2)`, nullable), `presupuesto_ejecutado` (`DecimalField(18, 2)`, nullable), `costo_actualizado` (`DecimalField(18, 2)`, nullable), `avance_ejecucion` (`FloatField`, nullable), `fecha_inicio` (`DateField`, nullable), `fecha_fin` (`DateField`, nullable), `active` (`BooleanField`, default `True`, `db_index=True`), `payload_hash` (`CharField(64)`), `raw_payload` (`JSONField`), `first_seen_at`, `last_seen_at`, `updated_at`.
- **`UniqueConstraint`**: `unique_investment_scope_cui` sobre `(scope_key, codigo_inversion)`.
- **Índices**: `(scope_key, active)`, `(departamento, provincia, distrito)`, `(active, departamento)`, `(active, latitud, longitud)`.

#### `ProjectLinkV3` — tabla `core_projectlink_v3`
Vínculos CUI–CCPP producidos por la cascada de Oleada 3 (reglas + LLM + verificador JEV).
- **Columnas**: `id` (PK), `cui` (`CharField(20)`, `db_index=True`), `ccpp_codigo` (`CharField(20)`, `db_index=True`), `nivel` (`CharField(5)`, `db_index=True`, opciones `A`, `B`, `C`, `D`), `metodo` (`CharField(50)`), `modelo` (`CharField(100)`), `prompt_version` (`CharField(50)`), `evidencia` (`TextField`), `jev_prob` (`FloatField`, nullable), `revisar` (`BooleanField`, default `False`, `db_index=True`), `creado` (`DateTimeField`, `auto_now_add=True`).
- **`UniqueConstraint`**: `unique_projectlink_v3_cui_ccpp` sobre `(cui, ccpp_codigo)`.
- **Índices**: `(cui, ccpp_codigo)`, `(nivel)`, `(revisar)`.

---

### 2.6 Modelos de Interrupciones SUNASS y Conciliación T2 (`apps/catalog/models.py`, `v3.1.0-stable`)

El subsistema de interrupciones del servicio SUNASS añade 7 tablas aditivas en PostGIS que **no modifican** las tablas ni geometrías T2 (`t2_nodo`, `catalog_t2geometry`):

1. **`InterrupcionCarga`** — tabla `catalog_interrupcioncarga`: bitácora de auditoría por ejecución de `import_t2_interrupciones` (`started_at`, `finished_at`, `status`, `source_url`, `import_version`, `params`, `summary`).
2. **`InterrupcionSector`** — tabla `catalog_interrupcionsector`: sector operacional único por `(eps_normalizada, clave_sector)` (`unique_interrupcion_sector`), donde `clave_sector` es `COD:<cod_sector>` o `NOM:<nombre normalizado>`. Almacena una sola geometría vigente `MultiPolygonField(srid=4326)` (`geometry_objectid`, `geometry_event_start`, `geometry_simplify_deg`, `geometry_fetched_at`) y el estado de verificación geográfica (`geometria_estado`: `no_verificada`, `ok`, `corregida_por_evento_anterior`, `no_confiable`, `sin_geometria`).
3. **`InterrupcionServicio`** — tabla `catalog_interrupcionservicio`: eventos de interrupción identificados por `objectid` (único) y `globalid` (único), con FK a `InterrupcionSector` (`sector`) y `InterrupcionCarga` (`carga`). Registra atributos normalizados (`eps_normalizada`, `departamento`, `provincia`, `distrito`, `tipo`, `servicio`, `categoria_motivo`, `situacion`), tiempos (`fecha_inicio`, `fecha_fin_estimada`, `duracion_horas`, `duracion_abierta`), `conexiones_afectadas`, `impacto_conexiones_hora` y `calidad_flags`.
   - `CheckConstraint`: `interrupcion_conexiones_nonneg` (`conexiones_afectadas IS NULL OR conexiones_afectadas >= 0`), `interrupcion_duracion_nonneg` (`duracion_horas IS NULL OR duracion_horas >= 0`).
   - Índices: `interr_eps_inicio_idx` `(eps_normalizada, fecha_inicio)`, `interr_sector_inicio_idx` `(sector, fecha_inicio)`.
4. **`SectorGeoRevision`** — tabla `catalog_sectorgeorevision`: auditoría reversible de `verificar_geo_sectores_interrupciones` (`--aplicar` / `--revertir`). Conserva `geometria_original`, `objectid_original`, `estado_original`, `objectid_nuevo`, `umbral` (defecto `0.5`) y `revertida_at`.
5. **`SectorConciliacion`** — tabla `catalog_sectorconciliacion`: relación `OneToOneField` con `InterrupcionSector` resultado de `conciliar_interrupciones_t2` en proyección métrica de área igual `ESRI:102033` (South America Albers Equal Area Conic). Registra `estado` (`asignado`, `sin_solape`, `sin_geometria`, `geometria_degenerada`, `geometria_no_confiable`), unidades dominantes `n1_node_id`, `n1_5_node_id`, `region`, fracciones (`fraccion_dominante_n1`, `fraccion_dominante_n1_5`, `fraccion_cubierta`), coherencia (`n1_coherente`, `departamento_discrepa`) y `flags`.
6. **`SectorUnidadT2`** — tabla `catalog_sectorunidadt2`: tabla puente sector → unidad T2 (`nivel` en `('t2-n1', 't2-n1_5')`) con `area_solape_m2 > 0`, `fraccion_del_sector`, `fraccion_de_la_unidad`, `rango` y `es_principal`.
   - `UniqueConstraint`: `unique_sector_unidad_t2` `(sector, nivel, node_id)` y `unique_sector_unidad_t2_principal` parcial (`es_principal=True`) sobre `(sector, nivel)`.
   - `CheckConstraint`: `sector_unidad_t2_nivel_allowed`, `sector_unidad_t2_area_positiva`.
   - Índice: `sut2_nivel_nodo_princ_idx` `(nivel, node_id, es_principal)`.
7. **`InterrupcionImpactoSaneado`** — tabla `catalog_interrupcionimpactosaneado`: relación `OneToOneField` con `InterrupcionServicio` generada por `sanear_impacto_interrupciones` (`version_reglas = "saneamiento-v1"`). Almacena `vigencia` (`cerrado`, `activo_vigente`, `abierto_antiguo`, `programado_futuro`), `calidad_conexiones` (`ok`, `atipica_alta`, `nula`, `sin_referencia`), `conexiones_saneadas`, `conexiones_acotadas`, `duracion_saneada_h`, `impacto_saneado_conexiones_hora`, `calidad_impacto` (`completo`, `parcial_sin_conexiones`, `parcial_sin_duracion`, `excluido_atipico`, `excluido_geo_no_confiable`, `duplicado`), `apto_ranking_eps`, `apto_ranking_espacial`, detección de duplicados (`es_duplicado`, `duplicado_de`, `evento_clave`) y columnas de sensibilidad (`*_sens`).
   - `CheckConstraint`: `impacto_saneado_nonneg`, `impacto_saneado_vigencia_allowed`.

---

## 3. Metodología Matemática y Algorítmica Paso a Paso

### 3.1 Embeddings OlmoEarth v1.3, Zarr v3 y Acumulación Exacta `int64`
Implementado en `modulos/territorio_olmoearth/t2/lectura.py` y `modulos/territorio_olmoearth/t2/enteros.py`.

1. **Validación del Store (`meta_store.json`)**:
   - Esquema `VERSION_ESQUEMA = "t2.0-r6"`, `dtype = "int8"`, `fill_value = -128`, `NODATA = -128`, `valid_range = [-127, 127]`.
   - Dimensión `D ∈ {64, 128}` (en producción `D_ESPERADO = 128` según `region_forma.py`), resolución `10 m` (`pixel_m`), zonas UTM (`utm1`..`utm60`), teselas de `TAM = 256 × 256` píxeles en lotes de `LOTE_TESELAS = 500`.
   - Cuantización declarada: `potencia = 2.0`, `escala = 127.5` (es decir, el valor continuo original $x$ se relaciona con el entero cuantizado $q \in [-127, 127]$ mediante $s = q \cdot |q| = \text{sign}(q)\,q^2$, representando $x \approx s / 127.5^2$).
   - Integridad verificada mediante `hash_store_esperado` (SHA-256 canónico sobre `nodata.hash_zarr_json`, `zonas[].hash_zarr_json` y `shards`).

2. **Clasificación y Máscara de Teselas UTM (`delta_tesela`, `clasificar_tesela`)**:
   - Cada zona UTM $z$ cubre el intervalo semiabierto de longitud $[\text{lo}, \text{hi}) = [-180 + 6(z-1), -180 + 6z)$.
   - Se evalúan las longitudes del borde de la tesela (`puntos_borde`, cada 16 px más fila/col 255):
     - `exterior`: si $\text{lon}_{\max} < \text{lo}$ o $\text{lon}_{\min} \ge \text{hi}$ (no se lee la tesela).
     - `interior`: si $\text{lo} \le \text{lon}_{\min}$ y $\text{lon}_{\max} < \text{hi}$ (se procesa completa sin máscara).
     - `fronteriza`: cruza el límite UTM; se aplica `mascara_zona` booleana píxel a píxel (`lo <= lon < hi`) para evitar doble conteo en zonas UTM solapadas.

3. **Acumulación Exacta en `int64` (`procesar_tesela` + `segment_sum_int64`)**:
   - Un píxel es `nodata` (`nod = cnt > 0`) si al menos una de sus $D$ bandas vale `NODATA = -128`; es parcial (`par`) si $0 < \text{cnt} < D$.
   - Para cada píxel válido ($\neg \text{nod}$) y banda $b \in \{0, \dots, D-1\}$:
     $$s_{b,i} = q_{b,i} \cdot |q_{b,i}| \in \mathbb{Z}, \qquad q4_{b,i} = s_{b,i}^2 \in \mathbb{Z}$$
   - Por cada etiqueta de hoja $l$:
     $$Sq[l, b] = \sum_{\text{lab}[i]=l, \neg \text{nod}[i]} s_{b,i}, \qquad Q4[l, b] = \sum_{\text{lab}[i]=l, \neg \text{nod}[i]} q4_{b,i}$$
   - `segment_sum_int64` acumula con `np.bincount(..., weights=...)` verificando exactitud entera en `float64` (`|r| < 2^{53}` y `r == rint(r)`).
   - Para sumar múltiples hojas sin desbordamiento silencioso, `sumar_filas_int64` descompone cada `int64` en parte baja (`m & 0xFFFFFFFF`) y alta (`m >> 32`), suma en `int64` y recombina en enteros de Python verificando el rango $[-2^{63}, 2^{63}-1]$.

4. **Traza, Medias y SSE Exactos (`enteros.py`, `arbol.py`)**:
   - **Traza del ámbito** (en enteros de Python):
     $$T = \sum_{b=0}^{D-1} \left( N \cdot Q4[b] - Sq[b]^2 \right), \qquad \text{valor} = \frac{16 \cdot T}{N^2 \cdot 255^4} = \frac{T}{N^2 \cdot 127.5^4}$$
     calculado con redondeo exacto vía `Fraction(16 * T, N**2 * 255**4)`.
   - **Media física por banda**:
     $$\mu_b = \frac{4 \cdot Sq[b]}{65025 \cdot n}$$
     (ya que $127.5^2 = 16256.25 = 65025 / 4$).
   - **SSE físico bruto y normalizado**:
     $$\text{SSE}_{\text{bruta}}(n) = \frac{16 \cdot T(n)}{n \cdot 255^4}, \qquad \text{sse\_fisico} = \frac{\text{SSE}_{\text{bruta}}(n)}{\text{valor}}$$
   - **Bloque social** (`poblacion.py`):
     - `imputar_poblacion`: imputa deterministamente los CCPP con población observada `0` usando la distribución empírica en la ventana $[c, 2c-2]$ (donde $c = \min\{p > 0\}$) y ordenamiento por `SHA-256(id_ccpp)`.
     - `percentil_social`: calcula la densidad $d_i = \text{pob}_i / \text{area\_m2}_i$ y el percentil ponderado por área entera $a_i = \max(1, \lfloor \text{area\_m2}_i + 0.5 \rfloor)$:
       $$p_i = \frac{2 B_i + A_i}{2 W}$$
       donde $B_i$ es el peso acumulado de densidades estrictamente menores, $A_i$ el peso en empate y $W = \sum A$.
     - Se transforma a variable centrada de varianza unitaria bajo distribución uniforme:
       $$\text{soc}_i = n_{\text{px}, i} \cdot \sqrt{12}\,(p_i - 0.5), \qquad \text{soc2}_i = n_{\text{px}, i} \cdot 12\,(p_i - 0.5)^2$$
       $$\text{sse\_social} = \max\left(0,\; \sum \text{soc2}_i - \frac{(\sum \text{soc}_i)^2}{\sum n_{\text{px}, i}}\right)$$

---

### 3.2 Generación de Hojas (`t2/hojas.py`)
1. **Cuantización y Proyección**: las geometrías de distritos (`EPSG:4326`) y puntos de CCPP se cuantizan a la cuadrícula de `CUADRICULA = 1e-7` grados (`cuantizar_geom`). Todo cálculo métrico (áreas, Voronoi, distancias, fronteras) se proyecta a `CRS_METRICO = "EPSG:6933"` (World Cylindrical Equal Area).
2. **Asignación y Semillas**:
   - `asignar_ccpp` usa `STRtree` + `shapely.covers` (en caso de frontera compartida, gana el `ubigeo` lexicográficamente menor).
   - `agrupar_semillas` agrupa los CCPP que comparten la misma coordenada cuantizada (`clave_punto`); el `id_semilla` es `min(ids)`.
   - Los distritos sin CCPP generan una hoja `SINCCPP_<ubigeo>` con la geometría completa del distrito.
   - Se verifica la ecuación de conteo (CO-14):
     $$n_{\text{hojas}} = N_{\text{CCPP}} - N_{\text{fuera}} - N_{\text{coincidentes}} + N_{\text{sin\_ccpp}}$$
3. **Partición de Distrito (`particionar_distrito`)**:
   - Si hay 1 semilla, la hoja es el distrito completo.
   - Si hay $\ge 2$ semillas:
     1. **Voronoi**: `shapely.voronoi_polygons` extendido a la envolvente del distrito + 1 m, intersectado con el polígono del distrito. Cada parte `Polygon` de área $> 0$ se nombra `<id_semilla>#<k:06d>` (ordenado por WKB).
     2. **SRG multisemilla (Seeded Region Growing)**: los fragmentos que cubren su propia semilla entran a un min-heap con distancia `0.0`. Se expande por adyacencia (`intersects`) priorizando `(d(semilla, fragmento), id_semilla, id_fragmento)`.
     3. **MST disperso**: cualquier fragmento no alcanzable por adyacencia (islas o polígonos desconectados dentro del distrito) se asigna iterativamente al fragmento etiquetado más cercano minimizando `(distancia, id_semilla, id_fragmento)`.
4. **CCPP Fuera de Límites**: se asignan al distrito con semillas más cercano en métrico (`distrito_mas_cercano`) y dentro de él a la hoja que cubre el punto más cercano del borde o a la de menor distancia (`hoja_mas_cercana`).
5. **Grafos de Adyacencia `G_h` y `G_d`**:
   - `aristas_reales`: pares de hojas $(a < b)$ con longitud de frontera compartida $L_m > 0$.
   - `aristas_virtuales`: MST de Kruskal en 2 etapas (`_mst_etapa`): Etapa 1 conecta componentes dentro de cada distrito; Etapa 2 conecta componentes remanentes dentro de cada región. Estas aristas tienen `L_m = 0.0`, `virtual = True`, `etapa_mst ∈ {1, 2}`.
   - `aristas_distritos_contraidas`: contrae `G_h` al grafo de distritos `G_d` sumando `L_m`, `n_aristas_reales` y `n_aristas_virtuales`.

---

### 3.3 Árbol Jerárquico y Agrupación N1.5

#### A. División Jerárquica Ward + Forma + Refinar (`arbol.py`, `dividir.py`, `ward.py`, `refina.py`, `ward_forma.py`)
En `construir_arbol`, cada unidad $u$ se representa con su número de píxeles $n_u$ y un vector combinado de características de dimensión $D + 1$:
$$\text{suma}_u = \left[\; \frac{Sq_u}{127.5^2 \cdot \sqrt{\text{valor}}},\;\; w \cdot \text{soc}_u \;\right]$$
El criterio de fusión de Ward entre dos clústeres contiguos $a, b$ es:
$$\Delta\text{SSE}(a, b) = \frac{n_a n_b}{n_a + n_b} \left\| \frac{S_a}{n_a} - \frac{S_b}{n_b} \right\|_2^2$$
- **E4 (`ejes_de_region`)**: divide cada región en `K = 5` ejes (`N1`, `{id_region}_{1..5}`) sobre el grafo de distritos `G_d`.
- **E5 (`construir_arbol`)**: recorre el árbol con pila explícita (`pais` → `macro` → `region` → `eje` → `N2`, `N3`, ...). Todo nodo con más de `K = 5` hojas se divide en `K = 5` hijos sobre el subgrafo local de `G_h`.
- **Variante `ward_forma_dividir` (`ward_forma.py`)**: añade una penalización por déficit de convexidad:
  $$\text{costo}(a, b) = \Delta\text{SSE}(a, b) + \lambda \cdot \text{SST} \cdot \frac{D(a \cup b) - D(a) - D(b)}{A_{\text{total}}}$$
  donde $D(c) = A_{\text{ref}}(c) - A(c)$ es el déficit respecto a la envolvente convexa (modo `"envolvente"`) o respecto a la envolvente intersectada con el territorio (modo `"dentro"`). En el flujo **T2 FORMA** (`region_forma.py`), se ejecuta con `λ = 0.3` y `refinar = False`.
- **Refinamiento (`refina.py`)**: cuando está activo (`forma is None` o `refinar=True`), realiza intercambios locales de unidades fronterizas que reduzcan el SSE manteniendo la conexidad del clúster origen (`conexo_sin`), con guarda de terminación `max_movimientos = U * len(tam)`.
- **Numeración (`numerar_hijos`)**: los `K` clústeres se numeran `1..K` en orden descendente de población total (desempate: menor `id_hoja`).

#### B. Agrupación N1.5 D16: Leiden + Polsby-Popper (`agrupacion_n15.py`, `agrupacion_n15_final.py`)
En la variante T2 Original + D16, los nodos `N2` dentro de cada `N1` se agrupan en `N1.5` (`<ID_N1>.G<k>`) mediante el siguiente pipeline:
1. **Espacio de Features (`construir_espacio`, `construir_ctx`)**:
   - Estandarización global (ponderada por `n_px`) de las medias físicas de los N2 y reducción **PCA** reteniendo al menos `var_pca = 0.90` de la varianza explicada.
   - Vector estandarizado `f_std` combinando el bloque PCA y la media social con peso `w_fisico = 0.5`.
2. **Matriz de Afinidad (`afinidad`)**:
   - Sobre el grafo de contigüidad de los N2 en proyección Albers (`_AREA_CRS`), para cada arista $(i, j)$ con distancia euclídea $d_{ij}$ en `f_std` y frontera compartida $L_{ij}$:
     $$w_{ij} = \exp\left(-\frac{d_{ij}^2}{2\sigma^2}\right) \cdot \frac{L_{ij}}{\bar{L}}$$
     donde $\sigma$ es la mediana de $d_{ij}$ sobre las aristas, $\bar{L}$ la media de $L_{ij} > 0$, y las aristas artificiales de islas reciben $L_{ij} = 0.05\,\bar{L}$.
3. **Detección de Comunidades (`particionar_k`)**:
   - Usa `leidenalg.RBConfigurationVertexPartition` con semilla `semilla = 0` (o `_louvain_propio` determinista si `igraph`/`leidenalg` no están disponibles).
   - Búsqueda binaria sobre $\log_{10}(\text{resolución}) \in [-4, 4]$ durante 30 pasos para alcanzar el $K$ objetivo de la línea base (`calcular_k_base`, con `Params(max_n2=8, pp_min=0.10, lam=4.0)`).
4. **Tope de Tamaño (`aplicar_tope`)**:
   - Garantiza que ningún grupo supere `max_n2 = 8` N2, moviendo primero N2 fronterizos a vecinos con cupo minimizando $\Delta J$ (conservando conexidad) o dividiendo en 2 con Leiden/bisección si no hay movimiento válido.
5. **Refinamiento por Intercambio (`refinar`) y Polsby-Popper**:
   - En hasta `max_pasadas = 50` pasadas, mueve N2 fronterizos que reduzcan la función objetivo:
     $$J = \frac{\sum_g \text{SS}_g}{\text{SS}_{\text{tot}}} + \mu \cdot \frac{1}{|G|} \sum_g (1 - \text{PP}_g)$$
     con `mu = 8.0` (y términos opcionales `nu = 0.0` de solidez y `xi = 0.0` de entrelazamiento de envolventes), donde el índice de compacidad de **Polsby-Popper** es:
     $$\text{PP}(g) = \frac{4\pi A_g}{P_g^2}$$
     calculado incrementalmente en Albers sin reconstruir geometrías ($P_{\text{unión}} = P_a + P_b - 2L_{ab}$).

---

### 3.4 Contrato de Importación `import_t2_forma` a PostGIS
Implementado en [`apps/catalog/management/commands/import_t2_forma.py`](../../../backend/apps/catalog/management/commands/import_t2_forma.py) y [`modulos/territorio_olmoearth/t2/lector_forma.py`](../../../backend/apps/catalog/t2_forma/lector_forma.py):

1. **Lectura Segura de Insumos (`read_forma_dir`)**:
   - Lee archivos `forma_<REGION>.zip` sin extraer a disco, exigiendo los 5 miembros Parquet/JSON: `arbol.parquet`, `hojas.parquet`, `nodos_geom.parquet`, `hoja_nodo.parquet`, `informe_tests.json`.
   - Mapeo de niveles: `macro` (unión de regiones según `decisiones_t2.csv`), `region` (prof. 2), `n1` (prof. 3), `n1_5` (prof. 4), `n2` (terminales; si tienen prof. ≤ 4 se promueven con sufijo `.1`).
   - Geometría exacta sin derivación posterior: `geom == geom_original` en `MultiPolygon` SRID `4326`.
   - Valida invariantes jerárquicos con `validar_jerarquia_final(art)` y lee los CCPP desde `--ccpp-zip` (`read_ccpp_zip`).
2. **Versionado Atómico (`T2Version`)**:
   - Genera `vid = --version` o `t2-forma-<zip_sha256[:16]>`. Si la versión ya existe, exige que `zip_sha256` coincida exactamente.
   - Dentro de `transaction.atomic()`, elimina registros previos de esa versión en `t2_ccpp_asignacion`, `t2_hoja` y `t2_nodo`, e inserta en lote (`bulk_create`) los nuevos `T2Node` y `T2Leaf`.
3. **Asignación Espacial en PostGIS (`assignments_from_postgis`)**:
   - Carga los CCPP en una tabla temporal `t2_ccpp_input` (`ON COMMIT DROP`).
   - Asigna por contención exacta `ST_Covers(n.geom, c.geom)` sobre `nivel = 'n2'` (`metodo = 'contiene'`, `distancia_m = NULL`), fallando si algún CCPP queda ambiguo.
   - Para CCPP fuera de límites, aplica fallback al N2 más cercano por distancia geodésica `ST_Distance(c.geom::geography, n.geom::geography)` (`metodo = 'vecindad'`).
   - Clasifica cada CCPP por población: `urbana` (`>= 15000`), `pequeña_ciudad` (`>= 2000 y < 15000`), `otros` (`< 2000`).
4. **Agregación y Persistencia Final**:
   - `aggregate_properties` propaga conteos (`n_ccpp`, `n_ccpp_urbana`, `n_ccpp_pequena_ciudad`, `n_ccpp_otros`) y población de CCPP hacia arriba hasta `macro`.
   - `import_t2_forma` preserva la población censal oficial en `propiedades["pob"] = pob_obs` (incluyendo distritos `SINCCPP_`) y guarda la suma de CCPP asignados aparte en `propiedades["pob_ccpp"]`.
   - Inserta `T2CcppAssignment` en lotes y actualiza `t2_nodo.propiedades` mediante `UPDATE t2_nodo t SET propiedades = v.p::jsonb FROM (VALUES ...)`.
