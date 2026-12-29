# Módulo 03: Motor de Inversiones, Brechas y Vinculación CUI–CCPP (`v3.0.0-stable`)

> [!NOTE]
> **Estado: `v3.0.0-stable` — Implementado y en producción.**
> Este documento especifica de forma exhaustiva y reproducible el pipeline de ingesta financiera MEF/SSI, las reglas de cálculo de ejecución y brechas, el subsistema de vinculación territorial CUI–CCPP (Oleada 3 / `ProjectLinkV3`), los KPIs compuestos del cruce Censo 2017 × Cartera y la agregación multinivel sobre la jerarquía territorial T2 FORMA.

---

## 1. Guía para Lectores No Técnicos

### 1.1 ¿Cómo se cruza la información de proyectos del MEF/SSI con los centros poblados del Censo 2017?

Cada proyecto público de agua y saneamiento registrado en el Ministerio de Economía y Finanzas (MEF / Sistema de Seguimiento de Inversiones - SSI) se identifica mediante un **Código Único de Inversiones (CUI)**. Sin embargo, el registro original del MEF suele indicar únicamente el distrito donde se ubica la obra y, en ocasiones, una coordenada puntual o un nombre descriptivo largo, sin listar de forma estructurada los códigos censales de los centros poblados (CCPP) beneficiados.

Para saber qué localidades del **Censo Nacional INEI 2017** atiende cada proyecto, la plataforma combina dos mecanismos complementarios:

1. **Vinculación geoespacial y catastral (`ProjectCentroPoblado`)**: cruza la ubicación reportada por la obra con la cartografía de centros poblados del país y clasifica la certeza del vínculo en una escalera de 4 niveles:
   - **Nivel A**: el expediente menciona explícitamente al CCPP como beneficiario directo.
   - **Nivel B**: la coordenada de la obra coincide geométricamente con el CCPP o se encuentra a **2 km o menos** (`<= 2000 m`).
   - **Nivel C**: la coordenada está cerca de la zona (`> 2000 m`), pero sin confirmación directa (*"Cercano al punto de la obra; no confirmado"*).
   - **Nivel D**: solo se sabe que la obra pertenece al mismo distrito (*"Solo se sabe que la obra está en el mismo distrito"*). Los CCPP de nivel D **no se suman** como población atendida porque no se puede asegurar cuáles atiende la obra.
2. **Motor de vinculación lingüística e IA (`ProjectLinkV3` — Oleada 3)**: lee el nombre oficial y la alternativa técnica de cada proyecto, busca coincidencias exactas con los nombres de los CCPP del mismo distrito (descartando menciones a distritos o provincias) y, en casos ambiguos, utiliza un modelo de lenguaje con verificación independiente para confirmar qué localidades fueron nombradas explícitamente en el texto.

A partir de estos vínculos, cada CCPP pertenece a una unidad territorial de la jerarquía **T2 FORMA** (`N2` → subzona `N1.5` → zona canónica `N1` → Región → Macroregión → Nacional). De este modo, las brechas sociales del Censo 2017 y la cartera de inversiones del MEF quedan alineadas sobre el mismo territorio, evitando contar dos veces un mismo proyecto dentro de una misma jurisdicción.

### 1.2 ¿Qué significan las brechas de agua/alcantarillado y el avance de inversión?

- **Brecha de agua por red pública (`agua_sin_red_pct`)**: porcentaje de viviendas particulares ocupadas dentro de un territorio que **no** cuentan con acceso a agua potable mediante red pública (ni dentro ni fuera de la vivienda, ni pilón de uso público según cobertura de red definida en el censo). Se calcula como `100 - cobertura de red pública (%)`.
- **Brecha de alcantarillado / desagüe (`desague_sin_red_pct`)**: porcentaje de viviendas sin conexión a red pública de desagüe (`100 - desague_red_publica_pct`).
- **Brecha de continuidad (`sin_continuidad_24h_pct`)**: porcentaje de viviendas que no reciben servicio de agua todos los días de la semana (`100 - continuidad_24h_pct`).
- **Costo actualizado (`costo_actualizado`)**: presupuesto total vigente que cuesta ejecutar completamente el proyecto de inversión a lo largo de toda su vida útil.
- **Devengado acumulado (`presupuesto_ejecutado` / `devengado_total`)**: monto total en soles que ya se ha ejecutado (pagado/devengado) desde el inicio del proyecto hasta la fecha (acumulado de años anteriores más el año actual).
- **Avance de inversión (`avance_costo_pct`)**: porcentaje del costo total de la obra que ya fue ejecutado (`devengado acumulado / costo actualizado × 100`). Permite saber qué tan avanzada está realmente la obra en su ciclo de vida. Un proyecto o territorio con `avance_costo_pct < 35%` se clasifica como de **baja ejecución**.
- **Brecha financiera (`brecha_financiera`)**: saldo en soles que todavía falta ejecutar para concluir la cartera del territorio (`costo_actualizado_total - devengado_total`).

