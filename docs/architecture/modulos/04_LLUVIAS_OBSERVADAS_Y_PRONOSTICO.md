# Módulo 04: Lluvias Observadas y Pronóstico Territorial (`v3.2`)

> [!NOTE]
> **Alcance y reproducibilidad:** Este documento describe de forma autocontenida el subsistema climático de la plataforma SUNASS (`v3.2`), cubriendo la lectura no técnica, la metodología de lluvias observadas, el pronóstico territorial multiescala, la visualización interactiva en mapa y pestaña ejecutiva, y el motor de cálculo zonal directo por nivel sobre los **6 niveles T2** (`t2-nacional` `PERU`, `t2-macro`, `t2-region`, `t2-n1`, `t2-n1_5`, `t2-n2`).

```mermaid
flowchart LR
    subgraph Obs["1. Lluvia Observada (TerritorialRainfallDaily)"]
        CPC["NOAA PSL / CPC 0.5°<br/>OPeNDAP .ascii (1979–hoy)"]
        NPZ["Pila .npz<br/>(fechas base + observada)"]
        MON["rainfall_monitor.py<br/>monitor_hierarchy (direct_level)<br/>Ventanas 1/7/15/30d + ±7d + SPI"]
        CPC --> NPZ --> MON
    end

    subgraph Zonal["2. Motor Zonal Directo por Nivel (rainfall_zonal.py)"]
        OV["build_overlaps por nivel<br/>Intersección geometría(nivel) ∩ celda (km²)"]
        HIER["compute_direct_levels<br/>t2-nacional .. t2-n2 (6 niveles)<br/>min_valid_area_pct = 50%"]
        VER["verify_rows / verify_stored<br/>Validación en memoria y PostgreSQL"]
        OV --> HIER --> VER
    end

    subgraph Fcst["3. Pronóstico Territorial (TerritorialRainfallForecast)"]
        ECMWF["ECMWF IFS 0.25° (primaria)<br/>.index + HTTP Range (PERU_BBOX)"]
        GFS["NOAA GFS 0.25° (respaldo)<br/>.idx + HTTP Range (PERU_BBOX)"]
        FC["rainfall_forecast.py<br/>compute_forecast_hierarchy (+1/+3/+7/+15d)<br/>Baseline CPC × horizon_days · mixed_product = True"]
        ECMWF --> FC
        GFS --> FC
    end

    subgraph API["4. API y Visualización"]
        END["apps/api/rainfall.py<br/>RAIN_LEVELS (incl. t2-nacional)<br/>aggregation_mode / source_method: direct_level"]
        UI["Frontend Dual<br/>3. Lluvias + Ficha 360° + Alerta combinada"]
        END --> UI
    end

    MON --> Zonal
    FC --> Zonal
    Zonal --> END
```

---

## 1. Guía para Lectores No Técnicos

### 1.1 Lluvia observada vs. pronóstico

El subsistema climático separa estrictamente dos tipos de información que responden a preguntas distintas y se almacenan en tablas independientes para no mezclar mediciones reales con estimaciones futuras:

| Dimensión | Lluvia Observada ("lo que ya pasó") | Pronóstico Territorial ("lo que puede pasar") |
| :--- | :--- | :--- |
| **Qué mide** | Precipitación acumulada real registrada hasta la última fecha disponible (con ~1 día de latencia en tiempo casi real). | Precipitación acumulada esperada hacia adelante a partir de la última corrida atmosférica (`00Z` o `12Z`). |
| **Horizontes / Ventanas** | Ventanas hacia atrás: **último 1 día**, **7 días**, **15 días** y **30 días**. | Horizontes hacia adelante: **+1 día**, **+3 días**, **+7 días** y **+15 días**. |
| **Fuente principal** | Análisis global de pluviómetros **NOAA CPC (`0.5°`)** desde 1979. | Modelo global **ECMWF IFS (`0.25°`)**, con respaldo automático **NOAA GFS (`0.25°`)**. |
| **Tabla en base de datos** | `TerritorialRainfallDaily` | `TerritorialRainfallForecast` |

### 1.2 Cómo se compara contra un "año normal" (climatología)

Decir que llovió `40 mm` en una semana no indica por sí solo si es mucho o poco: en la selva amazónica puede ser una semana seca, mientras que en la costa desértica puede ser un evento extremo. Por ello, cada territorio se compara contra su **propia historia normal (climatología)** para la misma época del año:

1. Para una fecha dada (por ejemplo, el `14 de noviembre`), el sistema busca qué ocurrió en **todos los años históricos disponibles** (excluyendo el año actual) alrededor de esa misma fecha, usando un margen de **`±7 días`** (es decir, una ventana de 15 fechas posibles por año histórico).
2. Con todas esas muestras históricas se calcula la **línea base climatológica (`baseline`)**, que representa cuánta lluvia suele caer normalmente en ese territorio y en esa época del año.
3. Al comparar lo observado (o pronosticado) contra esa línea base se obtienen indicadores intuitivos:
   - **Anomalía en mm (`anomaly`)**: cuántos milímetros llovió por encima (`+`) o por debajo (`-`) de lo normal.
   - **Variación porcentual (`anomaly_pct`)**: qué porcentaje por encima o por debajo de lo normal representa esa diferencia.
   - **Razón (`ratio`)**: cuántas veces lo normal llovió (`1.0x` = normal, `2.0x` = el doble de lo normal, `0.5x` = la mitad).
   - **Clasificación de severidad**: etiqueta legible (`normal`, `humedo`, `lluvia_intensa`, `lluvia_extrema`, `sequia_moderada`, `sequia_severa`, `sequia_extrema` o `estacion_seca`).

