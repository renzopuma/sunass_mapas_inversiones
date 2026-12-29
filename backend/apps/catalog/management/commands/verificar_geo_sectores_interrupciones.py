"""Verifica la geolocalización de los sectores de interrupciones contra límites de referencia.

Solo lectura sobre ArcGIS (GET .../query); escribe únicamente con ``--aplicar`` y solo en
``catalog_interrupcionsector`` (campos de geometría/estado) y ``catalog_sectorgeorevision``.
Nunca toca las tablas T2.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from apps.catalog.geo_sectores_interrupciones import (
    UMBRAL_DEFECTO,
    cargar_referencia,
    revertir_sector,
    verificar_sectores,
)
from apps.catalog.interrupciones_client import ArcGISClient
from apps.catalog.interrupciones_loader import DEFAULT_SIMPLIFY_DEG
from apps.catalog.models import InterrupcionSector


def obtener_cliente() -> ArcGISClient:
    return ArcGISClient()


def obtener_referencia(cache_dir: str | None = None):
    return cargar_referencia(cache_dir=cache_dir)


class Command(BaseCommand):
    help = (
        "Escalera de resolución por sector: (a) polígono vigente consistente -> ok; (b) polígono consistente más "
        "reciente de otro evento -> corregida_por_evento_anterior; (c) ninguno -> no_confiable. Por defecto no escribe."
    )

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="No escribe (es el comportamiento por defecto).")
        parser.add_argument("--aplicar", action="store_true", help="Escribe estados, geometrías elegidas y revisiones.")
        parser.add_argument("--solo-discrepantes", action="store_true",
                            help="Solo sectores con departamento_discrepante en SectorConciliacion.")
        parser.add_argument("--umbral", type=float, default=UMBRAL_DEFECTO,
                            help="Fracción mínima del polígono dentro del departamento declarado (defecto 0,5).")
        parser.add_argument("--sector-id", type=int, action="append", help="Limita a estos sectores (repetible).")
        parser.add_argument("--referencia-dir", default=None,
                            help="Carpeta de caché de las capas de referencia (se descargan si no existen).")
        parser.add_argument("--simplify-deg", type=float, default=DEFAULT_SIMPLIFY_DEG,
                            help="maxAllowableOffset al pedir geometrías de eventos (igual que el importador).")
        parser.add_argument("--revertir", action="store_true",
                            help="Deshace las revisiones vigentes (de --sector-id, o de todos).")
        parser.add_argument("--json", action="store_true", help="Resumen completo en JSON.")

    def handle(self, *args, **opts):
        if opts["aplicar"] and opts["dry_run"]:
            raise CommandError("--aplicar y --dry-run son excluyentes")
        if opts["revertir"]:
            qs = InterrupcionSector.objects.filter(geo_revisiones__revertida_at__isnull=True).distinct()
            if opts["sector_id"]:
                qs = qs.filter(pk__in=opts["sector_id"])
            total = sum(revertir_sector(s) for s in qs)
            self.stdout.write(f"Revisiones revertidas: {total}")
            return
        ref = obtener_referencia(opts["referencia_dir"]) if opts["referencia_dir"] else obtener_referencia()
        r = verificar_sectores(
            obtener_cliente(), ref, aplicar=opts["aplicar"], solo_discrepantes=opts["solo_discrepantes"],
            umbral=opts["umbral"], sector_ids=opts["sector_id"], simplify_deg=opts["simplify_deg"],
            log=self.stdout.write,
        )
        if opts["json"]:
            self.stdout.write(json.dumps(r, indent=2, ensure_ascii=False, sort_keys=True, default=str))
            return
        self.stdout.write(("APLICADO" if r["aplicado"] else "DRY-RUN (no se escribió nada)")
                          + f": umbral {r['umbral']}, referencia {r['referencia_resumen']}")
        self.stdout.write(f"Sectores evaluados: {r['sectores_evaluados']}; con cambios: {r['cambios']}")
        for estado, n in sorted(r["estados"].items()):
            self.stdout.write(f"  {estado}: {n}")
        for f in r["filas"]:
            if f["estado"] in ("corregida_por_evento_anterior", "no_confiable"):
                self.stdout.write(f"  sector {f['sector_id']}: {f['estado']} ({f['motivo']})")
