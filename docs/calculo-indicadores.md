# Cálculo de indicadores por CCPP y por inversión

Referencia detallada, trazada sobre el código en `459f51b`. Complementa los diagramas `docs/diagramas/indicadores-ccpp.html` e `indicadores-inversion.html`.

---

## A. Nivel centro poblado (CCPP)

### A1. Identificador y universo
- Código CCPP = `ccdd`(2) + `ccpp`(2) + `ccdi`(2) + `codccpp`(4), rellenado con ceros (`load_cpv2017_vivienda.py:26`). Los códigos no numéricos se descartan y se cuentan como inválidos.
- Viviendas: solo las ocupadas con personas presentes (`c2_p2 == 1`). `CentroPoblado.viviendas` (total censado) **no** se usa como denominador.

### A2. Censo 2017: agua, desagüe, continuidad (`load_cpv2017_vivienda.py`)
Se leen los microdatos `.dta` en bloques de 100 000 filas y se cuentan viviendas por CCPP.

| Campo | Fórmula | Denominador |
|---|---|---|
| `agua_red_publica_pct` | (c2_p6=1 + c2_p6=2) ÷ den × 100 | viviendas ocupadas con c2_p6 respondida |
| `agua_red_publica_dentro_pct` | c2_p6=1 ÷ den | ídem |
| `agua_red_publica_fuera_pct` | c2_p6=2 ÷ den | ídem |
| `agua_pilon_pct` | c2_p6=3 ÷ den | ídem |
| `agua_fuera_red_pct` | (c2_p6 ∈ {4,5,6,7,8,10}) ÷ den | ídem |
| `agua_servicio_diario_pct` | c2_p7=1 ÷ den | viviendas con c2_p7 respondida |
| `desague_red_publica_pct` | (c2_p10=1 + c2_p10=2) ÷ den | viviendas con c2_p10 respondida |
| `saneamiento_alternativo_pct` | (c2_p10=3 + 4) ÷ den | ídem |
| `sin_disposicion_sanitaria_pct` | (c2_p10=6 + 7) ÷ den | ídem |

- `percent(n, d) = round(n·100/d, 4)`; si `d = 0` devuelve `None` (sin dato, no 0).
- También guarda `distribucion_agua` y `distribucion_servicio_higienico` (conteos por código) y los tres denominadores (`viviendas_agua_respuesta`, `viviendas_continuidad_respuesta`, `viviendas_saneamiento_respuesta`), que la ficha muestra como "n viviendas que respondieron".
- Hogares (`t_total` no nulo) se cuentan aparte en `hogares_particulares_ocupantes_presentes`.

### A3. Censo 2017: educación (`load_cpv2017_poblacion.py`)
Universo: personas con `c5_p4_1 ≥ 25` y nivel educativo (`c5_p13_niv`) respondido.
- `educacion_baja_25mas_pct` = 100 × (nivel ∈ {1,2,3}) ÷ personas del universo. Es decir, sin nivel, inicial o primaria.
- Años de educación (proxy): nivel 1,2 → 0; 3 → `c5_p13_anio_pri`; 4 → 6 + `c5_p13_anio_sec`; 6 → 12; 7,8 → 14; 9 → 16; 10 → 18; nivel 5 (especial) → excluido.
- `educacion_promedio_anios_25mas` = Σ años ÷ personas con años válidos.
- Es un proxy por nivel, no años exactos (se aclara en `raw_variables`).

### A4. NBI
- `nbi_poblacion_al_menos_una_pct` y las cinco `nbi_hogares_*_pct` **no se calculan en este repositorio**: se importan ya hechos desde un archivo (`load_censo_2017.py`, lista `PROFILE_FIELDS`). La carga de GeoPerú los deja explícitamente nulos.
- `nbi_poblacion_manzanas` = Σ `POBNBI` de las manzanas del CCPP (`build_ccpp_geometries.py:160`). Es un **conteo absoluto de personas**, no un porcentaje, y no entra en el puntaje.

