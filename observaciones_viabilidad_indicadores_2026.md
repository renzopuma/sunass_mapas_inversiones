# Evaluación de Viabilidad de Indicadores (Web 2025–2026 + Bases Reales DATASS 2026 y Pequeñas Ciudades 2026)

**Fecha de verificación:** 29 de diciembre de 2026  
**Criterio rector:** Cero invención. Todo veredicto de viabilidad o inviabilidad se sustenta en la inspección directa de las columnas y registros de tus dos bases Excel locales de finales de 2026, el archivo `credenciales_oracle_alfresco.md` y la disponibilidad real verificada en portales oficiales del Estado peruano actualizados a 2025–2026.

---

## 1. Fuentes Auditadas y Volumetría Real Verificada

### A. Bases locales inspeccionadas en el proyecto
1. **`Datass 2026-12-01 - Reporte BD Rural Modulos I, II, III (2).xlsx`** *(225.1 MB, procesado al `2026-12-02`)*:
   - **`Modulo I` (181 columnas, 109,011 centros poblados / 108,981 UBIGEOs únicos):** Demografía, viviendas (`81,137` rurales, `673` pequeñas ciudades, `76` urbanos, `20,982` sin población), coordenadas UTM (`100,002` CCPP georreferenciados), conectividad (`p102_TieneInternet`, `p102_TieneTelefonoCelular`), acceso a agua y baños en establecimientos de salud (`p103_*EESS`) e instituciones educativas (`p103_*Primaria/Secundaria/Pronoei`), distancia en km y tiempo a la capital distrital (`79,528` CCPP con dato) y tipo de disposición sanitaria de excretas.
   - **`Modulo II` (311 columnas, 31,229 prestadores en 29,352 CCPP):** `28,220` JASS/organizaciones comunales, `1,166` municipalidades, `152` empresas prestadoras, `85` privados y `59` operadores especializados. Incluye formalización, libros de gestión, cuota familiar (`22,968` OC y `464` municipios con monto registrado), morosidad, apoyo municipal/cloro y matriz de amenazas climáticas/naturales (`p233_*`: sequías, lluvias torrenciales, inundaciones, huaycos, escasez de manantes, contaminación). **No tiene ninguna columna de reclamos de usuarios.**
   - **`Modulo III` (569 columnas, 37,559 sistemas de agua en 31,112 CCPP):** Código de inversión `p301_CodigoSNIP_Unificado` (`7,847` sistemas con código SNIP/CUI válido), continuidad 24h (`26,650` SI vs. `8,519` NO) y horas/día en estiaje/lluvia, micromedición (`34,509` sistemas dicen `"No"` vs. solo `615` con algún medidor), cloración (`25,091` SI vs. `10,219` NO), medición de cloro residual en ppm (`32,582` sistemas con dato en primera/última vivienda), aforo y caudal de fuente en estiaje (`35,310` sistemas), volumen útil de reservorio en $\text{m}^3$ (`34,408` sistemas) y estado de infraestructura (`21,285` Bueno, `10,059` Regular, `1,293` Colapsado, `3,442` Incompleto).
   - **`Modulos Integrados` (26 columnas, 44,889 registros):** Tabla puente `Centro Poblado ↔ Fuente/Sistema (Módulo III) ↔ Prestador (Módulo II)`.

2. **`PEQUEÑAS CIUDADES A NIVEL NACIONAL -COMPLETO 2026 (2)_2311.xlsx`**:
   - **`RESUMEN` y `PEQUEÑAS CIUDADES - NACIONAL` (586 filas, 456 pequeñas ciudades atendidas en 361 distritos, 2,032,435 habitantes INEI):** Padrón de identificación y gobernanza con **14 columnas** (`DEPARTAMENTO`, `PROVINCIA`, `DISTRITO`, `CENTRO POBLADO`, `HABITANTES (INEI)`, `UBIGEO` de 10 dígitos, `FUENTE` [DF y DAP], `CARACTERIZADO`, `TIPO DE PRESTADOR` [295 Prestador Municipal, 266 OC/JASS, 20 UGM, 5 Privado], `PRESTADOR`, `¿DENTRO DE UN CONTRATO DE EXPLOTACIÓN?` y `COMENTARIO`).
   - **`PEQUEÑAS CIUDADES SIN PRESTADOR` (17 localidades)** y **`CAMPAMENTO MINERO` (4 registros)**.
   - **Limitación crítica:** Este Excel **no contiene indicadores operativos ni comerciales** (no trae horas de continuidad, cloro, tarifa, conexiones medidas ni reclamos).

