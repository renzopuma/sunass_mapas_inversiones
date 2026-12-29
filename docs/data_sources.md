# Fuentes y contratos de datos

La plataforma se diseña para todo el Perú. Cada carga debe conservar fuente,
producto, versión, fecha, escala geográfica, denominador, CRS, checksum y
estado de validación.

## Fuentes implementadas en el MVP

| Fuente | Producto | Carga | Nivel |
|---|---|---|---|
| INEI | Directorio Nacional de Centros Poblados 2017 | `load_centros_poblados` | Centro poblado |
| INEI / GeoPerú | Centros poblados (población censada), capa nacional | `load_inei_geoperu` | Centro poblado georreferenciado |
| INEI | Censo 2017/REDATAM definitivo | `load_censo_2017` | CP rural o manzana agregada urbana |
| INEI / REDATAM | Consulta CPV2017 agregada por CCPP (`C2P6`, `C2P7`, `C2P10`, `C5P2`, `C5P12`, `C5P13NIV`) | `data/redatam_2017_ccpp_urbano.csv` + `load_censo_2017` | CCPP urbano |
| MEF | Detalle de inversiones, resource_id `f9cc4ba0-931a-4b70-86c9-eacbd8c68596` | `sync_inversiones_mef` | Proyecto |
| SUNASS / GeoSUNASS | Interrupciones del servicio (`FeatureServer/0`, solo lectura `GET .../query`) | `import_t2_interrupciones` | Evento y sector operacional |

## Revisión del IDE/INEI