### A5. Lecturas satelitales (`process_landsat_ccpp.py`)
Por departamento y mes:
1. Se toman las escenas Landsat C2 L2 registradas del mes cuya huella contiene el punto del CCPP.
2. Se muestrea la banda en el **píxel del punto** (no promedio del polígono): `red, green, nir08, swir16, qa_pixel`.
3. Se descarta si alguna banda está enmascarada o `QA_PIXEL & 0b00111111 ≠ 0` (relleno, nube, cirro, sombra, nieve, nube dilatada).
4. Reflectancia = DN × 0,0000275 − 0,2.
5. Con `ND(a,b) = (a−b)/(a+b)`, acotado a [−1, 1] (`None` si |a+b| < 1e-12):
   - NDVI = ND(nir, red)
   - NDWI = ND(green, nir)
   - NDMI = ND(nir, swir)
   - MNDWI = ND(green, swir)
6. Con las escenas válidas del mes se guarda: media, mínimo, máximo, desviación estándar (poblacional), `sample_count = n`, `quality_flag = CLEAR_PIXEL`, `confidence = min(1, n/3)`, ámbito `CENTRO_POBLADO_PUNTO`, fecha = primer día del mes.
- IMERG y otros indicadores llegan por `load_environmental_indicators.py`, que **no calcula**: publica el valor de un CSV/JSON validado contra el catálogo.
- La API (`centro_poblado_indicators`) devuelve las filas tal cual, sin promediar entre fechas.

### A6. Cuenca y clase WRI (`load_wri_aqueduct.py`)
- La tabla `CUENCAS_AQUEDUCT_PERU` está **escrita en el código** (demanda y oferta 2050, `demand_cls`, `supply_cls`, `bivar_cls` 1–16). No se calcula a partir del raster de WRI.
- Geometría de la cuenca = unión de los límites de las provincias (o departamentos) listados.
- Asignación: CCPP de esas provincias → esa cuenca; los que quedan sin cuenca → la cuenca de geometría más cercana (`ST_Distance`).
- Consecuencia: todos los CCPP de una misma provincia comparten la misma clase WRI.

### A7. Puntaje de prioridad (`apps/analytics/services.py`, `formula_version decision-tree-2026-v2`)
Cada componente vale 0–100 y se acota con `bounded()`.

| Código | Valor | Peso | Se omite si |
|---|---|---|---|
| `water_deficit` | 100 − `agua_red_publica_pct` | 0,25 | no hay perfil de Censo o el % es nulo |
| `sanitation_deficit` | 100 − `desague_red_publica_pct` | 0,20 | ídem |
| `nbi` | `nbi_poblacion_al_menos_una_pct` | 0,20 | nulo |
| `low_education` | `educacion_baja_25mas_pct` | 0,05 | nulo |
| `aqueduct_risk` | `bivar_cls` ÷ 16 × 100 | 0,15 | sin cuenca o `bivar_cls` nulo |
| `investment_gap` | 100 si no hay proyecto activo vinculado, 0 si hay ≥ 1 | 0,15 | **nunca** |

- `score = Σ(valor·peso) ÷ Σ(pesos presentes)`. Los ausentes se omiten y el resto se reescala.
- Urgencia: ≥ 75 CRÍTICA, ≥ 60 ALTA, ≥ 45 MEDIA, < 45 BAJA ("Atendido / Monitoreo").
- `confidence = min(1, nº componentes ÷ 5)`.
- Ejemplo: CCPP sin Censo, sin cuenca y sin obra → solo `investment_gap` = 100 → score 100, CRÍTICA, confianza 0,2.
- Ejemplo: agua 40 % red, desagüe 10 %, NBI 60, educación baja 50, clase 12, sin obra → (60·0,25 + 90·0,20 + 60·0,20 + 50·0,05 + 75·0,15 + 100·0,15) ÷ 1,00 = 73,75 → ALTA.

### A8. Prestador del CCPP (`detect_operator_for_cp`)
- Se busca el departamento (y provincia/distrito si el directorio los lista) en `EPS_DIRECTORY` (en código).
- Si hay coincidencia **y** `poblacion > 2000` → EPS; en cualquier otro caso → JASS del CCPP (ámbito rural, D.L. 1280).
- No se comprueba que el CCPP esté dentro del área real de servicio de la EPS, solo la jurisdicción administrativa.