> [!IMPORTANT]
> **Comparabilidad cruzada (`mixed_product=True`):** En la lluvia observada se compara un producto consigo mismo (CPC actual vs. CPC histórico). En el pronóstico, la lluvia esperada proviene de un modelo meteorológico (`ECMWF` o `GFS`) mientras que la referencia histórica proviene de `CPC`. El sistema marca explícitamente esa comparación cruzada con `mixed_product = True` y muestra en la interfaz el aviso **"Referencia climatológica cruzada vs. CPC"**.

### 1.3 Qué significa una "Alerta combinada" y alertas orientadas a futuro (`v3.1.0-stable`)

En `v3.1.0-stable`, la pestaña ejecutiva **3. Lluvias** ([tab-lluvias.js](../../../frontend/js/executive/tabs/tab-lluvias.js)) opera desacoplada de la cartera de inversiones y prioriza **alertas orientadas a futuro** (`+1d` a `+15d`):

- **Alerta de pronóstico (`forecastAlertInfo`):** en [executive-context.js](../../../frontend/js/executive/executive-context.js#L103-L139) y [tab-lluvias.js](../../../frontend/js/executive/tabs/tab-lluvias.js#L448-L480), un nodo entra en alerta cuando cualquiera de sus horizontes futuros (`+1d`, `+3d`, `+7d`, `+15d`) presenta una clasificación severa (`lluvia_extrema`, `lluvia_intensa`, `sequia_extrema`, `sequia_severa`, `sequia_moderada`) o una razón esperada `ratio >= 1.5`. Si el pronóstico no está disponible, hace *fallback* a `severidad > 0` observada.
- **Alerta combinada (`isCombinedAlert` en [tab-lluvias.js](../../../frontend/js/executive/tabs/tab-lluvias.js#L135-L153)):** un territorio recibe la etiqueta **Alerta combinada** cuando coinciden dos condiciones simultáneas:
  1. **Situación observada anómala:** el nodo ya presenta una alerta o estado anómalo activo en las ventanas observadas recientes (`obsSeveridad > 0` o estado observado distinto de `normal`, `estacion_seca`, `sin_dato` y `no_calculable`).
  2. **Pronóstico de lluvia alta:** al menos uno de los horizontes futuros (`+1d`, `+3d`, `+7d` o `+15d`) proyecta `lluvia_intensa`, `lluvia_extrema`, o una razón esperada `ratio >= 1.5` (al menos 50 % más lluvia que su referencia climatológica).

En términos operativos, una **Alerta combinada** señala territorios cuyo suelo o infraestructura ya vienen presionados por una anomalía reciente y, además, recibirán lluvias significativamente superiores a lo normal en los próximos días.

---

## 2. Metodología de Lluvias Observadas

### 2.1 Fuentes soportadas y reglas de comparabilidad

El catálogo de fuentes soportadas y sus reglas de comparabilidad se definen en [rainfall_sources.py](../../../backend/apps/catalog/rainfall_sources.py#L14-L58):

| Identificador (`family`) | Etiqueta / Producto canónico | Descripción | Soporte baseline mismo producto |
| :--- | :--- | :--- | :--- |
| `cpc` | `CPC-global-unified-gauge-daily` | NOAA CPC Global Unified Gauge-Based Precipitation (`0.5°`, diario, 1979–hoy). **Fuente operativa principal en `v3.0.0-stable`.** | Sí (`True`) |
| `chirps` | `CHIRPS-v3.0-daily-sat` | CHIRPS v3.0 diario (UCSB CHC, distribución diaria IMERG Late V07). | Sí (`True`) |
| `pisco` | `PISCO-SENAMHI` / `PISCOp-v3.0` | Base grillada nacional interpolada de SENAMHI. | Sí (`True`) |
| `senamhi_wcs` | `SENAMHI-WCS-monitoreo-precipitacion` | Servicio WCS de monitoreo operativo de SENAMHI. | Sí (`True`) |
| `imerg` | `GPM-IMERG-Late/Final` | NASA GPM IMERG satelital. | Sí (`True`) |

**Regla de comparabilidad (`is_mixed_product`):**
Dos productos se consideran comparables sin mezcla (`mixed_product = False`) únicamente si coinciden exactamente en cadena de producto (`observed_product.strip() == baseline_product.strip()`) **y** pertenecen a la misma familia (`observed.family == baseline.family`). Por ejemplo, una observación operativa de `SENAMHI WCS` no se compara silenciosamente contra una climatología `PISCO`; si ocurre, el sistema exige marcar `mixed_product = True` y retener el KPI relativo (`anomaly_pct = None`, `ratio = None`, `quality = "MIXED_PRODUCT_NO_CALIBRATION"`, `classification = "no_comparable"`).

### 2.2 Descarga CPC vía OPeNDAP (`fetch_cpc_rainfall`)

El comando [fetch_cpc_rainfall.py](../../../backend/apps/catalog/management/commands/fetch_cpc_rainfall.py#L23-L120) construye una pila diaria comprimida (`.npz`) recortada a Perú sin descargar archivos NetCDF globales completos:

1. **Endpoint OPeNDAP (DAP2):**
   ```
   https://psl.noaa.gov/thredds/dodsC/Datasets/cpc_global_precip/precip.{year}.nc.ascii?precip[d0:d1][r0:r1][c0:c1]
   ```
2. **Grilla origen y dominio de recorte:**
   - Resolución: `STEP = 0.5°`, centro de primera celda norte `LAT0 = 89.75`, longitud `0..360` con `LON0 = 0.25`.
   - `DEFAULT_BBOX = (-82.0, -19.1, -67.5, 2.1)` (`lon_min, lat_min, lon_max, lat_max`).
   - Conversión a índices de grilla (`grid_indices`):
     $$c_0 = \left\lfloor \frac{(\text{lon}_0 \bmod 360) - (\text{LON}_0 - \Delta/2)}{\Delta} \right\rfloor, \quad c_1 = \left\lceil \frac{(\text{lon}_1 \bmod 360) - (\text{LON}_0 - \Delta/2)}{\Delta} \right\rceil - 1$$
     $$r_0 = \left\lfloor \frac{(\text{LAT}_0 + \Delta/2) - \text{lat}_1}{\Delta} \right\rfloor, \quad r_1 = \left\lceil \frac{(\text{LAT}_0 + \Delta/2) - \text{lat}_0}{\Delta} \right\rceil - 1$$
3. **Selección temporal por año:**
   - Para cada año base $y \in [\text{first\_year}, \text{last\_year}]$ (por defecto `first_year = 1979`, `last_year < observed.year`): se calcula el ancla `anchor_for(y, observed)` y se solicitan los días en `[anchor - before, anchor + after]` (por defecto `before = 36`, `after = 7`), filtrados al propio año $y$.
   - Para el año observado: se solicitan los días desde `observed - max(before - after, 0)` hasta `observed` (es decir, 30 días hacia atrás por defecto para cubrir acumulados de hasta `30d`).
4. **Limpieza y faltantes:**
   - El valor de relleno de NOAA (`FILL = -9.96921e36`, verificado como `arr < -1e30` o no finito) se convierte estrictamente en **`NaN`**, nunca en `0`.
   - Reintentos con *backoff* exponencial (`retries = 5`, espera inicial `5s`, tope `120s`, `timeout = 180s`).
5. **Formato de salida (`.npz`):**
   - `data` (`float32`, forma `(T, H, W)`), `dates` (ISO `YYYY-MM-DD`), `kind` (`"cpc-rt"`), `urls`, `transform` (`[0.5, 0.0, west, 0.0, -0.5, north]`), `observed`, `product = "CPC-global-unified-gauge-daily"`, `sha256_data` (hash SHA-256 sobre el arreglo contiguo `data`).

### 2.3 Ventanas móviles y línea base climatológica (`±7` días)

Implementado en [rainfall_monitor.py](../../../backend/apps/catalog/rainfall_monitor.py#L39-L171) y ejecutado por [monitor_t2_rainfall.py](../../../backend/apps/catalog/management/commands/monitor_t2_rainfall.py#L100-L161):

- **Ventanas móviles (`WINDOWS`):** $k \in \{1, 7, 15, 30\}$ días, mapeadas a los códigos `index_code`:
  - `1` → `rainfall`
  - `7` → `rainfall_acc07d`
  - `15` → `rainfall_acc15d`
  - `30` → `rainfall_acc30d`
- **Valor observado de celda para ventana $k$ (`window_samples`):**
  $$V_k(c, t) = \sum_{j=0}^{k-1} P(c, t - j)$$
  Si **cualquier** día dentro de los $k$ días de la ventana es `NaN` o falta en la pila, la suma de la celda para esa ventana es `NaN` (no se asume cero).
- **Muestra climatológica (`±7` días):**
  - El año observado queda **excluido** de la muestra histórica.
  - Para cada año base $y$, se fija el ancla `anchor_for(y, observed)` aplicando la regla de año bisiesto **`29-feb → 28-feb`**.
  - Se evalúan los desfases $d \in [-7, +7]$ (`HALF_WINDOW_DAYS = 7`), generando hasta $S_{\text{esp}} = N_{\text{años}} \times 15$ muestras históricas de acumulados de $k$ días por celda.
  - **Ceros históricos:** los días sin lluvia (`0.0 mm`) se conservan íntegramente en la distribución.
- **Agregación areal por muestra (`areal_series`, `node_series`, `monitor_hierarchy`):**
  - En `v3.2`, cuando `monitor_hierarchy` recibe `overlaps_by_level` (`dict[str, Overlaps]`), cada nivel (`n2`, `n1_5`, `n1`, `region`, `macro`, `nacional`) calcula su propia serie areal ponderada directamente contra su geometría (`areal_series` + `node_series`), manteniendo el rollup desde `n2` únicamente como respaldo heredado cuando se pasa un único `Overlaps`.
  - Si en una muestra $s$ el área válida del nodo es menor a `min_valid_area_pct` (`50.0%`), esa muestra se marca como `NaN` para ese nodo.
  - **Requisito mínimo de muestras:** se exige que el número de muestras válidas cumpla $n_{\text{valid}} \ge \max(1, \lfloor 0.5 \cdot S_{\text{esp}} \rfloor)$ (`MIN_SAMPLE_FRACTION = 0.5`).
  - **Baseline (`monitor_hierarchy`):** media aritmética (`np.nanmean`) de las muestras válidas de la serie areal directa del nodo (almacenada con `baseline_statistic = "mean"`, `baseline_window_days = 7`).

### 2.4 Fórmulas exactas de índices y SPI empírico

Para cada nodo y ventana $k$, sea $v$ el valor acumulado (`value_mm`) y $b$ la línea base (`baseline`), con umbral de base baja $\tau_{\text{low}} = 0.1 \times k\text{ mm}$ (`LOW_BASELINE_MM_DAY = 0.1`):

1. **Anomalía absoluta (`anomaly`, en mm):**
   $$\text{anomaly} = v - b$$
2. **Variación porcentual (`anomaly_pct`, en %):**
   $$\text{anomaly\_pct} = \begin{cases} \text{NULL} & \text{si } b \le 0.1 \cdot k \\ 100 \cdot \dfrac{v - b}{b} & \text{si } b > 0.1 \cdot k \end{cases}$$
3. **Razón (`ratio`):**
   $$\text{ratio} = \begin{cases} \text{NULL} & \text{si } b \le 0.1 \cdot k \\ \dfrac{v}{b} & \text{si } b > 0.1 \cdot k \end{cases}$$
4. **Percentil de rango medio (`percentile`, en $[0, 100]$):**
   Sean $L = \#\{x_s < v\}$ y $E = \#\{x_s = v\}$ sobre las $n_{\text{valid}}$ muestras históricas válidas $x_s$ (incluyendo ceros):
   $$\text{percentile} = 100 \cdot \frac{L + \frac{E}{2}}{n_{\text{valid}}}$$
5. **SPI empírico (`zscore`):**
   No ajusta distribución Gamma (evitando inestabilidades por asimetría extrema o exceso de ceros). Se acota la probabilidad $p = \text{percentile} / 100$ al rango resoluble por el tamaño muestral $[0.5 / n_{\text{valid}},\, 1 - 0.5 / n_{\text{valid}}]$, se aplica la inversa de la normal estándar $\Phi^{-1}(p)$ mediante la aproximación racional de **Acklam** (`norm_ppf`, error relativo $< 1.2 \times 10^{-9}$) y se recorta a `[-3.5, +3.5]` (`SPI_CLIP = 3.5`):
   $$\text{zscore} = \operatorname{clip}\!\left(\Phi^{-1}\!\left(\operatorname{clip}\!\left(\frac{\text{percentile}}{100},\; \frac{0.5}{n_{\text{valid}}},\; 1 - \frac{0.5}{n_{\text{valid}}}\right)\right),\; -3.5,\; +3.5\right)$$

### 2.5 Tabla de clasificación de severidad

La función `classify(value, baseline, zscore, k)` en [rainfall_monitor.py](../../../backend/apps/catalog/rainfall_monitor.py#L174-L202) evalúa en orden estricto las siguientes reglas (basadas en McKee et al. 1993 con pisos físicos para evitar falsas alarmas por milímetros residuales):

Constantes por día:
- `RAIN_FLOOR_MM_DAY = 1.0` → piso de lluvia: $1.0 \times k\text{ mm}$
- `DRY_EXPECTED_MM_DAY = 0.5` → piso climatológico para sequía: $0.5 \times k\text{ mm}$

| Clasificación (`classification`) | Condición exacta | Severidad (`SEVERITY`) | Significado operativo |
| :--- | :--- | :---: | :--- |
| `sin_dato` | `value is None` | `0` | Cobertura `< 50%` o sin celdas válidas. |
| `no_calculable` | `baseline is None` o `zscore is None` / no finito | `0` | Insuficientes muestras históricas válidas (`< 50%` de esperadas). |
| `lluvia_extrema` | `zscore >= 2.0` **y** `value >= 1.0 * k` | `3` | Exceso extremo estadístico con volumen físico relevante. |
| `lluvia_intensa` | `1.5 <= zscore < 2.0` **y** `value >= 1.0 * k` | `2` | Exceso severo estadístico con volumen físico relevante. |
| `humedo` | `zscore >= 1.0` (y no cumple lluvia intensa/extrema) | `0` | Condición más húmeda que lo normal (o lluvia `< 1.0 * k`). |
| `estacion_seca` | `zscore < 1.0` (o `<= -1.0`) **y** `baseline < 0.5 * k` | `0` | Periodo climatológicamente seco: la ausencia de lluvia es normal. |
| `sequia_extrema` | `zscore <= -2.0` **y** `baseline >= 0.5 * k` | `3` | Déficit extremo respecto a una climatología lluviosa. |
| `sequia_severa` | `-2.0 < zscore <= -1.5` **y** `baseline >= 0.5 * k` | `2` | Déficit severo respecto a una climatología lluviosa. |
| `sequia_moderada` | `-1.5 < zscore <= -1.0` **y** `baseline >= 0.5 * k` | `1` | Déficit moderado respecto a una climatología lluviosa. |
| `normal` | `-1.0 < zscore < 1.0` **y** `baseline >= 0.5 * k` | `0` | Comportamiento dentro del rango histórico normal. |

**Estado resumen por nodo (`alert_state`):**
Para el tablero de monitoreo (`/metrics/rainfall/monitor/`), el estado agregado del nodo se evalúa únicamente sobre las ventanas de alerta `ALERT_WINDOWS = (7, 15, 30)` (la ventana `1d` se muestra como referencia, pero no dispara alerta por sí sola):
1. Si alguna ventana en `{7, 15, 30}` es `lluvia_extrema` o `lluvia_intensa`, prevalece lluvia (`lluvia_extrema` sobre `lluvia_intensa`).
2. En caso contrario, si alguna ventana está en sequía, prevalece la más severa (`sequia_extrema` > `sequia_severa` > `sequia_moderada`).
3. Si todas son `sin_dato`, devuelve `sin_dato`; de lo contrario, `normal`.

---

## 3. Metodología de Pronóstico Territorial (`v3.0.0-stable`)

### 3.1 Comparación con la metodología de SENAMHI Perú

Tal como documenta `PRONOSTICO_LLUVIAS_V3.md`, la cadena operativa de SENAMHI se estructura en tres horizontes:

1. **Corto y mediano plazo (1–10+ días):** modelos regionales de mesoescala **WRF** (*Weather Research and Forecasting*) y **ETA**, inicializados con condiciones de borde del modelo global **NOAA GFS**.
2. **Hidrológico / caudales:** sistema **SONICS** (*Sistema de Observación y Pronóstico de Caudales*), que acopla modelación hidrológica distribuida con precipitación observada y pronosticada.
3. **Estacional (subestacional / trimestral):** ensamble multimodelo **NMME** (*North American Multi-Model Ensemble*) calibrado estadísticamente mediante **CPT** (*Climate Predictability Tool*) sobre la grilla nacional **PISCOp**.

Para la capa territorial nacional de SUNASS (`50,262` polígonos N2), la señal sinóptica de corto y mediano plazo (`+1d` a `+15d`) es directamente reproducible a partir de salidas globales abiertas en formato **GRIB2** con archivos índice:

| Fuente | Repositorio / Endpoint | Resolución | Horizonte | Licencia | Rol en `v3.0.0-stable` |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **ECMWF IFS Open Data** | `data.ecmwf.int` | `0.25°` (~27 km) | Hasta `+15d` (`360h`) | `CC BY 4.0` | **Fuente primaria** (`ECMWF-IFS-0.25`, parámetro `tp`). |
| **NOAA GFS** | `noaa-gfs-bdp-pds` (AWS S3) | `0.25°` (~27 km) | Hasta `+16d` | Dominio público | **Fuente secundaria / respaldo automático** (`NOAA-GFS-0.25`, parámetro `APCP:surface`). |

### 3.2 Ingesta selectiva GRIB2 vía `.index`/`.idx` + HTTP `Range`

Implementado en [rainfall_forecast.py](../../../backend/apps/catalog/rainfall_forecast.py#L152-L330), el sistema evita descargar archivos GRIB2 globales completos (cientos de MB por paso) leyendo únicamente el mensaje de precipitación acumulada:

1. **Búsqueda de corrida disponible (`_candidate_runs`):**
   Se intenta en orden: `(hoy_UTC, "00")`, `(ayer_UTC, "12")`, `(ayer_UTC, "00")`. En modo `source="auto"`, intenta primero `ECMWF` y si falla todas las corridas candidatas hace *fallback* a `NOAA GFS`.
2. **ECMWF IFS `0.25°` (`fetch_ecmwf_tp_step`):**
   - URL base: `https://data.ecmwf.int/forecasts/{YYYYMMDD}/{HH}z/ifs/0p25/oper/{YYYYMMDD}{HH}0000-{step_h}h-oper-fc`
   - Descarga `{stem}.index` (JSON por líneas), localiza la entrada con `row["param"] == "tp"` y extrae `_offset` y `_length`.
   - Descarga `{stem}.grib2` con cabecera `Range: bytes={offset}-{offset + length - 1}`.
   - Convierte unidades de metros a milímetros mediante **`scale_to_mm = 1000.0`**.
3. **NOAA GFS `0.25°` (`_fetch_gfs_apcp_message`):**
   - URL base: `https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{YYYYMMDD}/{HH}/atmos/gfs.t{HH}z.pgrb2.0p25.f{fhr:03d}`
   - Descarga `{stem}.idx` (texto separado por `:`), filtra líneas con `:APCP:surface:`, prioriza el acumulado desde el inicio de la corrida (`:0-`), calcula `start_byte` y `end_byte` (byte inicial de la línea siguiente menos 1) y realiza `GET` con `Range`.
   - Las unidades ya están en $\text{kg/m}^2 \equiv \text{mm}$, por lo que usa **`scale_to_mm = 1.0`**.
4. **Recorte espacial con `rasterio` (driver GDAL `GRIB`):**
   - `read_peru_window_mm` abre el mensaje GRIB2 temporal con `rasterio.open`, calcula la ventana sobre `PERU_BBOX = (-82.5, -19.5, -67.5, 1.5)` usando `from_bounds(*PERU_BBOX, transform=ds.transform)` redondeado a celdas enteras, reemplaza `nodata` por `NaN` y recorta valores negativos espurios con `np.maximum(arr * scale_to_mm, 0.0)`.
   - Cero dependencias nuevas: utiliza `rasterio` con GDAL `GRIB` nativo en el contenedor `water-monitor-app-1`.

### 3.3 Horizontes, escalado de baseline, `mixed_product=True` y sincronización

1. **Horizontes soportados (`HORIZONS_DAYS = (1, 3, 7, 15)`):**
   - `+1d` (`24h`) → `rainfall_fcst01d`
   - `+3d` (`72h`) → `rainfall_fcst03d`
   - `+7d` (`168h`) → `rainfall_fcst07d`
   - `+15d` (`360h`) → `rainfall_fcst15d`
   Cada horizonte representa el **acumulado total** desde el inicio de la corrida hasta `issue_date + timedelta(days=horizon_days)`.
2. **Escalado de baseline CPC (`compute_forecast_hierarchy`):**
   - Se consulta en `TerritorialRainfallDaily` la baseline diaria observada más reciente (`index_code="rainfall"`, preferentemente `product__startswith="CPC"`) **para cada uno de los 6 niveles directos** (`t2-nacional`..`t2-n2`).
   - Se escala al horizonte multiplicando por `horizon_days`:
     $$\text{baseline}_{+\text{h}} = \text{baseline}_{\text{1d, CPC}} \times h$$
   - El umbral de base baja también se escala: $\tau_{\text{low}, h} = 0.1 \times h\text{ mm}$.
   - Cada fila marca explícitamente **`mixed_product = True`** y registra `baseline_product` (p. ej. `CPC-global-unified-gauge-daily`).
3. **Clasificación de pronóstico (`classify_forecast`):**
   Al no disponer de serie histórica de reforecasts por modelo numérico, el pronóstico clasifica usando `anomaly_pct` y pisos escalados (`rain_floor = 1.0 * h`, `dry_expected = 0.5 * h`, `low_base = 0.1 * h`):
   - `baseline <= low_base`: `"base_baja"` si `value_mm >= rain_floor`, si no `"estacion_seca"`.
   - `anomaly_pct >= 100%` y `value_mm >= rain_floor` → `"lluvia_extrema"`.
   - `anomaly_pct >= 50%` y `value_mm >= rain_floor` → `"lluvia_intensa"`.
   - `anomaly_pct > 20%` → `"humedo"`.
   - `anomaly_pct <= -75%` → `"sequia_extrema"` (o `"estacion_seca"` si `baseline < dry_expected`).
   - `anomaly_pct <= -50%` → `"sequia_severa"` (o `"estacion_seca"` si `baseline < dry_expected`).
   - `anomaly_pct < -20%` → `"sequia_moderada"` (o `"estacion_seca"` si `baseline < dry_expected`).
   - En otro caso → `"normal"` (o `"estacion_seca"` si `baseline < dry_expected`).
4. **Comando operativo (`sync_t2_rainfall_forecast`):**
   Implementado en [sync_t2_rainfall_forecast.py](../../../backend/apps/catalog/management/commands/sync_t2_rainfall_forecast.py#L122-L279):
   ```bash
   python manage.py sync_t2_rainfall_forecast --source auto --horizons 1,3,7,15
   ```
   - Opciones: `--version` (por defecto la versión T2 activa), `--source {auto,ecmwf,gfs}`, `--horizons` (subconjunto de `1,3,7,15`), `--min-valid-area-pct` (default `50.0`), `--dry-run`.
   - Registra trazabilidad en `SourceAsset`, realiza *upsert* idempotente en `TerritorialRainfallForecast` sobre la clave única `(level, node_id, issue_date, issue_cycle, horizon_days, model_name, geometry_version)` y ejecuta `verify_forecast_stored` tras persistir.
   - **Corrida productiva vigente (`v3.2`):** CPC `2026-11-14` (`SourceAsset 17`) + ECMWF-IFS-0.25 `2026-11-17 00Z` (`SourceAsset 19`), con **`204,264` filas** sincronizadas sobre los **`6` niveles directos** (`t2-nacional`, `t2-macro`, `t2-region`, `t2-n1`, `t2-n1_5`, `t2-n2`).

---

## 4. Cálculo Zonal Directo por Nivel (`rainfall_zonal.py`, `v3.2`)

El módulo [rainfall_zonal.py](../../../backend/apps/catalog/rainfall_zonal.py#L1-L368) es puro (`numpy` + `shapely`, sin dependencia de Django ni PostGIS) y constituye la regla única tanto para lluvia observada (`assign_t2_rainfall`, `monitor_t2_rainfall`) como para pronóstico (`sync_t2_rainfall_forecast`).

### 4.1 Intersección areal grilla-polígono por nivel (`build_overlaps` + `compute_direct_levels`)

1. Se parte de las geometrías **originales sin simplificar** de cada nivel en `LEVEL_ORDER = ("n2", "n1_5", "n1", "region", "macro", "nacional")` (`EPSG:4326`; `t2-nacional` corresponde a `PERU`, `parent_node_id=None`, disuelto desde `macro`).
2. Para cada polígono $g$ con envolvente `(minx, miny, maxx, maxy)` se calcula el factor de conversión esférica equivalente a $\text{km}^2/\text{deg}^2$ usando su latitud media $\phi_g = (\text{miny} + \text{maxy})/2$:
   $$R = 6371.0088\text{ km}, \quad \text{factor}_g = \left(\frac{\pi}{180}\right)^2 R^2 \cos(\phi_g)$$
   El área total del nodo es $\text{total\_km2}[g] = \text{area\_deg2}(g) \cdot \text{factor}_g$.
3. Se identifican las celdas `(r, c)` del raster que intersectan la envolvente del polígono, se construyen sus cajas `shapely.box(...)` y se calcula el área exacta de intersección $\text{geom}_g \cap \text{box}_{r,c}$.
4. Se descartan intersecciones menores a `MIN_PIECE_FRACTION = 1e-9` del área de la celda (ruido numérico) y se almacena la tabla dispersa `Overlaps(node, cell, area_km2, total_km2, n_nodes)` **por cada nivel**.
5. El valor areal de cualquier nodo (en `n2`, `n1_5`, `n1`, `region`, `macro` o `nacional`) es la **media ponderada por área** de las celdas con dato finito (no `NaN`) que intersectan su propia geometría (`compute_direct_levels`):
   $$v_g = \frac{\sum_{c \in \text{válidas}} a_{g,c} \cdot v_c}{\sum_{c \in \text{válidas}} a_{g,c}}$$

### 4.2 Umbral de cobertura `valid_area_pct` y estados de calidad (`gate`)

En cada nivel, `gate(acc, min_valid_area_pct)` verifica si el área con dato `a_val` cumple el umbral mínimo (por defecto `50.0%`, con tolerancia numérica `1 - 1e-12`):

$$\text{publicado} \iff (a_{\text{val}} > 0) \;\land\; \left(a_{\text{val}} \ge \text{area} \cdot \frac{\text{min\_valid\_area\_pct}}{100} \cdot (1 - 10^{-12})\right)$$

- Si **no se publica**: sus acumuladores (`a_val`, `s_val`, `a_base`, `s_base`, `n_cells`) se anulan a `0.0` para que **no aporte al nivel padre**, `value_mm = None`, `valid_area_pct = 0.0`, `classification = "sin_dato"` y `missing_reason` toma:
  - `"FUERA_DE_COBERTURA"` si `a_val <= 0`.
  - `"MUESTRA_INSUFICIENTE"` si `0 < a_val < umbral`.
- Si **se publica** pero `a_base < a_val * (1 - 1e-9)` (la baseline cubre solo una fracción del área con dato observado), `quality` se marca como `"BASELINE_PARCIAL"`.

### 4.3 Cálculo directo por nivel (`N2`, `N1.5`, `N1`, `Región`, `Macro`, `Nacional`)

Siguiendo `LEVEL_ORDER = ("n2", "n1_5", "n1", "region", "macro", "nacional")`:

1. **Cálculo directo por nivel (`compute_direct_levels` / `monitor_hierarchy` / `compute_forecast_hierarchy`):** En `v3.2`, los comandos `assign_t2_rainfall`, `monitor_t2_rainfall` y `sync_t2_rainfall_forecast` pasan un diccionario `overlaps_by_level` con las intersecciones directas de cada nivel contra la grilla. Así, cada nivel (`t2-nacional` `PERU` disuelto desde `macro`, `t2-macro`, `t2-region`, `t2-n1`, `t2-n1_5`, `t2-n2`) acumula sus propios `a_val`, `s_val`, `a_base`, `s_base` y `n_cells` directamente sobre su geometría, sin promediar hacia arriba desde `n2`. (Si se invoca `compute_hierarchy` o `monitor_hierarchy` con un único `Overlaps` de `n2`, se conserva `aggregate_up` como compatibilidad heredada).
2. **Recálculo de índices en cada nivel (`rows_for_level`):**
   - $v_g = s_{\text{val},g} / a_{\text{val},g}$ y $b_g = s_{\text{base},g} / a_{\text{base},g}$ (si $a_{\text{base},g} > 0$).
   - `anomaly`, `anomaly_pct` y `ratio` se calculan en cada nivel a partir de sus propios $v_g$ y $b_g$.
   - En `rainfall_monitor.py`, `percentile` y `zscore` (SPI) se calculan directamente en cada nivel sobre su propia serie histórica areal (`areal_series` + `node_series`).

### 4.4 Verificación de consistencia y contratos API (`apps/api/rainfall.py`)

La verificación posterior a la carga (`verify_stored` / `verify_forecast_stored`, y `verify_rows` en el modo rollup heredado) valida integridad de filas, cobertura y completitud en los 6 niveles persistidos en PostgreSQL.

#### Endpoints publicados (`apps/api/rainfall.py`)

Todos los endpoints leen exclusivamente filas preagregadas (nunca descargan rasters durante una petición web), soportan `RAIN_LEVELS = {"t2-nacional", "t2-macro", "t2-region", "t2-n1", "t2-n1_5", "t2-n2"}`, normalizan variantes de `node_id` regionales mediante `_normalize_node_id_variants` (p. ej. `LIMA METROPOLITANA - CALLAO` → `LIMA_METROPOLITANA`) y resuelven la versión activa mediante `active_geometry_version`:

| Endpoint | Propósito | Parámetros clave |
| :--- | :--- | :--- |
| `GET /api/olmoearth/metrics/rainfall/` | Serie diaria observada o acumulada (`TerritorialRainfallDailyBatch`). | `nivel` (`RAIN_LEVELS`), `fecha` / `desde`+`hasta` (soporta `latest`), `indice` (`rainfall`, `rainfall_acc07d`, `rainfall_acc15d`, `rainfall_acc30d`), `producto`, `ancestro`, `ids`. |
| `GET /api/olmoearth/metrics/rainfall/monitor/` | Estado de monitoreo `1/7/15/30d`, severidad, población censal, cruce de inversiones, `aggregation_mode: "direct_level"`, `source_method: "direct_level"` y metadata de pronóstico. | `nivel` (`RAIN_LEVELS`), `fecha` (`latest`), `estado` (`alerta`, `lluvia`, `sequia`, o clase exacta), `limite` (1–5000). |
| `GET /api/v1/olmoearth/metrics/rainfall/forecast/` | Pronóstico `+1/+3/+7/+15d` con `aggregation_mode: "direct_level"`, `source_method: "direct_level"` y `observed_recent` (`1d/7d/15d`) para el empalme **Observado → Pronóstico**. | `level` (`RAIN_LEVELS`), `horizon` (`1\|3\|7\|15`), `issue_date`, `model_name`, `parent_node_id`, `ancestor_node_id`, `ids`. |

---

## 5. Visualización Dual en Mapa y Lectura Ejecutiva (`v3.1.0-stable`)

### 5.1 Modo Pronóstico en el Mapa Interactivo (`layer-rainfall.js` y `olmoearth.js`)

En `v3.1.0-stable`, la capa de lluvia sobre nodos T2 (`t2-n1`, `t2-n1_5`, `t2-n2`) incorporó un selector de modo en `#rainfall-controls` ([layer-rainfall.js](../../../frontend/js/map/layers/layer-rainfall.js), [olmoearth.js](../../../frontend/js/olmoearth.js)):

- **Selector de modo (`#rainfall-mode`) y horizonte (`#rainfall-forecast-horizon`):** permite alternar entre `observed` (ventanas `1/7/15/30d`) y `forecast` (horizontes `+1/+3/+7/+15d`, por defecto `+7d`). Al activar `forecast`, se ocultan los controles observados (`[data-rainfall-observed-row]`), se muestran los de pronóstico (`[data-rainfall-forecast-row]`), se muestra `#rainfall-forecast-meta` (`modelo · issue_date · issue_cycle`) y se deshabilitan en `#rainfall-metric` las métricas exclusivas de observado (`zscore` y `percentile`).
- **Carga y empalme por nodo (`fetchForecastBatch`):** consulta `/api/v1/olmoearth/metrics/rainfall/forecast/` (para `t2-n2` exige `state.parentId` como `ancestro`) y proyecta `rowForForecastHorizon(item, horizonDays)`.
- **Leyenda dinámica (`legendFor`), tooltips (`featureTooltip`) y alertas en mapa (`forecastAlertsSummary` / `renderRainfallAlerts`):**
  - La leyenda cambia a `Pronóstico {métrica} · {nivel} · +{h} días` indicando `target_date`, `issue_date` + `issue_cycle`, `model_name`, `observed_cutoff_date`, `baseline_product` y la nota `referencia cruzada vs. CPC` cuando `mixed_product = True`.
  - El *tooltip* del polígono muestra `Pronóstico +{h} d: {clasificación} · {value_mm} mm · {ratio}x normal · {target_date}`.
  - La caja `#rainfall-alerts` muestra `Alertas pronosticadas (+{h}d)` filtrando nodos con `severity > 0` o `ratio >= 1.5`, ordenados por severidad y precipitación esperada.

### 5.2 Pestaña Ejecutiva `3. Lluvias` y Empalme con Ancla Histórica (`executive-context.js` y `tab-lluvias.js`)

- **Desacople de inversiones:** `3. Lluvias` ([tab-lluvias.js](../../../frontend/js/executive/tabs/tab-lluvias.js)) ya no consulta ni mezcla indicadores de inversión; los KPIs superiores `#executive-canonical-kpis` se ocultan fuera de `1. Panorama` y en `Panorama` los KPIs `Lluvia en alerta N1` / `N1.5` reflejan las alertas futuras `+1..+15d` (`scopedRainfallSummary`).
- **Corrección Lambayeque / 11 regiones (eliminación de `&estado=alerta`):** tanto `renderCanonicalKpis` ([executive-context.js](../../../frontend/js/executive/executive-context.js#L266-L270)) como `tab-lluvias.js` ([líneas 723–730](../../../frontend/js/executive/tabs/tab-lluvias.js#L723-L730)) consultan `/metrics/rainfall/monitor/` **sin** `&estado=alerta`. En departamentos con `0` alertas observadas pero alertas activas en pronóstico (p. ej. Lambayeque), filtrar por `&estado=alerta` devolvía listas vacías, degradando a `Sin dato` los KPIs de contexto (`Máximo acumulado 30d`, `Pico de intensidad (SPI)`). Ahora se conserva todo el contexto observado mientras `buildAlertNodes` selecciona los nodos en alerta futura.
- **Ancla de normal histórica CPC y *fallback* `t2-n1` en el empalme:** en `renderForecastSpliceCard` ([tab-lluvias.js](../../../frontend/js/executive/tabs/tab-lluvias.js#L330-L382)), cada barra observada (`-15d/-7d/-1d`) y pronosticada (`+1d/+3d/+7d/+15d`) incluye detrás una barra tenue de referencia climatológica CPC (`rect.exec-fcst-bar-normal` con tope `line.exec-fcst-normal-cap` y leyenda `.exec-forecast-legend .is-normal`). Además, si el nivel seleccionado es `t2-n1_5` y no tiene ítems propios en el ámbito, el empalme hace *fallback* a `t2-n1` para evitar mostrar `Sin pronóstico publicado`.
- **Verificación QA automatizada:** cubierto en vivo por [test_qa_13_rainfall_forecast.spec.js](../../../tests/e2e/test_qa_13_rainfall_forecast.spec.js) (API, SVG con barras normales, panel lateral y modo pronóstico en mapa) y `test_qa_15_lambayeque_and_future_alerts.spec.js` (regresión dinámica sobre departamentos con 0 alertas observadas y >0 alertas futuras).