---

## 2. Pipeline de Ingesta MEF/SSI y Reglas Financieras

### 2.1 Origen de datos y mecanismo de sincronización

El conector productivo ([`apps/ingestion/mef.py`](../../../backend/apps/ingestion/mef.py)) reutiliza el paginador del script base (`sync_inversiones_mef.py`) contra la API CKAN de Datos Abiertos del MEF:

- **Endpoint**: `https://api.datosabiertos.mef.gob.pe/DatosAbiertos/v1/datastore_search`
- **Resource ID**: `f9cc4ba0-931a-4b70-86c9-eacbd8c68596`
- **Paginación y resiliencia**: lotes de `limit = 1000`, `timeout_seconds = 60`, `retries = 3`.
- **Aislamiento por ámbito (`scope_key`)**: cada combinación de `resource_id` y filtros exactos genera un `scope_key` independiente para que sincronizaciones parciales no desactiven registros de otros ámbitos.
- **Protección contra respuestas vacías**: si `fetch_result.records` está vacío y `api_total != 0` (salvo `allow_empty=True`), la persistencia lanza `SyncError` y no modifica la base de datos.

Durante `persist_snapshot`:
1. Se registra una corrida en `InvestmentSyncRun`.
2. Dentro de una transacción atómica (`transaction.atomic()`), se realiza un *upsert* en lotes (`batch_size=1000`) sobre `InvestmentProject` (`core_investmentproject`), deduplicado por `(scope_key, codigo_inversion)`.
3. Se compara el `payload_hash` (SHA-256 del registro canónico) con el almacenado previamente para registrar trazabilidad en `InvestmentChange` con cuatro estados: `inserted`, `updated`, `reactivated` o `deactivated` (proyectos activos que desaparecen del snapshot actual).

### 2.2 Campos clave y reglas de extracción

| Campo en `InvestmentProject` / API | Claves fuente en payload MEF (orden de prioridad) | Regla de transformación / sanitización |
| :--- | :--- | :--- |
| `codigo_inversion` (`cui`) | `CODIGO_UNICO`, `CUI`, `CODIGO UNICO` | Normalizado con `normalize_cui()`; registros sin CUI se descartan y contabilizan en `records_without_cui`. |
| `costo_actualizado` | `COSTO_ACTUALIZADO`, `COSTO DE INVERSION ACTUALIZADO` | `Decimal` limpio (elimina símbolos no numéricos y comas). |
| `presupuesto_planificado` (`pim_total`) | En ingesta: `PRESUPUESTO_PLANIFICADO`, `PIM`, `PIM_ANIO_ACTUAL`, `PIM_ANUAL`, `PIM_TOTAL`, `PIA`, `PIA_ANIO_ACTUAL`.<br>En hidratación API (`olmoearth_inversiones.py`): `PIM_ANIO_ACTUAL`, `PIM_ANUAL`, `PIM_TOTAL`. | `Decimal` / `float` opcional (`None` si ausente o inválido). |
| `presupuesto_ejecutado` (`devengado_total`) | `PRESUPUESTO_EJECUTADO`, `DEVENGADO`, `MONTO_DEVENGADO`, `DEVENGADO_ACUMULADO`, `DEVENGUE`.<br>Fallback compuesto: `DEVEN_ACUMUL_ANIO_ANT + DEV_ANIO_ACTUAL` (o `DEV_ACUMULADO_ANIO_ANT + DEV_ACTUAL`). | Si la clave directa es `None`, suma el devengado acumulado de años anteriores más el del año actual (`round(dev_ant + dev_act, 2)`). |
| `avance_ejecucion` (`avance_pct`) | `AVANCE_EJECUCION`, `AVANCE DE EJECUCION` | Si `< 0.0` → `0.0`. Si `> 100.0` → se recalcula como `min(100, (presupuesto_ejecutado / costo_actualizado) * 100)` cuando `costo_actualizado > 0` y `presupuesto_ejecutado >= 0`; en otro caso `100.0`. |
| `geometry` (`latitud`, `longitud`) | `LATITUD`/`LATITUDE`, `LONGITUD`/`LONGITUDE` | `Point(lon, lat, srid=4326)` válido solo si ambos son no nulos, distintos de `(0, 0)` y dentro de `[-90, 90] × [-180, 180]`. |
| `grupo` (derivado en API) | `estado` | `"activo"` si `estado.upper() not in {"CERRADO", "DESACTIVADO"}`; en otro caso `"cerrado"`. |