La revisión del [Portal de Infraestructura de Datos Espaciales del INEI](https://ide.inei.gob.pe/#servicios) identificó estos servicios oficiales útiles para el proyecto:

- [WFS de centros poblados](https://geoespacial.inei.gob.pe/geoserver/Interoperabilidad/ows?service=WFS&version=1.0.0&request=GetFeature&typeName=Interoperabilidad%3Aig_centropoblado&outputFormat=application%2Fjson): capa `ig_centropoblado`, con 94 922 puntos y los campos `idccpp`, `codccpp`, `ubigeo`, `ambito`, nombres territoriales, geometría y fuente `INEI - CPV RESULTADOS`. Es una alternativa cartográfica institucional al servicio GeoPerú, no una tabla de indicadores sociales.
- [Casco urbano](https://geoespacial.inei.gob.pe/geoserver/Interoperabilidad/ows?service=WFS&version=1.0.0&request=GetFeature&typeName=Interoperabilidad%3Aig_casco_urbano&maxFeatures=5&outputFormat=application%2Fjson): capa poligonal `ig_casco_urbano`, con 1 884 multipolígonos urbanos. Solo expone distrito, UBIGEO y descripción del casco; no contiene `idccpp` ni `codccpp`, por lo que no es un polígono nacional de CCPP ni permite asignar inequívocamente cada manzana a un CCPP.
- [WFS de población NBI](https://geoespacial.inei.gob.pe/geoserver/Interoperabilidad/ows?service=WFS&version=1.0.0&request=GetFeature&typeName=Interoperabilidad%3Aig_pobnbi&maxFeatures=5&outputFormat=application%2Fjson): capa `ig_pobnbi`, con 485 696 polígonos de `tipo=Manzana Censal`. Expone `pobnbi`, códigos censales y CCPP asociado, pero no hogares/población denominadora; el catálogo IDE la muestra como WMS. No se debe agregar ni asignar `pobnbi` a un CCPP sin definir una agregación ponderada y validar el significado de los valores faltantes.
- La capa de CCPP del IDE no contiene agua, saneamiento, NBI ni educación. La capa NBI tampoco constituye una descarga nacional a nivel rural de CCPP: es una capa urbana de manzanas censales. El WMS de población NBI puede conservarse como capa temática de referencia, no como sustituto de la extracción REDATAM rural.
- La geometría territorial se construye con una estrategia híbrida: para CCPP con manzanas NBI asociadas se ejecuta un `dissolve` por `ubigeo + codccpp` (`geometry_method=manzana_union`); para CCPP sin manzanas se calcula un Voronoi por distrito, recortado al límite distrital (`geometry_method=voronoi_proxy`). Este segundo resultado es un área de influencia estimada y no un límite oficial.
- La suma de `pobnbi` se conserva como conteo bruto de las manzanas asociadas; no se convierte en porcentaje NBI porque la capa no publica un denominador compatible.

Las URL WFS se dejan como contratos de fuente para una futura carga reproducible;
el dashboard no debe depender de solicitudes WMS en tiempo real.

## Fuentes previstas

Landsat, Sentinel-1/2/3, IMERG, SMAP, ESA CCI Soil Moisture, GRACE-FO,
GEDI y WRI Aqueduct se incorporarán mediante tareas Celery por tesela,
cuenca y periodo. Sus archivos originales se registrarán en `SourceAsset`
y se almacenarán en MinIO/S3; no se deben descargar desde una petición HTTP
del dashboard.

## Reglas de escala

- El código censal del CP se conserva como texto.
- Los indicadores distritales no se muestran como si fueran observaciones del
  CP.
- NBI y educación son dimensiones separadas.
- La capa GeoPerú de centros poblados aporta población censada, ubicación y
  variables crudas publicadas por el servicio; no se debe interpretar como si
  incluyera las tablas completas C2/C5 de agua, saneamiento, NBI o educación.
  Los campos de servicios y educación solo se publican después de cargar una
  extracción validada del Censo 2017/REDATAM.
- La consulta actualmente validada contra REDATAM usa la base `CPV2017`, cuya
  salida geográfica es el CCPP urbano asociado a manzanas. Produjo 3 718 filas;
  3 603 códigos se vincularon al catálogo local. No se debe presentar como
  cobertura nacional completa ni rellenar con valores distritales los CCPP
  rurales faltantes.
- REDATAM no entregó una variable directa de NBI en esta consulta. Por ello los
  porcentajes NBI permanecen nulos hasta diseñar y validar una derivación
  mediante microdatos o una publicación oficial compatible; no se calcula NBI a
  partir de marginales de agua y saneamiento. Sí se carga como denominador
  `hogares_nbi_evaluables` el total de hogares particulares con ocupantes
  presentes cuando la extracción no trae un denominador explícito.
- El diccionario metodológico del INEI para una base derivada del CPV 2017
  documenta variables `CCPP_EDUYEARS` y `NBI1`–`NBI5`, pero esa base derivada no
  está expuesta como descarga pública en el REDATAM consultado. No se debe
  etiquetar un promedio de nivel educativo ordinal como años de estudio.
- La pobreza monetaria es contexto distrital/infradistrital cuando exista,
  nunca un cálculo monetario imputado al CP sin metodología documentada.
- Coordenadas y distancias se publican en EPSG:4326, pero las métricas de
  distancia/área se calculan con un CRS métrico registrado por proceso.
- GeoPerú publica el CCPP como punto. La visualización coroplética del MVP es
  una coropleta puntual: el color codifica un indicador del CCPP y no implica
  que el punto tenga un polígono o un límite administrativo propio.

## Interrupciones de servicio SUNASS (GeoSUNASS, `v3.1.0-stable`)

- **Fuente primaria**: servicio ArcGIS REST de GeoSUNASS (`https://geosunass.sunass.gob.pe/gisserver/rest/services/Hosted/service_f5fafc1370944420ba18d9e682123812_form/FeatureServer/0`). El cliente (`apps/catalog/interrupciones_client.py`) opera estrictamente en **solo lectura** (`GET .../query`) con lista explícita `OUT_FIELDS` y excluye por diseño campos PII (`encargado_del_registro`, `created_user`, `last_edited_user`).
- **Capas de referencia geográfica**: límites públicos SUNASS (`Capa_Distritos`, `Capa_provincias`, `capa_limites_departamentos`) usados por `verificar_geo_sectores_interrupciones` para auditar la consistencia espacial de cada polígono de sector (reversible mediante `SectorGeoRevision`).
- **Referencia demográfica por EPS**: viviendas INEI 2017 agregadas por EPS ([`backend/apps/catalog/data/referencia_viviendas_eps_inei2017.json`](../backend/apps/catalog/data/referencia_viviendas_eps_inei2017.json)), utilizada por `sanear_impacto_interrupciones` como cota superior de plausibilidad de conexiones afectadas.
- **Reglas de escala, calidad y aislamiento T2**:
  - La métrica de impacto es **conexiones-hora** (`conexiones_afectadas * duracion_horas`), nunca usuarios-hora.
  - Las conexiones nulas no se imputan; los eventos abiertos sin `fecha_fin_estimada` no se extrapolan hasta la fecha actual.
  - El saneamiento (`InterrupcionImpactoSaneado`, `saneamiento-v1`) es aditivo y reversible (`--limpiar`) y nunca altera los valores crudos de `InterrupcionServicio`.
  - La conciliación espacial (`conciliar_interrupciones_t2` en `ESRI:102033`) vincula sectores a `t2-n1` y `t2-n1_5` mediante `SectorConciliacion` y `SectorUnidadT2` sin modificar las geometrías T2.