### A9. Qué muestra la ficha (`hud.js:388`)
- Cada indicador del Censo: valor con 1 decimal, fuente "INEI, Censo 2017", año, y "n viviendas que respondieron". Sin dato → "Sin dato en el Censo 2017 para este centro poblado". El NBI usa como base la población censada.
- Cada lectura ambiental: valor, fuente, fecha, nº de lecturas, calidad. Si la API falla: "No se pudo consultar…". Si no hay fila: "La API no entrega este indicador…". WRI se muestra como "Clase n/16".

### A10. Agregados territoriales (`precompute_territorial_indicators.py`)
Para distrito, provincia y departamento, sobre los CCPP de la unidad:
- NDWI, NDVI = promedio **simple** de `mean_value` de todas las filas `IndicatorValue` del CCPP (3 decimales). No pondera por población ni por fecha: mezcla meses.
- Precipitación = AVG (1 decimal); clase WRI = AVG redondeado a entero.
- Déficit de agua = AVG de (100 − `agua_red_publica_pct`) entre los CCPP con dato. Promedio **simple** de CCPP, no ponderado por viviendas.
- Población = Σ población; total CCPP = conteo distinto; cuenca = la más frecuente entre sus CCPP.
- Defecto problemático: si no hay clase WRI, la **etiqueta** dice "Clase 8/16" aunque `wri_cls` quede nulo.

---

## B. Nivel inversión (CUI)

### B1. Carga desde el MEF
- `sync_geoinvierte_nacional.py:171-175`:
  - `costo` = `MONTO`; `devengado` = `DEVENGUE`; `avance` = `avance` si el MEF lo trae.
  - Si no trae `avance` y hay costo > 0 y devengado: `avance = round(devengado ÷ costo × 100, 1)`.
  - Si falta todo, se conserva el valor previo (`existing.avance_ejecucion`) o queda `None`.
- `mef.py:121-124` (flujo CKAN): `presupuesto_planificado` (PIM/PIA), `presupuesto_ejecutado` (devengado), `costo_actualizado`, `avance_ejecucion` leídos tal cual, sin cálculo.
- El avance es **financiero** (devengado ÷ costo). La API lo expone también como `porcentaje_ejecucion_financiera`; no es avance físico.
- Cada carga calcula un hash del payload y registra cambios (`InvestmentChange`: creado, actualizado, reactivado). Los CUI que dejan de aparecer pasan a `active = false`.

### B2. Alcance de la lista
`filtered_projects` solo incluye `active = true` y, por defecto, funciones/nombres de saneamiento: `funcion = SANEAMIENTO` o nombre con "SANEAMIENTO", "AGUA POTABLE" o "AGUA Y SANEAMIENTO". Filtros opcionales: provincia, distrito, nivel, estado, operador (por texto), cierre, `avance_min`/`avance_max` (una obra con avance nulo no cumple ningún límite) y `only_geo` (coordenadas en el rango del Perú, excluyendo 0).

### B3. Vínculo obra → CCPP (`linking.py`, radio 10 km)
Se borran y reconstruyen los vínculos del alcance.
1. **Con coordenadas válidas** (no nulas ni (0,0)): un solo CCPP por obra (`DISTINCT ON project.id`), el más cercano dentro de 10 000 m (`ST_DWithin`), priorizando el mismo UBIGEO y luego la menor distancia. Tipo `PROXIMIDAD`; confianza 0,85 si coincide el UBIGEO, 0,65 si no; guarda la distancia.
2. **Sin coordenadas** y con UBIGEO: hasta 25 CCPP del UBIGEO (los 25 primeros por id) con geometría. Tipo `AREA_INFLUENCIA`, confianza 0,30, sin distancia.
3. Una obra con coordenadas pero sin CCPP a 10 km, o sin coordenadas ni UBIGEO, queda sin vínculo.
- El resto del sistema **no filtra por confianza**.

