# Documentación Técnica

Índice de la documentación activa para **Mapas de Inversiones SUNASS (`v4.1`)**.

## Arquitectura y operación
- [Documento Maestro de Arquitectura v4](architecture/DOCUMENTO_MAESTRO_V4.md) — Visión general, topología híbrida Rust + Celery/PostGIS y guía de reproducción.
- [Guía de Despliegue](deployment.md) — Variables de entorno, comandos Docker Compose (desarrollo y producción) y carga de datos.
- [Registro de Decisiones de Refactorización (`Untangle Decision Log`)](architecture/UNTANGLE_DECISION_LOG.md) — Historial técnico de desacoplamiento y reorganización del repositorio.

## Módulos de arquitectura
1. [Módulo 01 — Infraestructura y Despliegue](architecture/modulos/01_INFRAESTRUCTURA_Y_DESPLIEGUE.md)
2. [Módulo 02 — Modelo de Datos y Zonificación T2](architecture/modulos/02_MODELO_DATOS_Y_ZONIFICACION_T2.md)
3. [Módulo 03 — Motor de Inversiones y Vinculación](architecture/modulos/03_MOTOR_INVERSIONES_Y_VINCULACION.md)
4. [Módulo 04 — Lluvias Observadas y Pronóstico](architecture/modulos/04_LLUVIAS_OBSERVADAS_Y_PRONOSTICO.md)
5. [Módulo 05 — Capa API y Contratos REST](architecture/modulos/05_CAPA_API_Y_CONTRATOS_REST.md)
6. [Módulo 06 — Frontend Dual y QA](architecture/modulos/06_FRONTEND_DUAL_Y_QA.md)

## Modelo analítico, datos y calidad
- [Cálculo de Indicadores](calculo-indicadores.md)
- [Diccionario de Datos](data_dictionary.md)
- [Fuentes de Datos](data_sources.md)
- [Modelo Analítico](analytical_model.md)
- [Gobernanza y Calidad](governance_and_quality.md)
