# Modelo analítico inicial

## Puntaje MVP

El endpoint `/api/centros-poblados/{codigo}/prioridad/` publica la versión
`mvp-2026-01`. Combina, únicamente cuando están disponibles:

- déficit de agua con red pública: peso 0.30;
- déficit de disposición sanitaria con red pública: peso 0.30;
- población con al menos una NBI: peso 0.25;
- baja educación de 25 años o más: peso 0.10;
- brecha simple sin inversión MEF activa relacionada: peso 0.05.

El resultado se renormaliza sobre los componentes observados, devuelve los
valores y pesos, y reporta una confianza basada en disponibilidad. NBI,
educación y servicios no se colapsan en un único indicador de pobreza. El
puntaje no es causal ni reemplaza la evaluación de preinversión.

## Evolución prevista

La línea base nacional se ampliará con riesgos actuales/futuros, indicadores
ambientales, Aqueduct, GEDI, pesos espaciales Moran/LISA y modelos predictivos.
Cada fórmula deberá versionarse, conservar inputs y mostrar advertencias y
datos faltantes.