3. **`credenciales_oracle_alfresco.md`**:
   - **Alfresco REST API (`alfresco.sunass.gob.pe`):** Activo y autenticado (descarga de PDFs por UUID).
   - **Oracle TRASS (`10.10.3.69:1521`):** Puerto accesible en red, pero **sin** `ORACLE_SERVICE`, `ORACLE_USER` ni `ORACLE_PASSWORD` en el documento.

### B. Fuentes web oficiales verificadas al cierre de 2026
- **Portal Nacional de Datos Abiertos (`datosabiertos.gob.pe` — SUNASS):** Datasets abiertos en CSV/XLSX/API CKAN de: (i) *Sanciones impuestas a las EPS, gerentes y directorio*, (ii) *Medidas correctivas impuestas a nivel nacional*, (iii) *Registro de interrupciones del servicio de agua y alcantarillado (programadas e imprevistas)*, (iv) *Resoluciones emitidas en segunda instancia por el TRASS*, y (v) *Actividades de «¡Participa, vecino!» y Audiencias*.
- **Publicaciones SUNASS 2025–2026 (`gob.pe/sunass`):** *Benchmarking Regulatorio de Empresas Prestadoras 2026* (50 EPS, 14 indicadores incluyendo Gestión del Riesgo de Desastres - GRD, publicado en **PDF**) y *Benchmarking Regulatorio en Pequeñas Ciudades 2026* (`Informe N.° 00117-2026-SUNASS-DF`, publicado en **PDF**).
- **Ecosistema CAMI Yaku 2025–2026:** *YakuMap*, *Semáforo de Interrupciones*, *GeoSunass* y *MOREA* (monitoreo remoto cada 5–10 min de cloro, pH y temperatura en reservorios, expandido a **54 pequeñas ciudades** a fines de 2026). **No tienen API REST pública abierta** para descarga masiva de capas SIG.
- **Datos Abiertos MEF 2026 (`datosabiertos.mef.gob.pe`):** `DETALLE_INVERSIONES.csv`, `FORMATO_12B.csv` (2003–2026), `2026-Gasto-Devengado-Mensual.csv` y `2026-Gasto-Diario.csv`.
- **INEI Microdatos (`proyectos.inei.gob.pe/microdatos`):** `ENAPRES` y `ENAHO` (acceso a agua, continuidad, cloro, gasto en recibo vs. camión cisterna, ingresos del hogar).
- **Otras bases abiertas sectoriales:** `RENIPRESS` (SUSALUD/MINSA), `ESCALE/SIGMED` (MINEDU, shapefiles de colegios), `OSIPTEL` (*Checa tu señal* / cobertura móvil por centro poblado) y *Reportes Mensuales de Conflictos Sociales 2026* (N.° 263–273) + *Informe Defensorial N.° 264* de la Defensoría del Pueblo.

---

## 2. Seis Observaciones Estructurales Críticas (Hallazgos del Cruce)

1. **Asimetría total entre los 3 ámbitos del país (Urbano EPS vs. Pequeñas Ciudades vs. Rural):**  
   Gran parte de tu lluvia de ideas asume que en todo el territorio existen *expedientes TRASS*, *recibos medidos*, *sanciones DS* y *reportes de cortes*. Los datos reales demuestran que **ningún indicador basado en reclamos TRASS o micromedición aplica al ámbito rural ni a la mayoría de Pequeñas Ciudades**, porque ni `DATASS` (1,087 columnas) ni `PEQUEÑAS CIUDADES` tienen registros de reclamos individuales, y el **98.2% de sistemas rurales en DATASS (`34,509` de `35,124`) no tiene micromedición**.

2. **El cruce exacto entre `PEQUEÑAS CIUDADES 2026` y `DATASS 2026-12-01` rescata la parte técnica, pero deja un vacío comercial del 78.3%:**  
   Al cruzar por `UBIGEO` de 10 dígitos las **456 Pequeñas Ciudades atendidas**:
   - **453 de 456 (`99.3%`)** cruzan con `DATASS Módulo I` (coordenadas, conectividad, salud/educación).
   - **437 de 456 (`95.8%`)** cruzan con `DATASS Módulo III` (continuidad, cloración, ppm de cloro, reservorios, estado físico).
   - **Solo 99 de 456 (`21.7%`)** cruzan con `DATASS Módulo II` (prestador/cuota familiar/morosidad). Para el **78.3% restante de Pequeñas Ciudades**, los datos de gestión/tarifa solo están en los cuadros internos del *Benchmarking de Pequeñas Ciudades 2026 (`Informe N.° 00117-2026-SUNASS-DF`)*.