### B4. Prestador de la inversión (`detect_operator`)
Entradas: `raw_payload` MEF, entidad, nombre, descripción, ubicación y, si se consulta, el detalle del SSI.
- `is_eps_entity`: entidad/UEI/UF coincide con EPS, SEDAPAL, SEDALIB, SEDA, EMAPA*, EMUSAP*, EMSAP*, OTASS, etc.
- `is_mef_rural`: "RURAL" en subprograma, tipología o servicio, o UEI PNSR. `is_mef_urban`: "URBANO" en esos campos, UEI PNSU, o `is_eps_entity`.
- `is_rural_mention`: palabras como caserío, anexo, CCPP, letrina, comunidad en el texto.
- Orden de decisión (el primero que cumple gana):
  1. **EPS**: entidad EPS; o urbano + coincidencia con el directorio; o (no rural y sin mención rural y coincidencia con directorio y patrón EPS en el texto).
  2. **UGM/UTM** (texto).
  3. **ATM** (texto).
  4. **JASS**: subprograma/tipología rural, mención rural o texto JASS/comité de agua.
  5. **Urbano no EPS** → UGM municipal.
  6. Municipalidad provincial.
  7. Municipalidad distrital (ATM).
- Es una clasificación **por reglas sobre texto**, no un dato oficial del prestador.
- Nivel de gobierno: GN/GR/GL por el campo `nivel` o por patrones en la entidad.

### B5. Cierre
- `registro_cierre` en la ficha: primero `CIERRE_REGISTRADO` / `INFORME_CIERRE` del payload; si no, "CERRADO" cuando el estado contiene CERRAD o LIQUID; si no, "TIENE F9" si el payload lo indica; si no, "SIN CIERRE".
- Consulta en vivo (`fetch_ssi_data`): POST a `traeDetInvSSI` con el CUI numérico, tiempo máximo 10 s. Devuelve cierre, F9, fecha de liquidación, estado, situación, modalidad. Si falla, `consultado=false` y `registro_cierre = "NO CONSULTADO"`; no se supone un valor.

### B6. Indicadores territoriales de la inversión (`project_detail`)
Se busca un `TerritorialIndicator` por **nombre** (no por código): primero distrito, luego provincia, luego departamento; el primero que exista. Devuelve NDWI, NDVI, precipitación, clase WRI y cuenca de esa unidad, no del punto de la obra. Los nombres repetidos entre distritos pueden dar un resultado equivocado.

### B7. Resumen departamental (`department_summary_analytics`)
Con `filtered_projects` + departamento:
- `total_proyectos` = conteo; `costo_total` = Σ `costo_actualizado` (None si no hay montos); mostrado en millones con 1 decimal.
- `avance_promedio` = AVG simple de `avance_ejecucion` (ignora nulos, no pondera por costo).
- `con_cierre` = estado con CERRAD o LIQUID; `en_ejecucion` = total − con_cierre (incluye estados que no son ni cerrado ni en ejecución).
- `por_nivel` = conteos GN/GR/GL; `por_operador` = conteo por `detect_operator` de cada obra (EPS/JASS/ATM/resto).
- `total_ccpp` y `poblacion_total` = conteo y Σ población de los CCPP del departamento.
- `ccpp_con_obra` = CCPP distintos con al menos un vínculo a una obra activa (SQL); `ccpp_huerfanos = max(0, total_ccpp − ccpp_con_obra)`.
- `prioridad_social` = ALTA si `ccpp_huerfanos > 200`, si no MEDIA; `None` si no hay CCPP. Es un umbral fijo, igual para cualquier departamento.
- Ambiente: toma el `TerritorialIndicator` del departamento; si no existe, promedia `IndicatorValue` de sus CCPP y busca la cuenca de mayor intersección espacial (`ST_Area(ST_Intersection)`).
- `deficit_agua_promedio`, `deficit_saneamiento_promedio` y `nbi_promedio` se devuelven **siempre `None`**.
- Etiquetas: NDWI > 0,15 favorable, ≥ 0 moderada, < 0 déficit; NDVI > 0,60 densa, ≥ 0,35 moderada, si no baja; WRI ≥ 13 extremo, ≥ 8 moderado, si no bajo. El resumen del mapa en `hud.js:827` usa NDVI ≥ 0,50 como "favorable", distinto del 0,60 del API.
- Resultado cacheado 24 h bajo `dept_summary_v4_<md5>`; **la clave no incluye los filtros**, solo el departamento.

---

