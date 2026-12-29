"""Orquestación de la carga de interrupciones a PostGIS (idempotente y reanudable).

Flujo:
 1. Paginación por llave (``objectid > último``) de atributos SIN geometría.
 2. Cada página se normaliza (``build_event``) y se upsertea en una transacción.
 3. Se crean/actualizan sectores y, al final, se descarga la geometría UNA vez por
    sector (solo del evento más reciente del sector) en lotes de ``objectIds``.
 4. Se recalcula la duración de los eventos abiertos (dependen de "ahora").
"""

from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any

from django.contrib.gis.geos import GEOSGeometry, MultiPolygon
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.utils import timezone

from apps.catalog.interrupciones import UTC, build_event, compute_duration
from apps.catalog.interrupciones_client import ArcGISClient
from apps.catalog.models import InterrupcionCarga, InterrupcionSector, InterrupcionServicio
from apps.catalog.t2 import normalize_multipolygon

logger = logging.getLogger(__name__)

IMPORT_VERSION = "interrupciones-v1"
DEFAULT_SIMPLIFY_DEG = 0.0001  # ~11 m en el ecuador; ver informe (mide 9,7x menos bytes)
DURATION_FLAGS = frozenset(
    {
        "conexiones_nulas",
        "inicio_futuro",
        "abierta_sin_fin_estimado",
        "duracion_negativa",
        "horas_discrepantes",
        "duracion_desde_horas_reportadas",
        "sin_fin_estimado",
        "duracion_extrema",
    }
)
EVENT_UPDATE_FIELDS = [
    "globalid", "codigo", "ods", "eps_raw", "eps_normalizada", "departamento", "provincia",
    "distrito", "localidad", "sector_nombre", "cod_sector", "sector", "conexiones_afectadas",
    "tipo", "servicio", "motivo_raw", "detalle_motivo", "clasificacion_raw", "categoria_motivo",
    "fecha_inicio", "fecha_fin_estimada", "fecha_registro", "situacion", "estado", "fuente",
    "verificado", "horas_reportadas", "duracion_horas", "duracion_abierta",
    "impacto_conexiones_hora", "calidad_flags", "derivado_at", "source_created_at",
    "source_last_edit", "source_url", "downloaded_at", "import_version", "carga",
]


def arcgis_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def build_where(*, after_objectid: int | None, edited_since: datetime | None) -> str:
    conds = []
    if after_objectid is not None:
        conds.append(f"objectid > {int(after_objectid)}")
    if edited_since is not None:
        conds.append(f"last_edited_date >= timestamp '{arcgis_timestamp(edited_since)}'")
    return " AND ".join(conds) or "1=1"


def _event_to_model_kwargs(ev: dict[str, Any], *, now, carga, source_url) -> dict[str, Any]:
    data = {k: v for k, v in ev.items() if k != "sector_clave"}
    data.update(derivado_at=now, downloaded_at=now, import_version=IMPORT_VERSION,
                source_url=source_url, carga=carga)
    return data


def _ensure_sectors(events: list[dict[str, Any]]) -> dict[tuple[str, str], InterrupcionSector]:
    keys = {(e["eps_normalizada"], e["sector_clave"]) for e in events if e["sector_clave"]}
    if not keys:
        return {}
    existing = {
        (s.eps_normalizada, s.clave_sector): s
        for s in InterrupcionSector.objects.filter(
            eps_normalizada__in={k[0] for k in keys}, clave_sector__in={k[1] for k in keys}
        )
    }
    nuevos = []
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for e in events:
        k = (e["eps_normalizada"], e["sector_clave"])
        if e["sector_clave"] and (k not in latest or (e["fecha_inicio"], e["objectid"]) > (latest[k]["fecha_inicio"], latest[k]["objectid"])):
            latest[k] = e
    for k in keys - existing.keys():
        e = latest[k]
        nuevos.append(
            InterrupcionSector(
                eps_normalizada=k[0], clave_sector=k[1], cod_sector=e["cod_sector"],
                nombre=e["sector_nombre"], departamento=e["departamento"],
                provincia=e["provincia"], distrito=e["distrito"],
            )
        )
    if nuevos:
        InterrupcionSector.objects.bulk_create(nuevos, ignore_conflicts=True)
        existing = {
            (s.eps_normalizada, s.clave_sector): s
            for s in InterrupcionSector.objects.filter(
                eps_normalizada__in={k[0] for k in keys}, clave_sector__in={k[1] for k in keys}
            )
        }
    return existing