3. **Hallazgo de alto valor regulatorio inmediato en `PEQUEÑAS CIUDADES 2026` ("Zonas grises dentro de contratos EPS"):**  
   La columna `¿DENTRO DE UN CONTRATO DE EXPLOTACIÓN?` revela que **más de 150 registros de pequeñas ciudades** se encuentran **dentro del ámbito contractual de una EPS regulada** (destacando **EPS Grau con 61 registros**, **Sedapar con 18**, **Sedachimbote con 11**, **Emapa Cañete con 11**, **Emapica con 10**, **Seda Huánuco con 8**, **Emapa Pasco con 8**, **Aguas de Lima Norte con 7**), pero son administradas por JASS u órganos municipales, además de **17 pequeñas ciudades sin prestador** (como Secocha, Caballococha, Lagunas o San Lorenzo, todas ubicables en `DATASS Módulo I`). Esto hace 100% viable hoy mismo un indicador de **Brecha de Integración y Desamparo Regulatorio**.

4. **El dataset web de Resoluciones TRASS en `datosabiertos.gob.pe` NO sirve para calcular Tasa de Reversión ni Reincidencia:**  
   Verificado el esquema público en `datosabiertos.gob.pe`, el archivo abierto de resoluciones TRASS solo publica 5 campos (`EXPEDIENTE`, `EMPRESA_PRESTADORA`, `NUMERO_RESOLUCION`, `SALA`, `FECHA_RESOLUCION`). **No incluye sentido del fallo (`FUNDADO`/`INFUNDADO`/`NULIDAD`), ni número de suministro (`IDE_SUM`), ni materia, ni Ubigeo/dirección.** Por tanto, sin las credenciales faltantes de Oracle (`ORACLE_SERVICE`, `ORACLE_USER`, `ORACLE_PASSWORD`), esos indicadores son **inviables desde la web**, pero **100% viables internamente** apenas conectemos a `10.10.3.69:1521`.

5. **"AquaMap" no existe en la web oficial y los visores SIG / Benchmarking no tienen API abierta:**  
   En la web institucional 2025–2026 de SUNASS no existe *"AquaMap"*; las herramientas reales son **YakuMap**, el **Semáforo de Interrupciones**, **GeoSunass** y **MOREA** (bajo **CAMI Yaku**). Además, los informes de *Benchmarking 2025 y 2026* (EPS y Pequeñas Ciudades) se publican en **PDF**, y *YakuMap/GeoSunass* son visores Esri sin API pública documentada: para automatizar cálculos sin raspar PDFs, debes usar las tablas internas de DF/CAMI Yaku.

6. **Sorpresa positiva en `DATASS 2026-12-01` para Prueba de Estrés, Ciudadano Invisible e Inversiones Rurales:**  
   Variables que en el ámbito urbano EPS son difíciles de conseguir en abierto **sí existen masivamente en tu Excel de DATASS**:
   - **Prueba de estrés rural/PC:** `35,310` sistemas con caudal en estiaje (`p329_Estiaje`), `34,408` con volumen útil de reservorio en $\text{m}^3$ (`p337_ReservorioVolumenUtilMetrosCubicos`) y `~20,000` prestadores con reporte de sequías (`13,937` SI), lluvias torrenciales (`13,207` SI) y escasez de manantes (`12,491` SI).
   - **Brecha digital y física (Ciudadano Invisible):** `70,167` de `81,446` CCPP (`86.2%`) **no tienen internet**, `39,928` (`49.0%`) **no tienen cobertura celular** y `79,528` tienen registrada la distancia en km y tiempo hasta la municipalidad distrital.
   - **Cruce 1-a-1 con inversiones MEF:** `7,847` sistemas (`20.9%`) en `Módulo III` tienen `p301_CodigoSNIP_Unificado` para cruzar directamente con `DETALLE_INVERSIONES.csv` y `FORMATO_12B.csv` del MEF.

---

## 3. Veredicto Claro: Qué Ideas Son Viables y Cuáles NO Son Viables

### CATEGORÍA A — VIABLES HOY MISMO (Con tus 2 Excel 2026 + Datos Abiertos Web 2026, sin depender aún de Oracle)

