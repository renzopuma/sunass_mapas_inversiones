#!/usr/bin/env bash

set -Eeuo pipefail

log() {
    printf '[entrypoint] %s\n' "$*"
}

wait_for_tcp() {
    local host="$1"
    local port="$2"
    local label="$3"
    local timeout="${WAIT_FOR_SERVICES_TIMEOUT:-60}"
    local started_at

    started_at="$(date +%s)"
    log "Esperando ${label} en ${host}:${port}..."

    while ! (echo >"/dev/tcp/${host}/${port}") >/dev/null 2>&1; do
        if (( "$(date +%s)" - started_at >= timeout )); then
            log "Tiempo agotado esperando ${label}."
            return 1
        fi
        sleep 2
    done

    log "${label} disponible."
}

if [[ "${WAIT_FOR_DB:-1}" == "1" ]]; then
    wait_for_tcp "${POSTGRES_HOST:-db}" "${POSTGRES_PORT:-5432}" "PostgreSQL"
fi

if [[ "${WAIT_FOR_REDIS:-1}" == "1" ]]; then
    wait_for_tcp "${REDIS_HOST:-redis}" "${REDIS_PORT:-6379}" "Redis"
fi

if (( $# == 0 )); then
    set -- celery --app water_monitor worker --loglevel=INFO
fi

log "Ejecutando: $*"
exec "$@"