def _upsert_page(events: list[dict[str, Any]], *, now, carga, source_url, stats: Counter) -> None:
    sectors = _ensure_sectors(events)
    existing = {
        e.objectid: e for e in InterrupcionServicio.objects.filter(objectid__in=[x["objectid"] for x in events])
    }
    to_create, to_update = [], []
    for ev in events:
        sector = sectors.get((ev["eps_normalizada"], ev["sector_clave"])) if ev["sector_clave"] else None
        kwargs = _event_to_model_kwargs(ev, now=now, carga=carga, source_url=source_url)
        kwargs["sector"] = sector
        current = existing.get(ev["objectid"])
        if current is None:
            to_create.append(InterrupcionServicio(**kwargs))
        elif (
            current.source_last_edit == ev["source_last_edit"]
            and current.import_version == IMPORT_VERSION
            and not ev["duracion_abierta"]
        ):
            stats["sin_cambios"] += 1
        else:
            for field, value in kwargs.items():
                setattr(current, field, value)
            to_update.append(current)
    if to_create:
        InterrupcionServicio.objects.bulk_create(to_create)
    if to_update:
        InterrupcionServicio.objects.bulk_update(to_update, EVENT_UPDATE_FIELDS, batch_size=500)
    stats["insertadas"] += len(to_create)
    stats["actualizadas"] += len(to_update)


def polygonal_multipolygon(raw: dict[str, Any]):
    """GeoJSON -> MultiPolygon 4326 válido.

    ``make_valid`` de polígonos con autointersección suele devolver una
    GeometryCollection (polígonos + líneas sueltas): se conservan solo las
    partes poligonales.  Si no queda ninguna, ``ValueError``.
    """
    try:
        return normalize_multipolygon(raw)[0]
    except ValueError:
        pass
    try:
        geom = GEOSGeometry(json.dumps(raw), srid=4326)
        if not geom.valid:
            geom = geom.make_valid()
    except (TypeError, ValueError) as exc:
        raise ValueError(f"geometría GeoJSON inválida: {exc}") from exc
    parts = []
    members = list(geom) if geom.geom_type in {"GeometryCollection", "MultiPolygon"} else [geom]
    for member in members:
        if member.geom_type == "Polygon":
            parts.append(member)
        elif member.geom_type == "MultiPolygon":
            parts.extend(list(member))
    parts = [p for p in parts if not p.empty and p.area > 0]
    if not parts:
        raise ValueError("sin partes poligonales tras reparar la geometría")
    result = MultiPolygon(*parts, srid=4326)
    if not result.valid:
        result = result.buffer(0)
        if result.geom_type == "Polygon":
            result = MultiPolygon(result, srid=4326)
        if result.geom_type != "MultiPolygon" or result.empty or not result.valid:
            raise ValueError("geometría no reparable")
    return result


MAX_GEOMETRY_FALLBACK = 5  # eventos más antiguos del sector que se prueban si el último no trae polígono


