"""Conector y persistencia nacional del recurso Detalle de inversiones MEF."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

import requests
from django.contrib.gis.geos import Point
from django.db import transaction
from django.utils import timezone

from apps.core.models import InvestmentChange, InvestmentProject, InvestmentSyncRun


MEF_ENDPOINT = "https://api.datosabiertos.mef.gob.pe/DatosAbiertos/v1/datastore_search"
MEF_RESOURCE_ID = "f9cc4ba0-931a-4b70-86c9-eacbd8c68596"
DEFAULT_PAGE_SIZE = 1000
DEFAULT_TIMEOUT_SECONDS = 60
DEFAULT_RETRIES = 3


class SyncError(RuntimeError):
    """Error controlado durante la descarga o persistencia MEF."""


@dataclass(frozen=True)
class FetchResult:
    records: list[dict[str, Any]]
    pages: int
    records_received: int
    records_without_cui: int
    duplicates_removed: int
    api_total: int | None


def normalize_text(value: Any) -> str:
    return re.sub(r"\s+", " ", "" if value is None else str(value)).strip()


def normalize_cui(value: Any) -> str:
    """Normaliza CUIs numéricos sin perder su valor identificador."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))

    text = normalize_text(value)
    if re.fullmatch(r"\d+\.0+", text):
        return text.split(".", 1)[0]
    return text


