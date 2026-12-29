# Diccionario mínimo de datos

## Centro poblado

- `codigo_inei`: identificador censal, texto y único a nivel nacional.
- `ubigeo`: código distrital asociado, texto.
- `geometry`: punto de ubicación original en EPSG:4326.
- `coverage`: multipolígono de representación territorial en EPSG:4326.
- `geometry_method`: `manzana_union` (unión de manzanas INEI), `voronoi_proxy`
  (área de influencia estimada recortada al distrito) o `point_only`.
- `nbi_poblacion_manzanas`: suma bruta de `pobnbi` de las manzanas asociadas;
  no es un porcentaje y no sustituye un denominador censal.
- `departamento`, `provincia`, `distrito`: unidades administrativas
  catalogadas, no valores libres.
- `poblacion`, `viviendas`: atributos del directorio de referencia.

## Perfil Censo 2017

Los porcentajes usan los denominadores declarados en los campos
`*_respuesta`, `hogares_nbi_evaluables` o
`personas_25mas_educacion_respuesta`. Si un denominador no está disponible,
el indicador queda nulo.

- Agua: `agua_red_publica_pct`, `agua_red_publica_dentro_pct`,
  `agua_red_publica_fuera_pct`, `agua_pilon_pct`,
  `agua_fuera_red_pct`, `agua_servicio_diario_pct`. Este último usa el
  denominador `viviendas_continuidad_respuesta`, porque el cuestionario solo
  pregunta la continuidad donde corresponde.
- Saneamiento: `desague_red_publica_pct`,
  `saneamiento_alternativo_pct`,
  `sin_disposicion_sanitaria_pct`.
- NBI: proporción con al menos una/dos o más carencias y cinco componentes.
- Educación: promedio y proporción baja de la población de 25 años o más.
- `nivel_geografico`: `CENTRO_POBLADO_RURAL`,
  `MANZANA_AGREGADA_URBANA` o `DISTRITO`.

## Inversión MEF

`codigo_inversion` es el CUI normalizado. El registro conserva el payload
completo de la API en `raw_payload` y su `payload_hash`. Los campos
normalizados permiten filtros y mapas; el payload es la fuente para reprocesar
campos que todavía no tengan columna.

## Indicadores temporales

`IndicatorValue` exige centro poblado, indicador, fecha y
`aggregation_scope`. Debe registrar muestra, calidad, confianza y
`SourceAsset`.

## Jerarquía territorial e identificadores canónicos (`apps/api/olmoearth_common.py`, `v3.2`)

- `Nacional`: ámbito nacional único (`t2-nacional`, `node_id = "PERU"`, `parent_node_id = None`), disuelto geométricamente desde las macrorregiones (`macro`) para series de lluvia (`catalog.0012`).
- `Macro`: 5 macrorregiones canónicas (`VALID_MACROS`): `"NORTE"`, `"CENTRO"`, `"SUR"`, `"ORIENTE"`, `"LIMA"`.
  - `LIMA METROPOLITANA - CALLAO` pertenece a `"LIMA"`.
  - `LIMA REGION NORTE` (`LIMA_NORTE_PROVINCIAS`: `BARRANCA`, `CAJATAMBO`, `CANTA`, `HUARAL`, `HUAURA`, `OYON`) pertenece a `"NORTE"`.
  - `LIMA REGION SUR` (`LIMA_SUR_PROVINCIAS`: `CAÑETE`, `HUAROCHIRI`, `YAUYOS`) pertenece a `"SUR"`.
- `Región`: 26 ámbitos regionales en `MACRO_BY_DEPARTMENT` (ej. `"AMAZONAS"`, `"LIMA METROPOLITANA - CALLAO"`, `"LIMA REGION NORTE"`, `"LIMA REGION SUR"`).
- `Provincia`: código UBIGEO provincial de 4 dígitos o nombre normalizado (`"0101"`).
- `Distrito`: código UBIGEO distrital de 6 dígitos (`"010101"`).
- `Eje`: formato canónico `{DEPARTAMENTO}_{eje_olmo}` (ej. `"AMAZONAS_1"`, `"LIMA_METROPOLITANA_1"`, `"LIMA_REGION_NORTE_1"`).
- `Celda Voronoi`: código INEI del centro poblado semilla (`"0101090001"`).
- `Cuenca Hidrográfica`: identificador HydroSHEDS o ANA (`"HYBAS_6040801230"`).

## Interrupciones del servicio SUNASS (`v3.1.0-stable`)

