# Política de Seguridad

## Manejo de secretos y credenciales

- Toda credencial (`DJANGO_SECRET_KEY`, `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `MAPTILER_API_KEY`, claves LLM de scripts) debe vivir únicamente en `.env` (ignorado por Git) o en el gestor de secretos del entorno de despliegue.
- El archivo [`.env.example`](.env.example) contiene únicamente marcadores `CHANGE_ME` y nunca valores reales.
- Cuando `MAPTILER_API_KEY` no está definida, el mapa utiliza automáticamente teselas estándar de OpenStreetMap sin requerir credenciales.
- Si despliegas con `MAPTILER_API_KEY`, restringe los orígenes HTTP permitidos (`Allowed HTTP Referers`) desde el panel de MapTiler, ya que la clave se expone al navegador por diseño de teselas cliente.

## Despliegue seguro

- En producción usa siempre el override `docker-compose.prod.yml` (`make prod-up`), que deshabilita puertos públicos para PostgreSQL y Redis, monta el filesystem de contenedores en modo solo lectura (`read_only: true`) y aplica `no-new-privileges` + `cap_drop: ALL`.
- Coloca `rust-api` detrás de un reverse proxy TLS (Nginx/Caddy/Traefik) con HTTPS obligatorio.

## Reporte de vulnerabilidades

No abras un issue público para vulnerabilidades de seguridad o credenciales expuestas. Reporta el hallazgo de forma privada al equipo mantenedor del repositorio indicando pasos de reproducción e impacto estimado.