def parse_filter(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise SyncError(f"El filtro debe tener formato CAMPO=VALOR: {value!r}")
    key, filter_value = value.split("=", 1)
    key = normalize_text(key)
    filter_value = normalize_text(filter_value)
    if not key or not filter_value:
        raise SyncError(f"El filtro debe tener campo y valor no vacíos: {value!r}")
    return key, filter_value


def build_filters(values: Iterable[str]) -> dict[str, str]:
    filters: dict[str, str] = {}
    for value in values:
        key, filter_value = parse_filter(value)
        if key in filters:
            raise SyncError(f"El filtro {key!r} fue indicado más de una vez.")
        filters[key] = filter_value
    return dict(sorted(filters.items()))


def make_scope_key(resource_id: str, filters: dict[str, str]) -> str:
    filters_json = json.dumps(filters, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    source = f"{resource_id}\n{filters_json}".encode("utf-8")
    return hashlib.sha256(source).hexdigest()


def canonical_record(record: dict[str, Any]) -> dict[str, Any]:
    """Devuelve un registro serializable y estable para calcular su hash."""
    canonical = {str(key): value for key, value in record.items()}
    if "CODIGO_UNICO" in canonical:
        cui = normalize_cui(canonical["CODIGO_UNICO"])
        if cui:
            canonical["CODIGO_UNICO"] = cui
    return canonical


def record_payload(record: dict[str, Any]) -> tuple[str, str]:
    canonical = canonical_record(record)
    payload = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return payload, hashlib.sha256(payload.encode("utf-8")).hexdigest()


def parse_api_total(payload: dict[str, Any]) -> int | None:
    result = payload.get("result")
    if not isinstance(result, dict):
        return None
    value = result.get("include_total")
    if value in (None, ""):
        return None
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return None


def response_json(response: requests.Response, endpoint: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise SyncError(f"El MEF devolvió JSON inválido en {endpoint}.") from exc
    if not isinstance(payload, dict):
        raise SyncError("La respuesta del MEF no tiene el formato esperado.")
    return payload


def _mef_endpoint() -> str:
    try:
        from django.conf import settings

        if settings.configured:
            return getattr(settings, "MEF_ENDPOINT", MEF_ENDPOINT)
    except Exception:
        pass
    return MEF_ENDPOINT


def fetch_page(
    session: requests.Session,
    *,
    resource_id: str,
    filters: dict[str, str],
    offset: int,
    limit: int,
    timeout_seconds: int,
    retries: int,
) -> tuple[list[dict[str, Any]], int | None]:
    params = {
        "resource_id": resource_id,
        "offset": str(offset),
        "limit": str(limit),
        "include_total": "true",
    }
    if filters:
        params["filters"] = json.dumps(filters, ensure_ascii=False, separators=(",", ":"))

    endpoint = _mef_endpoint()
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            response = session.get(endpoint, params=params, timeout=timeout_seconds)
            if response.status_code == 429 or response.status_code >= 500:
                response.raise_for_status()
            response.raise_for_status()
            payload = response_json(response, endpoint)
            records = payload.get("records", [])
            if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
                raise SyncError("La respuesta del MEF no contiene una lista válida en records.")
            return records, parse_api_total(payload)
        except SyncError:
            raise
        except requests.RequestException as exc:
            last_error = exc
            if attempt < retries:
                continue

    raise SyncError(
        f"No se pudo consultar el MEF después de {retries} intento(s): {last_error}"
    ) from last_error


def fetch_all_records(
    session: requests.Session,
    *,
    resource_id: str = MEF_RESOURCE_ID,
    filters: dict[str, str] | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    retries: int = DEFAULT_RETRIES,
) -> FetchResult:
    if limit <= 0:
        raise SyncError("--limit debe ser mayor que cero.")
    if retries <= 0:
        raise SyncError("--retries debe ser mayor que cero.")

    normalized_filters = filters or {}
    offset = 0
    pages = 0
    records_received = 0
    records_without_cui = 0
    records_by_cui: dict[str, dict[str, Any]] = {}
    api_total: int | None = None

    while True:
        page, page_total = fetch_page(
            session,
            resource_id=resource_id,
            filters=normalized_filters,
            offset=offset,
            limit=limit,
            timeout_seconds=timeout_seconds,
            retries=retries,
        )
        pages += 1
        records_received += len(page)
        if page_total is not None:
            api_total = page_total

        for record in page:
            cui = normalize_cui(record.get("CODIGO_UNICO"))
            if not cui:
                records_without_cui += 1
                continue
            records_by_cui[cui] = canonical_record(record)

        if not page or (api_total is not None and offset + len(page) >= api_total) or len(page) < limit:
            break
        offset += len(page)

    return FetchResult(
        records=list(records_by_cui.values()),
        pages=pages,
        records_received=records_received,
        records_without_cui=records_without_cui,
        duplicates_removed=records_received - records_without_cui - len(records_by_cui),
        api_total=api_total,
    )


def first_value(record: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = record.get(key)
        if value not in (None, ""):
            return value
    return None


def text_value(record: dict[str, Any], *keys: str) -> str:
    value = first_value(record, *keys)
    return normalize_text(value) if value is not None else ""


def decimal_value(record: dict[str, Any], *keys: str) -> Decimal | None:
    value = first_value(record, *keys)
    if value in (None, ""):
        return None
    cleaned = re.sub(r"[^0-9,.-]", "", str(value)).replace(",", "")
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None


def float_value(record: dict[str, Any], *keys: str) -> float | None:
    value = first_value(record, *keys)
    if value in (None, ""):
        return None
    cleaned = str(value).strip().replace("%", "").replace(",", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def date_value(record: dict[str, Any], *keys: str) -> date | None:
    value = first_value(record, *keys)
    if value in (None, ""):
        return None
    value = str(value).strip().split("T", 1)[0]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def point_value(record: dict[str, Any]) -> tuple[float | None, float | None, Point | None]:
    lat = float_value(record, "LATITUD", "LATITUDE", "latitud", "latitude")
    lon = float_value(record, "LONGITUD", "LONGITUDE", "longitud", "longitude")
    if lat is None or lon is None or (lat == 0 and lon == 0) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return lat, lon, None
    return lat, lon, Point(lon, lat, srid=4326)


def fetch_snapshot(
    session: requests.Session,
    *,
    resource_id: str = MEF_RESOURCE_ID,
    filters: dict[str, str] | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    retries: int = DEFAULT_RETRIES,
) -> FetchResult:
    """Descarga el snapshot paginado del recurso MEF."""
    return fetch_all_records(
        session,
        resource_id=resource_id,
        filters=filters or {},
        limit=limit,
        timeout_seconds=timeout_seconds,
        retries=retries,
    )


def _project_defaults(
    record: dict[str, Any], *, run: InvestmentSyncRun | None = None, payload_hash: str = ""
) -> dict[str, Any]:
    lat, lon, geometry = point_value(record)

    presupuesto_planificado = decimal_value(
        record,
        "PRESUPUESTO_PLANIFICADO",
        "PIM",
        "PIM_ANIO_ACTUAL",
        "PIM_ANUAL",
        "PIM_TOTAL",
        "PIA",
        "PIA_ANIO_ACTUAL",
    )

    presupuesto_ejecutado = decimal_value(
        record,
        "PRESUPUESTO_EJECUTADO",
        "DEVENGADO",
        "MONTO_DEVENGADO",
        "DEVENGADO_ACUMULADO",
        "DEVENGUE",
    )
    if presupuesto_ejecutado is None:
        dev_ant = decimal_value(record, "DEVEN_ACUMUL_ANIO_ANT", "DEV_ACUMULADO_ANIO_ANT")
        dev_act = decimal_value(record, "DEV_ANIO_ACTUAL", "DEV_ACTUAL")
        if dev_ant is not None or dev_act is not None:
            presupuesto_ejecutado = (dev_ant or Decimal("0")) + (dev_act or Decimal("0"))

    costo_actualizado = decimal_value(record, "COSTO_ACTUALIZADO", "COSTO DE INVERSION ACTUALIZADO")

    avance_ejecucion = float_value(record, "AVANCE_EJECUCION", "AVANCE DE EJECUCION")
    if avance_ejecucion is not None:
        if avance_ejecucion < 0.0:
            avance_ejecucion = 0.0
        elif avance_ejecucion > 100.0:
            if costo_actualizado and costo_actualizado > Decimal("0") and presupuesto_ejecutado is not None and presupuesto_ejecutado >= Decimal("0"):
                avance_ejecucion = float(min(Decimal("100"), (presupuesto_ejecutado / costo_actualizado) * Decimal("100")))
            else:
                avance_ejecucion = 100.0

    return {
        "codigo_snip": text_value(record, "CODIGO_SNIP", "SNIP"),
        "nombre": text_value(record, "NOMBRE_INVERSION", "NOMBRE", "NOMBRE DEL PROYECTO"),
        "descripcion": text_value(record, "DESCRIPCION", "DESCRIPCIÓN"),
        "nivel": text_value(record, "NIVEL"),
        "entidad": text_value(record, "ENTIDAD", "PLIEGO"),
        "funcion": text_value(record, "FUNCION", "FUNCIÓN"),
        "sector": text_value(record, "SECTOR"),
        "subsector": text_value(record, "SUBSECTOR"),
        "tipo_intervencion": text_value(record, "TIPO_INTERVENCION", "TIPO DE INVERSION"),
        "estado": text_value(record, "ESTADO", "SITUACION", "SITUACIÓN"),
        "departamento": text_value(record, "DEPARTAMENTO"),
        "provincia": text_value(record, "PROVINCIA"),
        "distrito": text_value(record, "DISTRITO"),
        "ubigeo": text_value(record, "UBIGEO"),
        "latitud": lat,
        "longitud": lon,
        "geometry": geometry,
        "presupuesto_planificado": presupuesto_planificado,
        "presupuesto_ejecutado": presupuesto_ejecutado,
        "costo_actualizado": costo_actualizado,
        "avance_ejecucion": avance_ejecucion,
        "fecha_inicio": date_value(record, "FECHA_INICIO", "FECHA DE INICIO"),
        "fecha_fin": date_value(record, "FECHA_FIN", "FECHA DE TERMINO", "FECHA_TERMINO"),
        "active": True,
        "payload_hash": payload_hash,
        "raw_payload": record,
        "last_run": run,
        "last_seen_at": timezone.now(),
        "updated_at": timezone.now(),
    }


def normalize_mef_record(
    record: dict[str, Any], *, run: InvestmentSyncRun | None = None, payload_hash: str = ""
) -> dict[str, Any]:
    """Alias público para normalización de registros MEF."""
    return _project_defaults(record, run=run, payload_hash=payload_hash)


def persist_snapshot(
    fetch_result: FetchResult,
    *,
    resource_id: str = MEF_RESOURCE_ID,
    filters: dict[str, str] | None = None,
    scope_key: str | None = None,
    allow_empty: bool = False,
) -> InvestmentSyncRun:
    """Persiste un snapshot con upsert por lotes e historial de cambios."""
    filters = dict(filters or {})
    scope_key = scope_key or make_scope_key(resource_id, filters)
    if not fetch_result.records and fetch_result.api_total != 0 and not allow_empty:
        raise SyncError(
            "El MEF respondió sin registros sin confirmar total cero; no se modificó la base."
        )

    run = InvestmentSyncRun.objects.create(
        resource_id=resource_id,
        scope_key=scope_key,
        filters=filters,
        api_total=fetch_result.api_total,
        records_received=fetch_result.records_received,
        records_synced=len(fetch_result.records),
        records_without_cui=fetch_result.records_without_cui,
        duplicates_removed=fetch_result.duplicates_removed,
    )
    try:
        with transaction.atomic():
            existing = {
                project.codigo_inversion: project
                for project in InvestmentProject.objects.filter(scope_key=scope_key)
            }
            now = timezone.now()
            seen: set[str] = set()
            to_create: list[InvestmentProject] = []
            to_update: list[InvestmentProject] = []
            changes: list[InvestmentChange] = []
            inserted = updated = reactivated = unchanged = 0
            update_fields = [
                "codigo_snip", "nombre", "descripcion", "nivel", "entidad", "funcion", "sector",
                "subsector", "tipo_intervencion", "estado", "departamento", "provincia", "distrito",
                "ubigeo", "latitud", "longitud", "geometry", "presupuesto_planificado",
                "presupuesto_ejecutado", "costo_actualizado", "avance_ejecucion", "fecha_inicio",
                "fecha_fin", "active", "payload_hash", "raw_payload", "last_run", "last_seen_at",
                "updated_at",
            ]

            for record in fetch_result.records:
                cui = normalize_cui(first_value(record, "CODIGO_UNICO", "CUI", "CODIGO UNICO"))
                if not cui:
                    continue
                seen.add(cui)
                _payload, payload_hash = record_payload(record)
                defaults = _project_defaults(record, run=run, payload_hash=payload_hash)
                defaults["raw_payload"] = canonical_record(record)
                previous = existing.get(cui)
                if previous is None:
                    to_create.append(InvestmentProject(scope_key=scope_key, codigo_inversion=cui, **defaults))
                    inserted += 1
                    continue

                was_active = previous.active
                previous_hash = previous.payload_hash
                for field, value in defaults.items():
                    setattr(previous, field, value)
                to_update.append(previous)
                if previous_hash == payload_hash and was_active:
                    unchanged += 1
                else:
                    change_type = "reactivated" if not was_active else "updated"
                    if change_type == "reactivated":
                        reactivated += 1
                    else:
                        updated += 1
                    changes.append(
                        InvestmentChange(
                            run=run,
                            project=previous,
                            change_type=change_type,
                            previous_hash=previous_hash,
                            new_hash=payload_hash,
                        )
                    )

            InvestmentProject.objects.bulk_create(to_create, batch_size=1000)
            changes.extend(
                InvestmentChange(run=run, project=project, change_type="inserted", new_hash=project.payload_hash)
                for project in to_create
            )
            InvestmentProject.objects.bulk_update(to_update, update_fields, batch_size=1000)

            inactive = [project for cui, project in existing.items() if project.active and cui not in seen]
            for project in inactive:
                project.active = False
                project.updated_at = now
                project.last_run = run
                changes.append(
                    InvestmentChange(
                        run=run,
                        project=project,
                        change_type="deactivated",
                        previous_hash=project.payload_hash,
                    )
                )
            InvestmentProject.objects.bulk_update(inactive, ["active", "updated_at", "last_run"], batch_size=1000)
            InvestmentChange.objects.bulk_create(changes, batch_size=1000)

            run.finished_at = timezone.now()
            run.status = InvestmentSyncRun.Status.SUCCESS
            run.inserted = inserted
            run.updated = updated
            run.reactivated = reactivated
            run.unchanged = unchanged
            run.deactivated = len(inactive)
            run.save(update_fields=[
                "finished_at", "status", "inserted", "updated", "reactivated", "unchanged", "deactivated"
            ])
    except Exception as exc:
        run.status = InvestmentSyncRun.Status.FAILED
        run.error_message = str(exc)[:500]
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "error_message", "finished_at"])
        raise
    return run
