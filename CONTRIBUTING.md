# Guía de Contribución

¡Gracias por colaborar en **Mapas de Inversiones SUNASS**! Este documento resume la organización del código, las convenciones del equipo y el flujo de trabajo para Pull Requests.

## Fronteras de arquitectura

Antes de abrir un cambio, ubica dónde corresponde vivir cada responsabilidad:

| Carpeta | Responsabilidad | Qué **NO** debe vivir aquí |
| --- | --- | --- |
| [`rust/`](rust/) | Servidor HTTP/API v4 (`Axum + SQLx`), consultas PostGIS de lectura, cachés en memoria, servicio de `frontend/`. | Escritura ETL, migraciones de esquema, lógica de ingesta externa. |
| [`backend/`](backend/) | Modelos Django/PostGIS, migraciones (`migrations/`), loaders institucionales y tareas Celery (`worker`/`beat`). | Vistas HTTP, middleware web, templates HTML o estáticos. |
| [`frontend/`](frontend/) | HTML5 puro (`index.html`), CSS (`css/`) y JS modular (`js/`). | Tags de Django (`{% static %}`), claves de API hardcodeadas. |
| [`data/`](data/) | Activos territoriales de runtime (`data/olmoearth/`). | Archivos > 35 MB, dumps censales (`.7z`, `.dta`, `.xlsx`) o salidas temporales. |
| [`docs/`](docs/) | Documentación viva de arquitectura, indicadores, fuentes y despliegue. | Rutas locales personales (`/mnt/c/Users/...`, `/home/...`) ni volcados masivos de capturas PNG. |

## Flujo de ramas y commits

1. Crea una rama descriptiva desde `main`:
   - `feat/<area>-<resumen>`
   - `fix/<area>-<resumen>`
   - `refactor/<area>-<resumen>`
   - `docs/<resumen>`
2. Usa **Conventional Commits** (`feat(rust): ...`, `fix(frontend): ...`, `refactor(backend): ...`, `docs: ...`).
3. Mantén los PRs enfocados en un solo objetivo e incluye pruebas que fallen sin tu cambio.

## Verificaciones locales antes de abrir un PR

```bash
# 1. Validar sintaxis y contrato JS
npm run check:js && npm run test:unit

# 2. Validar compilación y pruebas Rust
cargo test --manifest-path rust/Cargo.toml

# 3. Validar pruebas Python (requiere Python 3.12+ y requirements-dev.txt)
PYTHONPATH=backend python3 -m unittest discover -s backend/apps/core/linking/tests -p "test_*.py" -v
pytest -q

# 4. Validar Docker Compose
make config-example
```

Si modificas vistas de la interfaz o endpoints consumidos por el dashboard, levanta el stack local (`make up-all`) y corre los contratos Playwright relevantes en `tests/e2e/`:

```bash
BASE_URL=http://127.0.0.1:8082/ node tests/e2e/test_qa_18_executive_ui_ux_contract.spec.js
BASE_URL=http://127.0.0.1:8082/ node tests/e2e/test_qa_19_v4_responsive.spec.js
BASE_URL=http://127.0.0.1:8082/ node tests/e2e/test_qa_22_perf_y_nombres.spec.js
```

## Convenciones clave

- **Secretos**: Nunca commitees `.env`, contraseñas ni claves de API (como `MAPTILER_API_KEY`). Lee siempre desde variables de entorno y documenta nuevas variables en `.env.example`.
- **Migraciones PostGIS**: Si modificas un modelo en `backend/apps/*/models.py`, genera la migración (`python manage.py makemigrations`) y verifica las consultas SQL en `rust/crates/` que referencian esas tablas/columnas.
- **Datos pesados**: No subas archivos mayores a 35 MB al repositorio Git. Consulta [`data/README.md`](data/README.md) para saber qué va en Git y qué se genera/descarga localmente.
- **Documentación**: Si cambias endpoints, tareas Celery o comandos de despliegue, actualiza la sección correspondiente en `docs/` dentro del mismo PR.