- `InterrupcionSector` (`catalog_interrupcionsector`): sector operacional único por `(eps_normalizada, clave_sector)` (`COD:<cod_sector>` o `NOM:<nombre>`). Conserva el polígono vigente (`MultiPolygonField` EPSG:4326) y `geometria_estado` (`no_verificada`, `ok`, `corregida_por_evento_anterior`, `no_confiable`, `sin_geometria`).
- `InterrupcionServicio` (`catalog_interrupcionservicio`): evento individual (`objectid`, `globalid`) con `eps_normalizada`, `tipo`, `servicio`, `categoria_motivo`, `situacion`, `fecha_inicio`, `fecha_fin_estimada`, `conexiones_afectadas`, `duracion_horas`, `duracion_abierta` e `impacto_conexiones_hora` (**conexiones-hora**, nunca usuarios-hora).
- `SectorConciliacion` (`catalog_sectorconciliacion`) y `SectorUnidadT2` (`catalog_sectorunidadt2`): conciliación espacial del sector contra unidades T2 (`t2-n1`, `t2-n1_5`) en `ESRI:102033`, registrando `estado` (`asignado`, `sin_solape`, `sin_geometria`, `geometria_degenerada`, `geometria_no_confiable`), `n1_node_id`, `n1_5_node_id`, `region`, `fraccion_dominante_n1`, `fraccion_dominante_n1_5` y `es_principal`.
- `SectorGeoRevision` (`catalog_sectorgeorevision`): bitácora reversible de correcciones o descartes de polígonos por verificación geográfica.
- `InterrupcionImpactoSaneado` (`catalog_interrupcionimpactosaneado`): evaluación 1:1 aditiva y reversible (`version_reglas = "saneamiento-v1"`) con `vigencia` (`cerrado`, `activo_vigente`, `abierto_antiguo`, `programado_futuro`), `calidad_conexiones` (`ok`, `atipica_alta`, `nula`, `sin_referencia`), `conexiones_saneadas`, `conexiones_acotadas`, `duracion_saneada_h`, `impacto_saneado_conexiones_hora`, `calidad_impacto` (`completo`, `parcial_sin_conexiones`, `parcial_sin_duracion`, `excluido_atipico`, `excluido_geo_no_confiable`, `duplicado`), `apto_ranking_eps` y `apto_ranking_espacial`.

## Contratos de integración de API (OlmoEarth)

- `/api/olmoearth/<nivel>/<id>/metricas/`: entrega series temporales de precipitación/lluvias, déficit hídrico e índices ambientales (NDWI/NDVI) por nivel territorial o cuenca.
- `/api/olmoearth/<nivel>/<id>/inversiones/`: lista proyectos de inversión pública MEF (CUI) vinculados a la unidad territorial o celda Voronoi con montos actualizados y avance ejecutado.
- `/api/olmoearth/cuencas/<codigo_cuenca>/territorio/`: cruce espacial entre cuencas físicas y unidades político-administrativas / celdas Voronoi intersecadas.
- `/api/olmoearth/voronoi/<id>/captured/`: entrega centros poblados satélites capturados con paginación `?limit=&offset=` y metadatos de conteo `total`, `limit`, `offset`, `puntos_count`, `truncated`.
- `/api/olmoearth/metrics/interrupciones/matriz/` (y `/api/v1/olmoearth/metrics/interrupciones/matriz/`): matriz 5×5 de gravedad de interrupciones SUNASS filtrable por `desde`, `hasta`, `base` (`saneada`|`cruda`), `estados`, `tipos`, `macro`, `departamento`, `nivel` (`n1`|`n1_5`|`region`|`macro`|`nacional`), `node_id` y `cell`.
- `/api/olmoearth/metrics/rainfall/monitor/` y `/api/v1/olmoearth/metrics/rainfall/forecast/`: monitoreo observado (`1/7/15/30d`, `TerritorialRainfallDaily`) y pronóstico (`+1/+3/+7/+15d`, `TerritorialRainfallForecast`) sobre los 6 niveles directos (`RAIN_LEVELS`: `t2-nacional`, `t2-macro`, `t2-region`, `t2-n1`, `t2-n1_5`, `t2-n2`, migración `catalog.0012`), con normalización de variantes de `node_id` regionales (`_normalize_node_id_variants`, p. ej. `LIMA METROPOLITANA - CALLAO` → `LIMA_METROPOLITANA`) y campos `aggregation_mode: "direct_level"` y `source_method: "direct_level"`.

## Lluvias territoriales y Alerta combinada (`v3.2`)

- **Cálculo zonal directo por nivel (`direct_level`)**: `compute_direct_levels` (`apps/catalog/rainfall_zonal.py`), `monitor_hierarchy` (`rainfall_monitor.py`) y `compute_forecast_hierarchy` (`rainfall_forecast.py`) calculan intersecciones y estadísticas directamente contra la geometría de cada uno de los 6 niveles (`t2-nacional`..`t2-n2`), reemplazando el promedio ponderado por área desde `n2`.
- **`Alerta combinada` (`tab-lluvias.js`)**: se activa cuando coinciden: (1) anomalía observada activa (`obsSeveridad > 0` o estado observado distinto de `normal`, `estacion_seca`, `sin_dato`, `no_calculable`) y (2) pronóstico de lluvia alta en alguno de los horizontes `+1/+3/+7/+15d` (`lluvia_intensa`, `lluvia_extrema` o `ratio >= 1.5`).