### 2.3 Por qué se usa `avance_costo_pct` en lugar de `devengado / pim`

En las finanzas públicas peruanas (MEF/SSI), el **devengado acumulado** (`presupuesto_ejecutado_total` / `devengado_total`) refleja el gasto acumulado **multianual** desde el inicio del proyecto, mientras que el **PIM** (`pim_total` / `presupuesto_planificado`) refleja únicamente el Presupuesto Institucional Modificado del **año fiscal vigente**.

Por esta incompatibilidad temporal:
- El cociente `avance_financiero_pct = (ejecutado_total / pim_total) * 100` (y su múltiplo `ratioDevengadoPim = devengado / pim`) puede superar ampliamente el `100%` (p. ej., `2.5×` o `10×` en proyectos multianuales avanzados que en el año actual solo tienen asignado un saldo menor en el PIM).
- Por ello, la métrica canónica de avance de la inversión en la plataforma es **`avance_costo_pct`**:

$$\text{avance\_costo\_pct} = \text{round}\left(\frac{\text{ejecutado\_total}}{\text{costo\_total}} \times 100.0,\ 2\right) \quad (\text{si } \text{costo\_total} > 0 \text{ y } \text{ejecutado\_total} \neq \text{null})$$

En `_build_kpi_inversiones` (`apps/api/olmoearth_inversiones.py`), si `costo_total` no está disponible o es `0`, se utiliza como respaldo `avance_ponderado_pct`:

$$\text{avance\_ponderado\_pct} = \text{round}\left(\frac{\sum_{i \in V} c_i \cdot a_i}{\sum_{i \in V} c_i},\ 2\right)$$

donde $V$ es el subconjunto de proyectos del ámbito con `costo_actualizado > 0` y `0 <= avance_pct <= 100`. La brecha financiera agregada es:

$$\text{brecha\_financiera} = \text{round}\big(\text{costo\_total} - (\text{ejecutado\_total} \lor 0.0),\ 2\big)$$

*(En el cliente ejecutivo [`executive-context.js`](../../../frontend/js/executive/executive-context.js), si la API no precalcula `brecha_financiera`, se trunca a mínimo cero: `Math.max(0, costo - devengado)`).*

### 2.4 Criterios de baja ejecución, datos dudosos e inactividad

1. **Baja ejecución (`baja_ejecucion`)**:
   - En el cruce territorial Cartera × Exposición Hídrica (`tab-lluvias.js`), un nodo con proyectos (`n_proyectos > 0`) se clasifica como **`baja_ejecucion`** cuando **`avance_costo_pct < 35`** (usando como fallbacks `avance_financiero_pct` o `(devengado / costo_actualizado) * 100`).
   - En la barra visual de progreso (`tab-inversiones.js`), los umbrales de estado son: `< 35%` crítico (`is-low`), `35% – 69.9%` intermedio (`is-mid`) y `>= 70%` alto (`is-high`).
   - En el puntaje de brecha del Panorama (`tab-panorama.js`), los nodos sin proyectos suman `+35` puntos y los de ejecución `< 50%` suman `(50 - avance_costo_pct) * 0.7`.