def sync_sector_geometries(
    client: ArcGISClient,
    *,
    simplify_deg: float | None,
    geometry_batch: int,
    now,
    stats: Counter,
) -> None:
    """Una geometría por sector: la del evento más reciente (inicio, objectid).

    Si ese evento no trae polígono (o no es reparable) se prueba con el siguiente
    evento más reciente del mismo sector (hasta ``MAX_GEOMETRY_FALLBACK``).
    """
    latest = InterrupcionServicio.objects.filter(sector=OuterRef("pk")).order_by("-fecha_inicio", "-objectid")
    pending = []
    for sector in InterrupcionSector.objects.annotate(
        last_oid=Subquery(latest.values("objectid")[:1]),
        last_start=Subquery(latest.values("fecha_inicio")[:1]),
        last_nombre=Subquery(latest.values("sector_nombre")[:1]),
        last_dep=Subquery(latest.values("departamento")[:1]),
        last_prov=Subquery(latest.values("provincia")[:1]),
        last_dist=Subquery(latest.values("distrito")[:1]),
    ).iterator(chunk_size=500):
        if sector.last_oid is None:
            continue
        # Verificación geográfica: un sector corregido/no confiable no se revierte a la geometría del
        # último evento mientras no haya eventos nuevos (ver geo_sectores_interrupciones).
        congelado = (
            sector.geometria_estado in ("corregida_por_evento_anterior", "no_confiable")
            and sector.geometria_ultimo_evento_evaluado == sector.last_oid
        )
        stale = not congelado and (
            sector.geometry is None
            or sector.geometry_event_start is None
            or (sector.last_start, sector.last_oid) > (sector.geometry_event_start, sector.geometry_objectid or 0)
        )
        if stale:
            pending.append(sector)
    stats["sectores_pendientes_geometria"] = len(pending)

    # metadatos descriptivos siempre del evento más reciente
    for sector in pending:
        sector.nombre, sector.departamento = sector.last_nombre or "", sector.last_dep or ""
        sector.provincia, sector.distrito = sector.last_prov or "", sector.last_dist or ""

    remaining = pending
    for rank in range(MAX_GEOMETRY_FALLBACK + 1):
        if not remaining:
            break
        candidates = {}
        for sector in remaining:
            if rank == 0:
                candidates[sector.pk] = (sector.last_oid, sector.last_start)
            else:
                ev = (
                    InterrupcionServicio.objects.filter(sector=sector)
                    .order_by("-fecha_inicio", "-objectid")
                    .values_list("objectid", "fecha_inicio")[rank : rank + 1]
                )
                if ev:
                    cand = tuple(ev[0])
                    cur = (sector.geometry_event_start, sector.geometry_objectid or 0)
                    if sector.geometry is not None and cur[0] is not None and (cand[1], cand[0]) <= cur:
                        continue  # nunca reemplazar por un evento más antiguo que el ya guardado
                    candidates[sector.pk] = cand
        by_pk = {s.pk: s for s in remaining}
        resolved = set()
        ordered = list(candidates.items())
        for i in range(0, len(ordered), geometry_batch):
            chunk = ordered[i : i + geometry_batch]
            geoms = client.fetch_geometries([oid for _, (oid, _s) in chunk], simplify_deg)
            for pk, (oid, start) in chunk:
                sector = by_pk[pk]
                raw = geoms.get(oid)
                geometry = None
                if raw is not None:
                    try:
                        geometry = polygonal_multipolygon(raw)
                    except ValueError as exc:
                        logger.warning("geometría inválida objectid=%s: %s", oid, exc)
                if geometry is None:
                    continue
                resolved.add(pk)
                sector.geometry = geometry
                sector.geometry_objectid = oid
                sector.geometry_event_start = start
                sector.geometry_simplify_deg = simplify_deg or None
                sector.geometry_fetched_at = now
                sector.geometria_estado = "no_verificada"  # geometría nueva: requiere verificarse de nuevo
                sector.geometria_metodo = ""
                sector.geometria_ultimo_evento_evaluado = None
                sector.save()
                stats["sectores_geometria_descargada"] += 1
                if rank:
                    stats["sectores_geometria_de_evento_anterior"] += 1
        remaining = [s for s in remaining if s.pk not in resolved]
    for sector in remaining:  # sin ningún polígono utilizable: solo metadatos
        stats["sectores_sin_geometria_utilizable"] += 1
        sector.save(update_fields=["nombre", "departamento", "provincia", "distrito", "updated_at"])



def recompute_open_events(*, now, since) -> int:
    """Los eventos abiertos dependen de "ahora": se recalcula su duración."""
    qs = InterrupcionServicio.objects.filter(duracion_abierta=True).exclude(derivado_at__gte=since)
    batch, total = [], 0
    for ev in qs.iterator(chunk_size=1000):
        dur = compute_duration(
            ev.fecha_inicio, ev.fecha_fin_estimada, abierta=True,
            horas_reportadas=ev.horas_reportadas, conexiones=ev.conexiones_afectadas, now=now,
        )
        ev.duracion_horas = dur["duracion_horas"]
        ev.impacto_conexiones_hora = dur["impacto_conexiones_hora"]
        ev.calidad_flags = sorted((set(ev.calidad_flags) - DURATION_FLAGS) | set(dur["flags"]))
        ev.derivado_at = now
        batch.append(ev)
        if len(batch) >= 1000:
            InterrupcionServicio.objects.bulk_update(
                batch, ["duracion_horas", "impacto_conexiones_hora", "calidad_flags", "derivado_at"]
            )
            total += len(batch)
            batch = []
    if batch:
        InterrupcionServicio.objects.bulk_update(
            batch, ["duracion_horas", "impacto_conexiones_hora", "calidad_flags", "derivado_at"]
        )
        total += len(batch)
    return total


