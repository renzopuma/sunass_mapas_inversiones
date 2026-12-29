## Resumen

Describe brevemente qué resuelve este cambio y por qué es necesario.

## Área afectada

- [ ] `rust/` (API HTTP / PostGIS read layer)
- [ ] `backend/` (modelos Django, migraciones PostGIS, tareas Celery/ETL)
- [ ] `frontend/` (HTML/CSS/JS)
- [ ] `docs/` / infraestructura Docker

## Checklist antes de pedir revisión

- [ ] No se incluyen secretos, claves de API ni rutas locales personales.
- [ ] No se agregan archivos binarios/datos pesados fuera de `data/olmoearth/`.
- [ ] Pruebas relevantes ejecutadas (`cargo test`, `npm run check:js && npm run test:unit`, `pytest`, `make config-example`).
- [ ] Documentación actualizada si cambió algún contrato, comando o variable de entorno.