2. **Dato dudoso (`DATO_DUDOSO`)**:
   - En `extract_devengado_info` (`apps/api/views.py`), si `devengado_acumulado > costo_val` o el porcentaje calculado resulta `< 0` o `> 100`, se marca como `"DATO_DUDOSO"`. En el rollup territorial (`apps/analytics/rollup.py`), estos proyectos se contabilizan en `n_avance_dudoso`.
3. **Obras sin devengado en 12 meses o más (`n_cui_sin_devengado_12m`)**:
   - Calculado en `rollup.py` a partir del campo `ULTIMO_DEVENGADO` del payload MEF; cuenta los CUI únicos con `meses_desde_ultimo_devengado >= 12`.

---

## 3. Metodología de Vinculación CUI–CCPP (Oleada 3 / `ProjectLinkV3`)

El subsistema de vinculación (`apps/core/linking/`) implementa una **cascada de precisión y costo controlado (A → B → C → D)** sobre el universo de proyectos de saneamiento con UBIGEO conocido, almacenando sus resultados exclusivamente en la tabla `core_projectlink_v3` (`ProjectLinkV3`).

```mermaid
flowchart TD
    IN["Proyecto CUI + UBIGEO + Texto normalizado"] --> P1["Pista A: Reglas Estrictas (reglas_estrictas)<br/>Palabra completa len >= 4, sin CONTEXTO_ADMIN ni subcadenas"]
    P1 -->|"Exactamente 1 CCPP"| NA["Nivel A (metodo='reglas', costo=$0, revisar=False)"]
    P1 -->|"0 o >= 2 CCPP"| PRE{"¿len(candidatos) > 150?"}
    PRE -->|"Sí"| K60["preseleccionar(k=60)<br/>Exactos (score=2.0) + difflib SequenceMatcher"]
    PRE -->|"No"| P2["Pista B: Proponente LLM (OpenRouter)<br/>gpt-6-luna / fallback deepseek-v4.1-flash"]
    K60 --> P2
    P2 --> VAL{"Validación estricta<br/>¿Código en lista cerrada Y citas en texto?"}
    VAL -->|"Sin códigos / cita inválida"| Z0["0 vínculos generados"]
    VAL -->|"Propone >= 1 código"| P3["Pista C: Verificador JEV (~typesafe/jev-latest)<br/>Preguntas 'noul' en 2 órdenes barajados (run1, run2)<br/>Umbral = 0.5"]
    P3 -->|"p1 >= 0.5 y p2 >= 0.5"| NB["Nivel B (aceptado=True, revisar=False)"]
    P3 -->|"dec1 != dec2 (discrepancia)"| NC["Nivel C (aceptado=False, revisar=True)"]
    P3 -->|"p1 < 0.5 y p2 < 0.5"| ND["Nivel D (aceptado=False, revisar=False)"]
```

### 3.1 Normalización toponímica y construcción de texto (`normalizar.py`)

- **Normalización léxica `norm(s)`**:
  1. Descomposición Unicode `NFKD` y eliminación de marcas combinantes (diacríticos/tildes).
  2. Conversión a mayúsculas (`.upper()`).
  3. Reemplazo de cualquier secuencia no alfanumérica (`[^A-Z0-9]+`) por un espacio simple y colapso de espacios.
- **Variantes de nombres con paréntesis `norm_name_variants(nombre)`**:
  Si el nombre del CCPP cumple `^(.*?)\((.*?)\)(.*)$`, genera hasta 3 variantes normalizadas no vacías: (1) nombre completo, (2) nombre sin el bloque entre paréntesis, y (3) contenido interior del paréntesis.
- **Filtro de contexto administrativo (`CONTEXTO_ADMIN`)**:
  Expresión regular `r"(DISTRITO|PROVINCIA|DEPARTAMENTO|REGION|DPTO|PROV|DIST)( DE| DEL)?$"` evaluada inmediatamente antes del inicio de una coincidencia en el texto normalizado (`tn[:a].rstrip()`). Impide vincular un CCPP homónimo de la capital distrital cuando el texto solo dice *"EN EL DISTRITO DE ..."*.