## C. Puntos débiles de los cálculos
1. **Brecha por vínculo**: un vínculo de 0,30 (por UBIGEO, hasta 25 CCPP por obra) cuenta como "con obra" en el puntaje y en el resumen. Infla "con obra" y reduce los huérfanos.
2. **Puntaje sin datos**: la brecha siempre está; un CCPP sin información sale crítico (100) con confianza 0,2.
3. **Inconsistencias de defecto**: `priorizacion_list` usa déficit de agua = 100 sin Censo; `priority_for_cp` omite el componente. La etiqueta WRI "Clase 8" del precálculo.
4. **Resumen siempre vacío** en déficits y NBI, pese a que el precálculo ya guarda el déficit de agua.
5. **Promedios simples**: avance (no ponderado por costo), déficit de agua (no ponderado por viviendas), NDVI/NDWI (mezcla de meses).
6. **WRI constante por provincia** y proveniente de una tabla manual.
7. **Prestador por texto**: clasificación heurística, no dato oficial.
8. **Clave de caché** sin filtros: dos consultas con filtros distintos comparten resultado.
9. **Umbrales distintos** de NDVI: 0,60 en el API y 0,50 en `hud.js`.
10. **Avance financiero** presentado como "avance de ejecución".

---

## D. Qué pasa en pantalla al elegir cada nivel (en palabras simples)

Diagrama: `docs/diagramas/indicadores-por-nivel.html`.

### D1. Departamento (lista desplegable)
1. Se cancelan todas las peticiones del departamento anterior y se limpia el mapa.
2. Se pide **una sola consulta de resumen** (`/api/analytics/departamento-resumen/`) y el límite del departamento.
3. El servidor trabaja sobre **todas** las obras activas del departamento (tengan o no coordenadas):
   - suma sus costos y promedia su avance;
   - cuenta los centros poblados (CCPP) del departamento y cuántos tienen al menos una obra vinculada;
   - los que no la tienen son «CCPP sin inversión».
4. Con el mapa alejado (zoom 8 o menos) se ven tres tarjetas: obras, brecha y disponibilidad de datos. Es el **único** lugar con el número de CCPP sin inversión.
5. El déficit de agua aparece como «Sin dato» a este nivel: el servidor lo devuelve siempre vacío.

### D2. Provincia y distrito (se «eligen» con el zoom, no con un menú)
1. Con zoom 9 o 10 el panel pasa a «Provincia»; con zoom 11 o más, a «Distrito». También sirve un clic en el polígono, pero solo acerca el mapa: **no filtra** la lista de inversiones.
2. La pantalla busca la provincia o el distrito cuyo recuadro contiene el centro del mapa. Si ninguno lo contiene, toma el más cercano si está a menos de 80 km.
3. **Datos del territorio** (agua de superficie, vegetación, lluvia, clase de estrés hídrico, cuenca, déficit de agua): ya vienen precalculados para esa unidad. Son el **promedio simple** de sus CCPP. El déficit de agua es el promedio de «100 − agua por red» de los CCPP con Censo.
4. **Obras, dinero y avance**: se calculan en el navegador con las obras ya cargadas (hasta 1 500, solo las que tienen coordenadas) cuyo punto cae **dentro de la pantalla**. Es un recuadro del mapa, no el contorno de la provincia ni del distrito. Si mueves o amplías el mapa, las cifras cambian.
5. El promedio de avance cuenta como 0 las obras sin dato (el mapa de obras entrega 0 cuando el MEF no informa).
6. «CCPP en el ámbito visible» cuenta solo los CCPP cargados (máximo 1 000 por departamento), y la brecha dice «Sin dato».
7. El color del mapa por provincia o distrito suma el costo de las obras cargadas con ese nombre o UBIGEO. Escalas fijas en millones de soles. Gris claro = sin obras (o con montos vacíos).

### D3. Centro poblado (clic en un punto, zoom 12 o más)
1. Solo se dibujan los primeros 1 000 CCPP del departamento, sin aviso de recorte (Puno tiene 9 372).
2. El color y el tamaño del punto dependen del dinero de las obras vinculadas. Una obra ligada a 25 CCPP suma su costo completo en cada uno.
3. Al hacer clic se piden en paralelo: ficha, puntaje de prioridad, lecturas ambientales y obras vinculadas.
4. Todo es del propio CCPP: Censo (con cuántas viviendas respondieron), lecturas satelitales del punto con fecha y calidad, clase WRI (la de su cuenca) y el puntaje de la sección A7.
5. Si falta algo se muestra «Sin dato» o «Sin lectura», nunca un valor de relleno.
6. Se dibuja su contorno: por manzanas del INEI si existe, o un polígono aproximado por teselación.