def run_import(
    client: ArcGISClient,
    *,
    desde: datetime,
    hasta: datetime | None,
    dry_run: bool,
    batch_size: int,
    incremental: bool,
    after_objectid: int | None,
    with_geometry: bool,
    simplify_deg: float | None,
    geometry_batch: int,
    max_pages: int | None = None,
    log=lambda msg: None,
) -> dict[str, Any]:
    started = timezone.now()
    now = started
    stats: Counter = Counter()
    discards: Counter = Counter()
    discard_samples: dict[str, list[int]] = defaultdict(list)
    flag_counts: Counter = Counter()
    eps_por_anio: dict[int, set[str]] = defaultdict(set)
    eventos_por_anio: Counter = Counter()
    max_inicio: datetime | None = None
    sector_keys: set[tuple[str, str]] = set()

    edited_since = None
    if incremental:
        last = (
            InterrupcionServicio.objects.exclude(source_last_edit__isnull=True)
            .order_by("-source_last_edit").values_list("source_last_edit", flat=True).first()
        )
        edited_since = last  # None => primera carga completa
    carga = None
    if not dry_run:
        carga = InterrupcionCarga.objects.create(
            source_url=client.layer_url, import_version=IMPORT_VERSION,
            params={
                "desde": desde.isoformat(), "hasta": hasta.isoformat() if hasta else None,
                "batch_size": batch_size, "incremental": incremental,
                "edited_since": edited_since.isoformat() if edited_since else None,
                "after_objectid": after_objectid, "with_geometry": with_geometry,
                "simplify_deg": simplify_deg, "geometry_batch": geometry_batch,
            },
        )

    last_oid = after_objectid
    pages = 0
    status = "OK"
    try:
        while True:
            where = build_where(after_objectid=last_oid, edited_since=edited_since)
            rows = client.fetch_event_page(where, batch_size)
            if not rows:
                break
            pages += 1
            stats["leidas"] += len(rows)
            last_oid = max(int(r["objectid"]) for r in rows)
            events = []
            for attrs in rows:
                ev, reason = build_event(attrs, now=now, desde=desde, hasta=hasta)
                if ev is None:
                    discards[reason] += 1
                    if len(discard_samples[reason]) < 50:
                        discard_samples[reason].append(int(attrs["objectid"]))
                    continue
                events.append(ev)
                flag_counts.update(ev["calidad_flags"])
                year = ev["fecha_inicio"].year
                eventos_por_anio[year] += 1
                if ev["eps_normalizada"]:
                    eps_por_anio[year].add(ev["eps_normalizada"])
                    if ev["sector_clave"]:
                        sector_keys.add((ev["eps_normalizada"], ev["sector_clave"]))
                if max_inicio is None or ev["fecha_inicio"] > max_inicio:
                    max_inicio = ev["fecha_inicio"]
            if events and not dry_run:
                with transaction.atomic():
                    _upsert_page(events, now=now, carga=carga,
                                 source_url=client.layer_url, stats=stats)
            elif events and dry_run:
                known = set(
                    InterrupcionServicio.objects.filter(
                        objectid__in=[e["objectid"] for e in events]
                    ).values_list("objectid", flat=True)
                )
                stats["insertadas"] += sum(e["objectid"] not in known for e in events)
                stats["actualizadas"] += sum(e["objectid"] in known for e in events)
            log(f"página {pages}: leídas={stats['leidas']} último objectid={last_oid}")
            if len(rows) < min(batch_size, 1000):
                break
            if max_pages and pages >= max_pages:
                log("--max-pages alcanzado: carga parcial")
                break

        if not dry_run:
            if with_geometry:
                sync_sector_geometries(client, simplify_deg=simplify_deg,
                                       geometry_batch=geometry_batch, now=now, stats=stats)
            stats["abiertos_recalculados"] = recompute_open_events(now=now, since=started)
    except Exception:
        status = "FAILED"
        raise
    finally:
        summary = _summary(stats, discards, discard_samples, flag_counts, eps_por_anio,
                           eventos_por_anio, max_inicio, sector_keys, pages, client, dry_run)
        if carga is not None:
            carga.status = status
            carga.finished_at = timezone.now()
            carga.summary = summary
            carga.save(update_fields=["status", "finished_at", "summary"])
    return summary


def _summary(stats, discards, samples, flag_counts, eps_por_anio, eventos_por_anio,
             max_inicio, sector_keys, pages, client, dry_run) -> dict[str, Any]:
    return {
        "dry_run": dry_run,
        "paginas": pages,
        "leidas": stats["leidas"],
        "insertadas": stats["insertadas"],
        "actualizadas": stats["actualizadas"],
        "sin_cambios": stats["sin_cambios"],
        "descartadas": dict(discards),
        "descartadas_total": sum(discards.values()),
        "descartadas_objectids_muestra": dict(samples),
        "marcadas_por_flag": dict(sorted(flag_counts.items())),
        "eventos_por_anio": {str(k): v for k, v in sorted(eventos_por_anio.items())},
        "eps_cubiertas_por_anio": {str(k): len(v) for k, v in sorted(eps_por_anio.items())},
        "max_fecha_inicio": max_inicio.isoformat() if max_inicio else None,
        "sectores_distintos_leidos": len(sector_keys),
        "sectores_pendientes_geometria": stats["sectores_pendientes_geometria"],
        "sectores_geometria_descargada": stats["sectores_geometria_descargada"],
        "sectores_geometria_de_evento_anterior": stats["sectores_geometria_de_evento_anterior"],
        "sectores_sin_geometria_utilizable": stats["sectores_sin_geometria_utilizable"],
        "abiertos_recalculados": stats["abiertos_recalculados"],
        "http_requests": client.requests_made,
        "http_bytes": client.bytes_received,
    }