- **Tipificación y extracción de texto (`detectar_tipo` / `normalizar_inversion`)**:
  - Mapeo `TIPO_INVERSION_MAP`: `"PROYECTO DE INVERSION" -> "PI"`, `"PIP MAYOR (SNIP)" -> "PIP"`, `"PIP MENOR (SNIP)" -> "PIP"`, `"INVERSIONES IOARR" -> "IOARR"`, `"INTERVENCIONES IRI" -> "IRI"`. Sin clave `TIPO_INVERSION` → `"XY"`; otro valor → `"OTRO"`.
  - Texto evaluado:
    - `PI` / `PIP`: `nombre + "\nALTERNATIVA: " + ALTERNATIVA[:1800]` (si existe `ALTERNATIVA`).
    - `IOARR` / `IRI`: `NOMBRE_INVERSION` (fallback `nombre`).
    - `XY`: `NOMBRE_PRO` (fallback `nombre`), extrayendo además `NOMBRE_LOC`, `ID_CCPP` y coordenadas `X`/`Y` con detección de ejes para Perú (`lon ∈ [-85.0, -65.0]`, `lat ∈ [-22.0, 2.0]`).

### 3.2 Reglas exactas de la Cascada A / B / C / D

1. **Universo de candidatos (`reglas.py`)**:
   Se obtienen los `CentroPoblado` con el mismo `ubigeo` distrital del CUI, ordenados por `(-poblacion, codigo_inei)`.
2. **Paso 1 — Pista A (`reglas` / `reglas_estrictas`)**:
   - Busca cada variante de nombre de CCPP de longitud **`>= 4` caracteres** como palabra completa (`(?<![A-Z0-9])v(?![A-Z0-9])`) dentro de `norm(texto)`.
   - Con `estricto=True`, descarta toda ocurrencia precedida por `CONTEXTO_ADMIN` y toda ocurrencia contenida estrictamente dentro de un span más largo de otro candidato (p. ej., descarta `SAN JUAN` si aparece dentro de `SAN JUAN BAUTISTA`).
   - Si queda **exactamente 1 código**, se emite **Nivel A** (`metodo="reglas"`, `modelo="reglas_estrictas"`, `jev_prob=None`, `revisar=False`) con costo `$0`. Si quedan `0` o `>= 2`, pasa a Pista B.
3. **Preselección cuando `len(candidatos) > 150` (`preseleccionar`)**:
   - Reduce el listado a los **`k = 60`** mejores candidatos para no saturar el contexto del LLM.
   - Asigna `score = 2.0` a coincidencias exactas (`estricto=False`); para el resto calcula el máximo `difflib.SequenceMatcher(None, g, v).ratio()` contra n-gramas de 1 a 4 palabras del texto (solo variantes `len(v) >= 4` con `abs(len(g) - len(v)) <= 3`). Ordena por `(-score, -poblacion)`.
4. **Paso 2 — Pista B: Proponente LLM (`proponente.py`)**:
   - Invoca `https://openrouter.ai/api/v1/chat/completions` con `temperature=0`, `max_tokens=900`, `reasoning={"enabled": False}`, `response_format={"type": "json_schema", "json_schema": SCHEMA}` (`strict: True`, `PROMPT_VERSION = "v3-ola3-b-1"`).
   - **Modelo primario**: `openai/gpt-6-luna`. **Respaldo automático** ante `OpenRouterError`: `deepseek/deepseek-v4.1-flash`.
   - **Caché y tope de gasto**: `CacheGastoManager` persiste respuestas en JSONL indexadas por `SHA-256(modelo + SYSTEM_PROMPT + user_prompt + SCHEMA + reason_off)` y bloquea llamadas con `TopeGastoAlcanzadoError` al alcanzar `TOPE_USD_DEFAULT = 3.0` (configurables vía `VINCULAR_V3_CACHE` y `VINCULAR_V3_TOPE_USD`).
   - **Validación anti-alucinación (`validar_respuesta`)**: cada código debe pertenecer a `candidatos_codigos`, y **cada fragmento** de `evidencia` (separado por `|`) debe existir literalmente en `norm(texto)`. Si falta o falla alguna cita, la propuesta entera se descarta (`mencionados=[]`, `cita_invalida=True`).
