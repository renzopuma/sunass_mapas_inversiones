# Gobierno de datos y calidad

## Cargas

Las cargas deben ser repetibles, con datos RAW inmutables, metadatos de fuente,
fecha de captura, checksum, versión de proceso y estado. Los snapshots MEF son
idempotentes por `resource_id + filters`; una respuesta vacía no desactiva
registros salvo que tenga total cero o se use explícitamente
`--allow-empty`.

## Controles automáticos

- códigos de CP y CUI no nulos y normalizados;
- geometrías válidas en EPSG:4326;
- porcentajes en 0–100;
- denominadores auditables;
- montos no negativos;
- fechas consistentes;
- duplicados y registros sin coordenadas reportados;
- perfiles CP diferenciados de agregados distritales;
- cambios MEF registrados en `InvestmentChange`.

## Validación nacional

La muestra de control debe cubrir costa, sierra y selva; norte, centro y sur;
urbano/rural; distintas densidades de CP; cuencas con distinta disponibilidad
de datos; e inversiones con y sin geometría explícita.

## Seguridad

Las credenciales van en `.env` o un gestor de secretos. Los buckets RAW no
son públicos. Las exportaciones y tareas sensibles requieren autenticación en
la siguiente iteración; no se almacenan hogares o personas identificables.