### D4. Inversión (clic en un punto de obra o en la lista)
1. Se piden la ficha del proyecto y la consulta en vivo al SSI.
2. Costo y avance salen del MEF. Prestador por reglas de texto (B4). Cierre: de la base o del SSI.
3. El ambiente se busca por **nombre**: primero el distrito de la obra, si no la provincia, si no el departamento. Es el valor del territorio, no del punto exacto.
4. El Censo no se atribuye a la obra. Se ve en cada CCPP vinculado, desde la lista de vinculados.
5. La lista de inversiones filtra solo por departamento, texto y los filtros rápidos (EPS, en ejecución, avance, con coordenadas), no por provincia ni distrito.

### D5. Modo «Celdas hexagonales» (heatmap)
- Mapa de calor: usa el puntaje real de hasta 1 500 CCPP (los más poblados): crítica pesa 1,0, alta 0,65 y el resto 0,3.
- Cada hexágono (radio ≈ 11 km) cuenta CCPP, población y obras que caen en él. Pero su **puntaje y su desglose son fijos del código**, no calculados con datos:
  - CCPP y ninguna obra: 88/100 («Brecha crítica»), con 36,3 + 30 + 21,7 puntos escritos a mano y un «déficit de agua 72,5 %» fijo en el texto.
  - Con obras: 45 (si suman menos de S/ 10 M) o 30; color verde si suman S/ 5 M o más, ámbar si no.
  - Sin CCPP ni obras: 20.
- Estos números no deben leerse como indicadores.

### D6. Diferencias que conviene conocer
| Situación | Efecto |
|---|---|
| Zoom 9–10 | El panel dice «provincia» pero el mapa pinta distritos. |
| Departamento vs. zoom de provincia | Mismas obras, cifras distintas: el departamento usa todas las obras; la provincia, solo las visibles con coordenadas. |
| Recorte de 1 500 obras o 1 000 CCPP | No se avisa. |
| Obra sin avance en el mapa | Se muestra como 0 %. |
| Hexágonos | Puntajes fijos. |

---

## E. Lluvias territoriales T2 y Alerta combinada (`v3.2`)

1. **Niveles y cálculo zonal directo (`direct_level`)**:
   - `TerritorialRainfallDaily` y `TerritorialRainfallForecast` (`apps/catalog/models.py`, migración `catalog.0012`) cubren los 6 niveles `t2-nacional` (`PERU`, `parent_node_id=None`, disuelto desde `macro`), `t2-macro`, `t2-region`, `t2-n1`, `t2-n1_5` y `t2-n2`.
   - `compute_direct_levels` (`apps/catalog/rainfall_zonal.py`), `monitor_hierarchy` (`rainfall_monitor.py`) y `compute_forecast_hierarchy` (`rainfall_forecast.py`) —ejecutados por `assign_t2_rainfall`, `monitor_t2_rainfall` y `sync_t2_rainfall_forecast`— calculan intersecciones y estadísticas directamente sobre la geometría de cada nivel (en lugar de promediar hacia arriba desde `n2`), exponiendo `aggregation_mode: "direct_level"` y `source_method: "direct_level"` en `apps/api/rainfall.py`.
2. **Definición de `Alerta combinada` (`frontend/js/executive/tabs/tab-lluvias.js`)**:
   - Se activa cuando un territorio presenta simultáneamente:
     - **Anomalía observada activa**: `obsSeveridad > 0` o estado observado distinto de `normal`, `estacion_seca`, `sin_dato` y `no_calculable`.
     - **Pronóstico de lluvia alta** en al menos un horizonte (`+1d`, `+3d`, `+7d` o `+15d`): clasificación `lluvia_intensa` / `lluvia_extrema`, o `ratio >= 1.5` (`>= 1.5x` la normal histórica CPC).
