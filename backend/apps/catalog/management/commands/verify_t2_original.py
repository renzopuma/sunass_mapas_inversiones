"""Verifica G1-G3 de una versión T2 ya cargada (ver `apps/catalog/t2_verificacion.py`). Solo lectura."""

from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from apps.catalog import t2_verificacion as V
from apps.catalog.management.commands.import_t2_original import DEFAULT_N15_MAP, DEFAULT_T2_ZIP
from apps.catalog.models import T2Version


class Command(BaseCommand):
    help = "Ejecuta las verificaciones G1-G3 sobre una versión T2 y escribe el resultado como JSON."

    def create_parser(self, prog_name, subcommand, **kwargs):
        # Django registra su propio --version; aquí --version es el id de la versión T2 (se resuelve el conflicto).
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser):
        parser.add_argument("--version", dest="version", default=None, help="Por defecto, la versión más reciente.")
        parser.add_argument("--zip", dest="zip_path", type=Path, default=DEFAULT_T2_ZIP)
        parser.add_argument("--ccpp-zip", dest="ccpp_zip", type=Path, required=True)
        parser.add_argument("--n15-map", dest="n15_map", type=Path, default=DEFAULT_N15_MAP)
        parser.add_argument("--salida", type=Path, default=None, help="Archivo JSON de salida (además de stdout).")
        parser.add_argument("--grupos", default="g1,g2,g3", help="Subconjunto: g1,g2,g3,g3b,res,hash,huecos,iou15")

    def handle(self, *args, **options):
        version = options["version"] or (T2Version.objects.order_by("-creado_en").values_list("id", flat=True).first())
        if not version:
            raise CommandError("no hay versiones T2 cargadas")
        grupos = set(options["grupos"].split(","))
        out: dict = {"version": version}
        with connection.cursor() as cur:
            art = None
            if "g1" in grupos:
                r = V.g1(cur, version, options["zip_path"], options["n15_map"])
                art = r.pop("_artifact")
                out["G1"] = r
            if "g2" in grupos:
                out["G2"] = V.g2(cur, version, art)
            if "huecos" in grupos or "iou15" in grupos:
                art = art or V.read_artifact(options["zip_path"])
            if "huecos" in grupos:
                out["G2_huecos_nacionales"] = V.g2_huecos_nacionales(cur, version, art)
            if "iou15" in grupos:
                out["N1_5_fidelidad_runner_informativo"] = V.n15_runner_fidelidad(cur, version, art)
            if "res" in grupos:
                out["G2_residual_regiones"] = V.region_residuals(cur, version)
            if "g3" in grupos:
                out["G3"] = V.g3(cur, version, options["zip_path"], options["ccpp_zip"])
            if "hash" in grupos:
                out["G4_hashes"] = V.g4_hashes(cur, version)
            if "g3b" in grupos:
                out["G3_bordes"] = V.g3_bordes(cur, version, options["ccpp_zip"])
        texto = json.dumps(out, indent=1, default=str, ensure_ascii=False)
        if options["salida"]:
            options["salida"].write_text(texto, encoding="utf-8")
        self.stdout.write(texto)