5. **Paso 3 — Pista C: Verificador JEV (`verificador.py`)**:
   - Invoca `POST https://openrouter.ai/api/alpha/decisions` con modelo `~typesafe/jev-latest` y preguntas tipo `"noul"` en bloques de hasta `MAX_PREGUNTAS_POR_CHUNK = 120` (*"¿el centro poblado X es nombrado explícitamente como localidad de la obra?"*). Homónimos en el distrito se desambiguan agregando `[codigo[-4:]]`.
   - Ejecuta **dos corridas barajadas** (`seed1 = f"{cui}-run1"`, `seed2 = f"{cui}-run2"`) con umbral `UMBRAL_DEFAULT = 0.5` y probabilidad final `prob = round((p1 + p2) / 2.0, 4)`.
   - **Asignación de nivel**:
     - **Nivel B**: `p1 >= 0.5` y `p2 >= 0.5` (`aceptado=True`, `revisar=False`).
     - **Nivel C**: las decisiones discrepan (`dec1 != dec2`) → `aceptado=False`, **`revisar=True`** (revisión humana).
     - **Nivel D**: ambas rechazan (`p1 < 0.5` y `p2 < 0.5`) → `aceptado=False`, `revisar=False` (se conserva en `core_projectlink_v3` con nivel degradado).

> [!IMPORTANT]
> **Consumo productivo de `ProjectLinkV3`**: en la Ficha 360° (`apps/api/vinculos.py`) y en la agregación territorial PostGIS (`apps/api/olmoearth_inversiones.py` y `olmoearth_t2.py`), únicamente se incorporan a los indicadores los vínculos de `ProjectLinkV3` con **`nivel__in=["A", "B"]`** (o `estado__in=["CONFIRMADO", "PROPUESTO"]` si existe el campo), evitando contaminar los agregados territoriales con casos dudosos (`C`) o rechazados (`D`).

### 3.3 Comando de gestión `vincular_v3`

Ubicado en [`apps/core/management/commands/vincular_v3.py`](../../../backend/apps/core/management/commands/vincular_v3.py):

- **Selección de proyectos**: `InvestmentProject` con `active=True`, `ubigeo != ""`, `tipo != "OTRO"`, filtrados a saneamiento (`funcion__icontains="SANEAMIENTO"` | `nombre__icontains="SANEAMIENTO"` | `nombre__icontains="AGUA POTABLE"` | `raw_payload__NOM_FUNCIO__iexact="SANEAMIENTO"`), deduplicados por `codigo_inversion`.
- **Opciones CLI**:
  - `--dry-run` (activo por defecto `True`): simula toda la cascada e imprime `formatear_reporte(reporte)` sin escribir en base de datos.
  - `--no-dry-run` / `--aplicar`: persiste resultados mediante `update_or_create(cui, ccpp_codigo)` **exclusivamente** en `core_projectlink_v3` (`ProjectLinkV3`), sin modificar jamás `core_projectcentropoblado`.
  - `--limite N`: procesa como máximo `N` CUIs únicos.
  - `--ubigeo PREFIJO`: filtra por UBIGEO exacto o prefijo departamental/provincial.
- **Requisito de entorno**: `OPENROUTER_API_KEY` para invocar Pista B y Pista C cuando no hay acierto en caché.

---

## 4. KPIs Compuestos y Cruce Censo 2017 × Cartera

### 4.1 Fórmulas de inversión per cápita, densidad y concentración Pareto Top 5

En el backend (`apps/api/olmoearth_inversiones.py`) y en el adaptador ejecutivo ([`executive-context.js`](../../../frontend/js/executive/executive-context.js)):