1. **Impacto Social de las Interrupciones del Servicio *(Bloque 3 #2 — excluyendo horas de acarreo local)*:**
   - **Por qué es viable hoy:** En **ámbito EPS**, el *Registro de Interrupciones* en `datosabiertos.gob.pe` trae `EPS`, `Distrito/Sector`, `Inicio`, `Restablecimiento real`, `Conexiones afectadas` y `Mitigación/cisternas`, permitiendo calcular *Conexiones-hora*, *Personas-hora* (con INEI) y cruzar espacialmente con `RENIPRESS` (salud) y `ESCALE` (colegios). En **ámbito Rural y 453 Pequeñas Ciudades**, `DATASS Módulo I` ya identifica directamente **701 centros poblados donde el establecimiento de salud NO tiene agua** (`8.0%`) y **4,435 donde la escuela primaria NO tiene agua** (`16.6%`).
2. **Paradoja de las Inversiones en Saneamiento *(Bloque 1 #8 y Bloque 3 #4 — versión Rural/PC por CUI y versión Nacional por Distrito)*:**
   - **Por qué es viable hoy:** Con `DETALLE_INVERSIONES.csv`, `FORMATO_12B.csv` y `2026-Gasto-Devengado-Mensual.csv` del **MEF** + los **`7,847` sistemas con código SNIP/CUI en `DATASS Módulo III`**, ya puedes demostrar exactamente qué proyectos rurales/pequeñas ciudades ejecutaron presupuesto pero hoy figuran en DATASS con infraestructura *Colapsada/Regular*, *sin cloración* o *con continuidad < 24h*. A nivel EPS, hoy puedes cruzar devengado distrital MEF vs. conteo de resoluciones TRASS e interrupciones abiertas.
3. **El Ciudadano Invisible / Mapa de Brecha de Acceso *(Bloque 2 #9 y Bloque 3 #8 — versión Rural y Pequeñas Ciudades)*:**
   - **Por qué es viable hoy:** Cruzando `DATASS Módulo I y III` + `PEQUEÑAS CIUDADES 2026` + `INEI Pobreza` + `OSIPTEL`, puedes mapear de inmediato las localidades con agua sin clorar (`10,219` sistemas), infraestructura colapsada (`1,293`), sin internet (`86.2%`), lejos de la capital distrital (`p104a_*`), las `17` pequeñas ciudades sin prestador y las `>150` localidades dentro de contrato de explotación EPS que la EPS no atiende.
4. **Prueba de Estrés del Saneamiento *(Bloque 3 #3 — versión Rural y 437 Pequeñas Ciudades)*:**
   - **Por qué es viable hoy:** Tienes en `DATASS Módulo II y III` el volumen útil del reservorio (`34,408` sistemas), caudal en estiaje (`35,310` sistemas), población abastecida y amenazas declaradas de sequía/inundación/lluvias para estimar autonomía básica ($\text{Volumen reservorio} / \text{Demanda diaria}$) y exposición poblacional, cruzable con avisos de **SENAMHI/ANA**.
5. **La Factura Invisible del Agua *(Bloque 3 #1 — SOLO a escala Nacional, Departamental y Urbano vs. Rural)*:**
   - **Por qué es viable hoy a esa escala:** Microdatos abiertos **INEI ENAHO + ENAPRES (2025–2026)** permiten calcular el gasto real de hogares con red continua vs. red intermitente vs. camión cisterna como `% del ingreso familiar`, complementado con la cuota familiar real de `23,432` prestadores en `DATASS Módulo II` y tarifas EPS. *(Ver Categoría D para la escala local).*
6. **Correlación Sanciones / Medidas Correctivas / Interrupciones vs. Benchmarking EPS *(versión preliminar Web de Bloque 2 #1)*:**
   - **Por qué es viable hoy:** Con los CSV abiertos de *Sanciones*, *Medidas Correctivas* e *Interrupciones* en `datosabiertos.gob.pe` + los 14–15 indicadores extraídos del PDF del *Benchmarking Regulatorio de EPS 2026* (y *Pequeñas Ciudades 2026*).

---

### CATEGORÍA B — VIABLES INTERNAMENTE EN SUNASS (SOLO para las 50 EPS, en cuanto completes las credenciales de Oracle `10.10.3.69:1521` y pidas tablas internas DF/OUS/DAP)

Estas ideas **NO se pueden hacer solo con la web pública ni aplican a JASS/Pequeñas Ciudades**, pero son **100% viables para las 50 EPS** dentro de la red de SUNASS:

1. **Mapa de Calor Geoespacial y Z-Score Semanal de Focos Críticos en TRASS *(Bloque 1 #1)*:** Viable en las 50 EPS al conectar a `TRM_EXP`, `TRM_REC`, `TRM_UBI` y geocodificar `TRM_SUM.DIR_SUM`. **No viable en Rural/PC** (no usan TRASS).
2. **Radar de Reincidencia por Suministro y Acumulación al Ingreso *(Bloque 1 #2)*:** Viable al 100% en las 50 EPS con `TRM_EXP`, `TRM_SUM` (`IDE_SUM`), `TRM_MES_REC` y `TRM_FAL`. Imposible desde Datos Abiertos web porque el CSV público oculta `IDE_SUM` y el fallo.
3. **Scorecard de EPS en 1ra Instancia, Tasa de Reversión y SAP *(Bloque 1 #3 y Bloque 4 Barreras)*:** Viable en las 50 EPS con `TRM_EXP_RES_X_AJ_MV`, `TRM_RES`, `TRM_FAL` + PDFs en `Alfresco` + registro `OUS` (Fono Sunass 1899) para negativas de recepción.
4. **Puente Inteligente TRASS ↔ GSF y Fiscalización Basada en Riesgo *(Bloque 1 #4, Bloque 2 #1 completo y Bloque 3 #10)*:** Viable en las 50 EPS cruzando Oracle `TRM_*` con `GSF_EXPEDIENTE_SUPERVISION` y `GSF_EXPEDIENTE_FISCALIZACION` (`IDE_EPS = IDE_PRC`) + Benchmarking. *(Para Pequeñas Ciudades y Rural, el índice de riesgo sí es viable pero sin TRASS: usando `DATASS`, `MOREA` y `Benchmarking PC 2026`).*
5. **Tablero de Medidas Correctivas, Supervisión Positiva y Embudo de Efectividad Regulatoria *(Bloque 1 #5 y Bloque 2 Embudo por 8 `tipo_aspecto`)*:** Viable en las 50 EPS conectando a `GSF_MC_DETALLE`, `SUP_POS_CAB/DET/PER` y `GSF_REG_ACTIVIDAD`. (El dataset web de MC no tiene el desglose interno de `SUP_POS_*` ni las alertas operativas de 90 días a PAS).
6. **Semáforo de Vulnerabilidad El Niño en las 50 EPS *(Bloque 2 Semáforo 4 frentes)*:** Viable internamente cruzando `GSF_*`, el indicador GRD del *Benchmarking EPS 2026*, *Registro de Interrupciones* y descarga directa de informes/resoluciones desde **Alfresco API** (ya operativo).
7. **Top 10 EPS Críticas y "Límites de la Multa" *(Bloque 2 Top 10)*:** Viable en las 50 EPS, **con una observación importante**: las multas e incumplimientos de MC están estructurados, pero los *faltantes de reservas GRD/fondos restringidos, embargos y deuda concursal* suelen estar dentro del texto de los **Informes de Fiscalización de Fondos (PDF en Alfresco/SIGED)** y reportes **OTASS/RAT**, por lo que requiere extracción estructurada de esos informes para las 50 EPS.
8. **Trazabilidad Tarifaria, Radiografía Territorial 360° y Auditor Inteligente de Consistencia *(Bloque 3 #6, #7 y #9)*:** Viables internamente si **DAP y DF** entregan las matrices Excel/BD de metas de gestión quinquenales (PMO) y capas `GeoSunass/YakuMap` (de lo contrario habría que extraer tablas manualmente de decenas de Estudios Tarifarios en PDF desde Alfresco/web).

---

### CATEGORÍA C — PARCIALMENTE VIABLES (Requieren rediseñar alcance o bajar expectativas)

1. **Prueba de Estrés del Saneamiento en las 50 EPS urbanas *(Bloque 3 #3 — parte urbana)*:**
   - **Observación:** A diferencia de `DATASS` (que sí tiene `p337_ReservorioVolumenUtilMetrosCubicos` para `34,408` sistemas rurales/PC), **en la web pública no existe una base nacional con los volúmenes útiles de todos los reservorios, caudales de pozos de respaldo y autonomía en horas de cada sector de las 50 EPS**. Solo es viable si `GeoSunass` / `DF` disponen del catastro técnico consolidado o acotándolo a un piloto con EPS que tengan Estudio Tarifario reciente.
2. **Paradoja de las Inversiones por "Área de Influencia Exacta" en ciudades EPS *(Bloque 3 #4 — parte urbana)*:**
   - **Observación:** `DETALLE_INVERSIONES.csv` del MEF ubica los proyectos por `UBIGEO` distrital/provincial, **no por polígono de sector hidráulico** dentro de una ciudad. Atribuir mejora de continuidad en un barrio específico a un CUI requiere cruzar con las capas geográficas de proyectos priorizados de **YakuMap (CAMI Yaku)** o expedientes PMO de **DAP**.
3. **Forecasting de Carga Procesal TRASS a 30–45 días *(Bloque 2 #5 y Bloque 3 #5)*:**
   - **Observación:** **Sí es viable** predecir picos de apelaciones TRASS a 30–45 días usando **señales oficiales tempranas ya existentes** (*Registro de Interrupciones mayores*, *llamadas a Fono Sunass 1899 / WhatsApp OUS* y *Reportes de Conflictos de la Defensoría*), **sin depender de scraping masivo de redes sociales** (ver Categoría D).

---

### CATEGORÍA D — NO VIABLES CON LA INFORMACIÓN ACTUAL (Ni Web 2026, ni Excel locales, ni Oracle TRASS)

1. **Auditoría Técnica de Medidores "Girando por Aire" *(Bloque 4)*:**
   - **Por qué NO es viable hoy:**
     - En **Rural / Pequeñas Ciudades (`DATASS Módulo III`)**: `98.2%` de los sistemas (`34,509`) **no tienen micromedidores**, y en el `1.8%` restante no existe marca, modelo ni clase metrológica.
     - En **50 EPS urbanas**: Ni la web, ni el *Benchmarking 2026*, ni `Oracle TRASS` poseen el catastro del parque total de medidores instalados (`marca`, `modelo`, `clase metrológica`, `fecha de instalación`, `lecturas mensuales de suministros que NO reclaman`) ni el plano de `válvulas de purga de aire`. En TRASS solo existen documentos PDF de los pocos usuarios que apelaron (sesgo de selección del 100%, imposible probar correlación estadística sin el denominador del parque sano). **Qué haría falta:** Requerimiento formal de la DF pidiendo el padrón comercial y catastro de medidores a 1 EPS piloto.
2. **Analítica Predictiva en Parques de Medidores *(Bloque 4)*:**
   - **Por qué NO es viable hoy:** Por la misma razón anterior. SUNASS no almacena el histórico mensual de facturación/volumen acumulado ni marca/modelo de los millones de medidores de las 50 EPS. Es un modelo que solo puede correrse sobre la base comercial interna de una EPS específica previo requerimiento de datos.
3. **Portal Público Nacional "Radiografía de tu Suministro" *(Bloque 4)*:**
   - **Por qué NO es viable hoy:** SUNASS no tiene conexión en línea ni réplica de los sistemas comerciales de facturación y catastro de medidores de las 50 EPS (ni de las 555 administraciones de pequeñas ciudades ni de las 28,220 JASS). Solo podría mostrarse el historial de apelaciones de quienes ya pasaron por TRASS, no la ficha del medidor ni el historial de consumo de cualquier ciudadano.
4. **Compensación / Descuento Automático en Facturación por Tiempo sin Servicio *(Bloque 4)*:**
   - **Por qué NO es viable operativamente hoy:** (i) No existe habilitación normativa vigente en el Perú para aplicar compensaciones automáticas tipo Ofwat (Reino Unido) desde el regulador; y (ii) SUNASS no posee la tabla maestra `Suministro individual ↔ Polígono/Sector de Interrupción` de las 50 EPS. **Solo es viable como estudio/simulación regulatoria agregada** (estimar cuánto costaría en S/ por sector), no como cálculo automático por recibo.
5. **"La Factura Invisible del Agua" a nivel de Localidad, Distrito o Pequeña Ciudad individual *(Bloque 3 #1 — escala local)*:**
   - **Por qué NO es viable a escala local:** `ENAHO` y `ENAPRES` tienen inferencia estadística nacional, departamental y urbano/rural, pero **no** tienen muestra suficiente para estimar el gasto alternativo de los hogares en cada distrito o pequeña ciudad del país, ni existe un observatorio oficial de precios de camiones cisterna, bidones y bombeo por localidad. (A escala local exige encuestas primarias de campo).
6. **Scraping Automatizado en Tiempo Real de TikTok / Facebook / X para "Cortes Fantasmas" y Mapa Crowdsourcing Ciudadano + Validación GPS de Cisternas *(Bloque 2 #5 parte scraping, Bloque 4 Cortes Fantasmas, Ecosistema Ciudadano y Validación de Cisternas)*:**
   - **Por qué NO es viable de inmediato con los datos existentes:**
     - **En ámbito Rural y Pequeñas Ciudades es estructuralmente inviable:** `DATASS Módulo I` demuestra que el **`86.2%` de centros poblados rurales (`70,167`) no tiene internet** y el **`49.0%` (`39,928`) no tiene cobertura celular**.
     - **En grandes ciudades EPS:** No existe hoy en el proyecto ninguna base histórica recolectada ni licencias de APIs pagadas de X/Meta/TikTok (plataformas que bloquean el scraping abierto continuo), ni una app ciudadana desplegada para reportes GPS de cisternas. Solo es viable a mediano plazo si se construye primero el canal de captura (o si se sustituye por los tickets reales ya existentes del **WhatsApp institucional Fono Sunass `+51 16143180`**).

---

## 4. Tabla Resumen de Viabilidad por Ámbito (Las 30 Ideas Consolidadas en los 18 Módulos)

| Código | Indicador / Idea Consolidada | 50 EPS Urbanas | 456 Pequeñas Ciudades | Rural (`DATASS` 109k CCPP) | Qué falta exactamente para ejecutarlo |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **M1.1** | Mapa de Calor y Z-Score de Focos Críticos TRASS | **Viable (Interno)** | No viable | No viable | Completar `ORACLE_SERVICE/USER/PASSWORD` + geocodificar `DIR_SUM`. |
| **M1.2** | Impacto Social de Interrupciones (Salud/Educación/Horas) | **Viable HOY** | **Parcial HOY** (EESS/IIEE sin agua; 54 con MOREA) | **Parcial HOY** (`701` EESS y `4,435` primarias sin agua) | Nada para arrancar: CSV Interrupciones + `RENIPRESS` + `ESCALE` + `DATASS M-I`. *(Validación GPS de cisternas: **No viable** hoy).* |
| **M1.3** | Radar de Crisis, "Cortes Fantasmas" y Forecasting TRASS | **Parcial** (viable con OUS/Cortes; **No viable** hoy scraping TikTok/X) | No viable | No viable (`86.2%` sin internet) | Sustituir scraping de redes por `Registro de Interrupciones` + `Fono Sunass 1899/WhatsApp` + `Oracle TRASS`. |
| **M2.1** | Reincidencia por Suministro y Puntos Crónicos TRASS | **Viable (Interno)** | No viable | No viable | Completar credenciales Oracle (`IDE_SUM` no existe en Datos Abiertos web). |
| **M2.2** | Scorecard EPS, Tasa de Reversión, SAP y Barreras | **Viable (Interno)** | No viable | No viable | Completar credenciales Oracle (`TRM_FAL` no está en CSV público) + base `OUS`. |
| **M2.3** | El Ciudadano Invisible / Sub-Reclamación y Brecha | **Viable (Interno)** | **Viable HOY** (Zonas en contrato EPS no atendidas + 17 sin prestador) | **Viable HOY** (Aislamiento digital/físico + mala calidad) | Para rural/PC **ya está todo listo** en tus 2 Excel + INEI + OSIPTEL; para EPS sumar `Oracle TRASS`. |
| **M3.1** | Puente TRASS ↔ GSF y Fiscalización Basada en Riesgo | **Viable (Interno)** | **Viable HOY** (Riesgo sin TRASS: `DATASS` + `MOREA` + `Bench PC`) | **Viable HOY** (Riesgo sanitario/infraestructura en `DATASS`) | Para EPS: credenciales Oracle (`TRM_*` y `GSF_*`). Para PC/Rural: listo con `DATASS 2026`. |
| **M3.2** | Tablero MC, Supervisión Positiva y Embudo Sancionador | **Viable (Interno)** *(Parcial HOY en web)* | Parcial (solo PC fiscalizadas en DF) | No aplica esquema multa EPS | En web ya existen CSV de *Sanciones* y *MC*; el embudo completo de 8 `tipo_aspecto` y `SUP_POS_*` requiere Oracle. |
| **M3.3** | Top 10 EPS Críticas y "Límites de la Multa" | **Viable (Interno)** | No aplica | No aplica | Extraer faltantes de fondos GRD/deuda de informes PDF en **Alfresco** + reportes **OTASS/RAT**. |
| **M4.1** | Paradoja de Inversiones MEF vs. Servicio/Conflictividad | **Viable HOY** (a nivel distrital) | **Viable HOY** (por distrito y CUI en `DATASS M-III`) | **Viable HOY** (`7,847` sistemas con CUI + cruce distrital) | **Listo hoy** con CSVs 2026 de `datosabiertos.mef.gob.pe` + `DATASS M-III` (+ Oracle para reclamos EPS). |
| **M4.2** | Trazabilidad Tarifaria por Periodo Regulatorio | **Viable (Interno)** | No aplica PMO quinquenal EPS | No aplica PMO (`DATASS M-II` tiene cuota familiar estática) | Pedir matriz estructurada de metas PMO a `DAP/DF` (o extraer de PDFs de Estudios Tarifarios). |
| **M5.1** | Semáforo de Vulnerabilidad El Niño (4 frentes) | **Viable (Interno)** | **Viable HOY** (versión amenazas `DATASS` + `MOREA`) | **Viable HOY** (`~13k` sistemas con amenaza lluvia/sequía + cloro) | En EPS: `GSF_*` + PDFs `Alfresco` + indicador GRD de *Benchmarking EPS 2026*. En Rural/PC: listo en `DATASS`. |
| **M5.2** | Prueba de Estrés del Saneamiento (Autonomía/Exposición) | **Parcial** (falta catastro público de reservorios EPS) | **Viable HOY** (`437` PC en `DATASS M-III`) | **Viable HOY** (`34,408` reservorios $\text{m}^3$ + `35,310` caudales estiaje) | En Rural/PC **ya es calculable hoy** con `DATASS M-III`; en EPS requiere inventario `GeoSunass/DF`. |
| **M6.1** | La Factura Invisible del Agua | **Parcial** (Viable Dpto/Nacional; **No viable** por localidad) | **Parcial** (solo Dpto; `78.3%` de PC sin cuota en DATASS) | **Parcial** (Dpto ENAHO/ENAPRES + `23,432` cuotas en `DATASS`) | Microdatos `ENAHO/ENAPRES` sirven para nivel regional/nacional; nivel localidad requiere encuesta nueva. |
| **M6.2** | Medidores "Girando por Aire" + Analítica de Parque | **NO VIABLE HOY** | **NO VIABLE** | **NO VIABLE** (`98.2%` sin medidor) | Requiere oficio/requerimiento DF pidiendo padrón completo de medidores y lecturas a 1 EPS piloto. |
| **M6.3** | Compensación / Descuento Automático en Recibo | **NO VIABLE** (solo simulación agregada) | **NO VIABLE** | **NO VIABLE** | Requiere reforma regulatoria + tabla `Suministro ↔ Sector` de cada EPS. |
| **M6.4** | Portal Nacional "Radiografía de tu Suministro" | **NO VIABLE HOY** | **NO VIABLE** | **NO VIABLE** | Requiere API comercial en línea con cada una de las 50 EPS. |
| **M7.1** | Radiografía Territorial Integral 360° | **Viable HOY / Interno** | **Viable HOY** (`95.8%` cruce PC + `DATASS`) | **Viable HOY** (`109,011` CCPP en `DATASS`) | **Altamente viable**: tus 2 Excel 2026 resuelven el 100% de la capa Rural + Pequeñas Ciudades. |
| **M7.2** | Auditor Inteligente de Información Regulatoria | **Viable (Interno)** | **Viable HOY** (ej. desfase `PEQUEÑAS CIUDADES` vs. `DATASS`) | **Viable HOY** (`3,442` registros incompletos en `DATASS`) | Hoy ya detectamos discrepancias reales entre `PEQUEÑAS CIUDADES` y `DATASS` (ej. `78.3%` ausente en Módulo II); en EPS suma Oracle + Alfresco. |

---

## 5. Recomendación Práctica Basada en la Evidencia

1. **Descartar o pasar a "Cartera Futura (Piloto con EPS)" las 4 ideas inviables hoy:** *Medidores girando por aire (M6.2)*, *Analítica predictiva de parque de medidores (M6.2)*, *Portal público por suministro (M6.4)* y *Scraping de TikTok/X + validación GPS de cisternas (M1.3/M1.2)*, además de limitar *Factura invisible (M6.1)* a escala departamental/nacional con ENAHO-ENAPRES y *Compensación automática (M6.3)* a simulación económica agregada.
2. **Aprovechar de inmediato el hallazgo de tus dos Excel 2026 (ejecutable hoy mismo sin esperar Oracle):**
   - **Tablero Nacional Urbano–Pequeñas Ciudades–Rural (M2.3 + M4.1 + M5.2 + M7.1):** Integrar las `456` Pequeñas Ciudades (`+17` sin prestador y `>150` en zona gris dentro de contrato EPS), los `109,011` CCPP de `DATASS 2026-12-01`, los CSV 2026 de inversiones del **MEF** (`7,847` sistemas con cruce exacto por SNIP/CUI + cruce distrital), `RENIPRESS`, `ESCALE` y los CSV abiertos de *Interrupciones, Sanciones y Medidas Correctivas* de `datosabiertos.gob.pe`.
3. **Destrabar el bloque de las 50 EPS en TRASS/GSF (M1.1, M2.1, M2.2, M3.1, M3.2, M5.1):** Basta con completar `ORACLE_SERVICE`, `ORACLE_USER` y `ORACLE_PASSWORD` para `10.10.3.69:1521`, ya que `datosabiertos.gob.pe` no publica ni fallos ni suministros del TRASS.
