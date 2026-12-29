"""Importa interrupciones del servicio (SUNASS, ArcGIS FeatureServer) a PostGIS.

Solo lectura contra la fuente (``query`` por GET).  Idempotente: upsert por
``objectid``/``globalid``.  Reanudable con ``--desde-objectid`` o ``--incremental``.
Ver ``docs/qa/informe_interrupciones_sunass.md``.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from django.core.management.base import BaseCommand, CommandError

from apps.catalog.interrupciones import DATA_START, UTC
from apps.catalog.interrupciones_client import DEFAULT_URL, MAX_RECORD_COUNT, ArcGISClient, ArcGISError
from apps.catalog.interrupciones_loader import DEFAULT_SIMPLIFY_DEG, run_import


def make_client(url: str, retries: int) -> ArcGISClient:
    """Punto único de creación del cliente HTTP (los tests lo sustituyen)."""
    return ArcGISClient(url, retries=retries)


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CommandError(f"Fecha inválida {value!r}; use YYYY-MM-DD.") from exc


class Command(BaseCommand):
    help = (
        "Importa interrupciones de servicio de SUNASS a PostGIS (solo lectura sobre la fuente; "
        "geometría una vez por sector)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--desde", default=DATA_START.date().isoformat(),
                            help="Fecha mínima de inicio del evento (YYYY-MM-DD). Por defecto 2024-01-01.")
        parser.add_argument("--hasta", default=None, help="Fecha máxima de inicio, inclusive (YYYY-MM-DD).")
        parser.add_argument("--dry-run", action="store_true", help="Lee y resume sin escribir en la BD.")
        parser.add_argument("--batch-size", type=int, default=MAX_RECORD_COUNT,
                            help=f"Filas por página/transacción (1-{MAX_RECORD_COUNT}).")
        parser.add_argument("--incremental", action="store_true",
                            help="Solo registros con last_edited_date >= máximo ya cargado.")
        parser.add_argument("--desde-objectid", type=int, default=None,
                            help="Reanuda leyendo objectid > N.")
        parser.add_argument("--url", default=DEFAULT_URL, help="URL de la capa FeatureServer.")
        parser.add_argument("--retries", type=int, default=4, help="Reintentos de red por consulta.")
        parser.add_argument("--no-geometry", action="store_true", help="No descarga geometrías de sectores.")
        parser.add_argument("--simplify-deg", type=float, default=DEFAULT_SIMPLIFY_DEG,
                            help="maxAllowableOffset en grados para la geometría (0 = resolución completa).")
        parser.add_argument("--geometry-batch", type=int, default=100,
                            help="objectIds por consulta de geometría.")
        parser.add_argument("--max-pages", type=int, default=None, help="Límite de páginas (pruebas).")
        parser.add_argument("--json", action="store_true", help="Imprime el resumen como JSON.")

    def handle(self, *args, **opts):
        desde_d = _date(opts["desde"])
        hasta_d = _date(opts["hasta"]) if opts["hasta"] else None
        if hasta_d and hasta_d < desde_d:
            raise CommandError("--hasta no puede ser anterior a --desde.")
        if not 1 <= opts["batch_size"] <= MAX_RECORD_COUNT:
            raise CommandError(f"--batch-size debe estar entre 1 y {MAX_RECORD_COUNT}.")
        if opts["geometry_batch"] < 1 or opts["geometry_batch"] > 200:
            raise CommandError("--geometry-batch debe estar entre 1 y 200.")
        if opts["simplify_deg"] < 0:
            raise CommandError("--simplify-deg no puede ser negativo.")

        desde = datetime(desde_d.year, desde_d.month, desde_d.day, tzinfo=UTC)
        hasta = (
            datetime(hasta_d.year, hasta_d.month, hasta_d.day, tzinfo=UTC) + timedelta(days=1) - timedelta(microseconds=1)
            if hasta_d else None
        )
        client = make_client(opts["url"], opts["retries"])
        try:
            summary = run_import(
                client,
                desde=desde,
                hasta=hasta,
                dry_run=opts["dry_run"],
                batch_size=opts["batch_size"],
                incremental=opts["incremental"],
                after_objectid=opts["desde_objectid"],
                with_geometry=not opts["no_geometry"],
                simplify_deg=opts["simplify_deg"] or None,
                geometry_batch=opts["geometry_batch"],
                max_pages=opts["max_pages"],
                log=lambda msg: self.stderr.write(msg),
            )
        except ArcGISError as exc:
            raise CommandError(f"Fallo de red/fuente: {exc}") from exc
        self._print(summary, as_json=opts["json"])

    def _print(self, s, *, as_json: bool) -> None:
        if as_json:
            self.stdout.write(json.dumps(s, ensure_ascii=False, indent=2))
            return
        w = self.stdout.write
        w(self.style.WARNING("SIMULACIÓN: no se escribió en la BD.") if s["dry_run"]
          else self.style.SUCCESS("Carga de interrupciones completada."))
        w(f"Filas leídas: {s['leidas']} (páginas: {s['paginas']})")
        w(f"Insertadas: {s['insertadas']} | Actualizadas: {s['actualizadas']} | Sin cambios: {s['sin_cambios']}")
        w(f"Descartadas: {s['descartadas_total']} {s['descartadas']}")
        w(f"Marcadas por flag de calidad: {s['marcadas_por_flag']}")
        w(f"Eventos por año: {s['eventos_por_anio']}")
        w(f"EPS cubiertas por año: {s['eps_cubiertas_por_anio']}")
        w(f"Fecha máxima de inicio: {s['max_fecha_inicio']}")
        w(
            f"Sectores: leídos={s['sectores_distintos_leidos']} "
            f"geometrías descargadas={s['sectores_geometria_descargada']} "
            f"de evento anterior={s['sectores_geometria_de_evento_anterior']} "
            f"sin geometría utilizable={s['sectores_sin_geometria_utilizable']}"
        )
        w(f"Eventos abiertos recalculados: {s['abiertos_recalculados']}")
        w(f"HTTP: {s['http_requests']} consultas, {s['http_bytes'] / 1e6:.1f} MB")