| KPI | Fórmula exacta | Condición de validez / notas |
| :--- | :--- | :--- |
| **Concentración Pareto Top 5 (`top5_costo_pct`)** | $\text{round}\left(\frac{\sum \text{sorted}(\text{costo}, \text{desc})[:5]}{\text{costo\_actualizado\_total}} \times 100.0,\ 2\right)$ | `costo_actualizado_total > 0` y al menos 1 proyecto con costo. |
| **Costo per cápita (`costoPerCapita`)** | $\frac{\text{costo\_actualizado\_total}}{\text{poblacion\_total}}$ | `poblacion_total > 0`. |
| **Brecha per cápita (`brechaPerCapita`)** | $\frac{\text{brecha\_financiera}}{\text{poblacion\_total}}$ | `poblacion_total > 0`. |
| **PIM per cápita (`pimPerCapita`)** | $\frac{\text{pim\_total}}{\text{poblacion\_total}}$ | `poblacion_total > 0`. |
| **PIM por CCPP (`pim_por_ccpp`)** | $\text{round}\left(\frac{\text{pim\_total}}{\text{ccpp\_total}},\ 2\right)$ | `ccpp_total > 0`. |
| **Densidad de cartera (`proyectos_por_100_ccpp`)** | $\text{round}\left(\frac{\text{total\_proyectos}}{\text{ccpp\_total}} \times 100.0,\ 2\right)$ | `ccpp_total > 0`. |
| **Ratio beneficiarios / población C** (`vinculos.py`) | $\text{round}\left(\frac{\text{beneficiarios\_declarados}}{\text{poblacion\_c}},\ 2\right)$ | Solo sobre CCPP de nivel C con población conocida (`poblacion_c > 0`). |

### 4.2 Cruce Censo 2017 × Cartera y Matriz de Cuadrantes

#### A. Brechas censales ponderadas (`_get_brechas_censo` y `calculate_service_metric`)
En `apps/api/olmoearth_t2.py` y `apps/analytics/rollup.py`, las métricas censales de un ámbito territorial se obtienen ponderando por viviendas con respuesta (o población para NBI):

$$\text{cobertura\_ponderada} = \text{round}\left(\frac{\sum_{i} \text{pct}_i \cdot \text{viviendas\_resp}_i}{\sum_{i} \text{viviendas\_resp}_i},\ 2\right)$$

$$\text{brecha\_pct} = \text{round}(100.0 - \text{cobertura\_ponderada},\ 2), \qquad \text{viviendas\_sin\_red} = \text{round}\left(\sum_i \text{viviendas\_resp}_i \cdot \frac{\text{brecha\_pct}}{100.0}\right)$$

- Aplicado simétricamente a **agua por red pública** (`viviendas_agua_respuesta`), **desagüe por red pública** (`viviendas_saneamiento_respuesta`) y **continuidad diaria 24h** (`viviendas_continuidad_respuesta`).
- Para **NBI (`nbi_pct`)**, se pondera `nbi_poblacion_al_menos_una_pct` por `poblacion_censada`, usando `sin_disposicion_sanitaria_pct` como respaldo si no existe dato NBI.
- En `rollup.py`, si el denominador total de viviendas es `0` o `n_with_value == 0` se marca `SIN_DATO`; si el denominador es `< 30` se marca `MUESTRA_INSUFICIENTE`.

#### B. Índice de Prioridad Multicriterio por CCPP (`priority_for_cp`)
En `apps/analytics/services.py` (`formula_version = "decision-tree-2026-v2"`), cada CCPP recibe un puntaje `[0, 100]` como promedio ponderado de hasta 6 componentes disponibles:

| Código | Dimensión / Fuente | Fórmula de valor `[0, 100]` | Peso |
| :--- | :--- | :--- | :---: |
| `water_deficit` | Social (Censo 2017) | `bounded(100.0 - agua_red_publica_pct)` | `0.25` |
| `sanitation_deficit` | Social (Censo 2017) | `bounded(100.0 - desague_red_publica_pct)` | `0.20` |
| `nbi` | Social (Censo 2017) | `bounded(nbi_poblacion_al_menos_una_pct ?? sin_disposicion_sanitaria_pct)` | `0.20` |
| `low_education` | Social (Censo 2017) | `bounded(educacion_baja_25mas_pct)` | `0.05` |
| `aqueduct_risk` | Hídrica (WRI Aqueduct 4.0) | `bounded((cuenca.bivar_cls / 16.0) * 100.0)` | `0.15` |
| `investment_gap` | Cartera (MEF / SSI) | `100.0` si `active_projects == 0`, `0.0` si `active_projects > 0` | `0.15` |

Clasificación de urgencia: `>= 75.0` → `CRITICA`; `>= 60.0` → `ALTA`; `>= 45.0` → `MEDIA`; `< 45.0` → `BAJA`.

#### C. Matriz de Cuadrantes y Cruces en el Tablero Ejecutivo
1. **Matriz Cuadrante Ejecución vs. Presión Hídrica (`tab-panorama.js`, `quadrantChartHtml`)**:
   - **Eje X**: `avance_costo_pct` acotado a `[0, 100]`.
   - **Eje Y**: magnitud de anomalía de lluvia a 7 días `|anomalia_pct_promedio_7d|`.
   - **Líneas divisorias**: **medianas** del conjunto de subunidades graficadas (`medAv`, `medAnom`).
   - **Tamaño de burbuja**: `r = 6 + sqrt(weight / maxWeight) * 14`, donde `weight` es `brecha_financiera` (si `> 0`) o `poblacion_total`.
   - **Zona crítica** (cuadrante superior izquierdo): `avance_costo_pct < medAv` y `|anomalia_7d| >= medAnom` (**alta presión hídrica + bajo avance de obra**).
2. **Cruce Cartera × Exposición Hídrica (`tab-lluvias.js`, `classifyCross` / `nodePriorityScore`)**:
   - Clasifica cada nodo en: `sin_proyectos` (`n_proyectos == 0`, `gapBonus = 30`), `baja_ejecucion` (`n_proyectos > 0` y `avance_costo_pct < 35`, `gapBonus = 15`), o `con_cartera` (`gapBonus = 0`).
3. **Puntaje de Prioridad Territorial (`tab-panorama.js`, `priorityScore`)**:
   - `score = waterScore + gapScore`, donde:
     - `waterScore = severidad * 20 + (nodos_en_alerta / nodos_total) * 35`
     - `gapScore = 35` si `total_proyectos == 0`, o `(50 - avance_costo_pct) * 0.7` si `avance_costo_pct < 50` (en otro caso `0`).

### 4.3 Agregación Multinivel (`nacional`, `macro`, `region`, `n1`, `n1_5`)

El endpoint unificado `olmoearth_kpis` (`apps/api/olmoearth.py`) normaliza las rutas mediante `KPI_LEVEL_ALIASES` (`apps/api/olmoearth_common.py`):

| Nivel canónico | Aliases aceptados | Origen de inversiones y regla de deduplicación |
| :--- | :--- | :--- |
| **`nacional`** | `nacional`, `pais` | Consolida todos los nodos `N1` y la totalidad de `core_investmentproject`, deduplicando cada CUI para que una obra multinodo se sume una sola vez en el total nacional. |
| **`macro`** | `macro`, `macros`, `t2-macro` | Agrupa los departamentos según `MACRO_BY_DEPARTMENT` (`NORTE`, `CENTRO`, `SUR`, `ORIENTE`, `LIMA`) y sus prefijos `T2_UNIT_PREFIXES`. Deduplica CUI por macroregión. |
| **`region`** | `region`, `regiones`, `departamento`, `t2-region` | Resuelve departamentos y aliases especiales (`CALLAO -> LIMA_METROPOLITANA_CALLAO / LIMA_METROPOLITANA`; `LIMA_PROVINCIAS -> LIMA_REGION_NORTE / LIMA_REGION_SUR`). Deduplica CUI en la región. |
| **`n1`** | `n1`, `t2-n1` | Unidad canónica T2 (`SAFE_N1`). Combina asignaciones de `inversiones_nodo.json` con vínculos PostGIS (`ProjectCentroPoblado` y `ProjectLinkV3` niveles `A`/`B` vía `T2CcppAssignment`). |
| **`n1_5`** | `n1_5`, `n1.5`, `t2-n1_5`, `t2-n15` | Subzona auditable (`SAFE_N1_5`). **Regla de auditabilidad**: solo agrega proyectos con linaje explícito `N2 → N1.5` (`_n2_by_n1_5()`) o asignados directamente vía `T2CcppAssignment.n1_5_id`; nunca infiere proyectos asignados únicamente a un `N1` padre. |

En todos los niveles, cuando un mismo CUI aparece por múltiples vías dentro del mismo ámbito, `_deduplicate_investment_entries` conserva una única entrada priorizando la evidencia espacial más precisa: `coordenada (0) < ccpp (1) < distrito (2)` (complementada en PostGIS por `v3` y `ccpp`).
