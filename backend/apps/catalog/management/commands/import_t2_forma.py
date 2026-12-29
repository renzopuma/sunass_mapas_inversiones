"""Carga a PostGIS los árboles con forma (`forma_<REGION>.zip`, hojas exactas) en el esquema estricto T2.

Sin derivación ni partición: la geometría de cada nodo es la exacta de sus hojas (`geom == geom_original`).
Es una versión nueva de `t2_version`; no toca las versiones ya cargadas (p. ej. la del runner con Leiden).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from django.conf import settings
from django.contrib.gis.geos import GEOSGeometry
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.catalog.models import T2CcppAssignment, T2Leaf, T2Node, T2Version
from apps.catalog.management.commands.import_t2_original import _assignment_rows
from apps.catalog.t2_forma.agrupacion_n15_final import validar_jerarquia_final
from apps.catalog.t2_forma.derivacion import (
    OFFICIAL_ORDER,
    aggregate_properties,
    artifact_summary,
    assignments_from_postgis,
    read_ccpp_zip,
)
from apps.catalog.t2_forma.lector_forma import read_forma_dir

REPO_ROOT = Path(settings.REPO_ROOT)
DEFAULT_DIR = Path(os.environ.get("T2_FORMA_DIR", str(REPO_ROOT / "data/local/t2_colab/forma")))
DEFAULT_DEC = Path(os.environ.get("T2_DECISIONES_CSV", str(REPO_ROOT / "data/local/t2_colab/decisiones_t2.csv")))
DEFAULT_CCPP = Path(os.environ.get("T2_CCPP_ZIP", str(REPO_ROOT / "data/local/t2_colab/t2_paquete.zip")))


def _geos(g):
    from shapely.wkb import dumps
    return GEOSGeometry(memoryview(dumps(g)), srid=4326)


class Command(BaseCommand):
    help = "Carga los árboles con forma (forma_<REGION>.zip) a t2_* como versión nueva."

    def create_parser(self, prog_name, subcommand, **kwargs):
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser):
        parser.add_argument("--dir", dest="dir", type=Path, default=DEFAULT_DIR)
        parser.add_argument("--decisiones", type=Path, default=DEFAULT_DEC)
        parser.add_argument("--ccpp-zip", dest="ccpp_zip", type=Path, default=DEFAULT_CCPP)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--version", dest="version", default=None)

    def handle(self, *args, **o):
        for k in ("dir", "decisiones", "ccpp_zip"):
            if not o[k].exists():
                raise CommandError(f"no existe {k}: {o[k]}")
        try:
            art, hojas = read_forma_dir(o["dir"], o["decisiones"])
            val = validar_jerarquia_final(art)
            ccpp = read_ccpp_zip(o["ccpp_zip"])
        except (OSError, ValueError, KeyError, TypeError, AssertionError) as exc:
            raise CommandError(str(exc)) from exc
        vid = (o["version"] or f"t2-forma-{art.zip_sha256[:16]}").strip()
        if not vid or len(vid) > 100:
            raise CommandError("--version debe tener entre 1 y 100 caracteres")
        summary = artifact_summary(art)
        summary.update(validacion_jerarquia=val, ccpp_input=len(ccpp), hojas=len(hojas))
        if o["dry_run"]:
            self.stdout.write(self.style.WARNING(f"Simulación: {summary}; no se modificó PostGIS."))
            return
        try:
            with transaction.atomic():
                version, created = T2Version.objects.get_or_create(id=vid, defaults={
                    "zip_sha256": art.zip_sha256,
                    "umbrales": {"urbana": ">=15000", "pequeña_ciudad": ">=2000 y <15000", "otros": "<2000 o sin dato"},
                    "notas": "T2 FORMA: hojas exactas, Ward con forma λ=0,3 sin refinar; geom == geom_original; "
                             "N1.5 = prof. 4, N2 = terminales; sin derivación."})
                if not created and version.zip_sha256 != art.zip_sha256:
                    raise CommandError(f"la versión {vid!r} ya existe con otro SHA-256; use otro --version")
                T2CcppAssignment.objects.filter(version_id=vid).delete()
                T2Leaf.objects.filter(version_id=vid).delete()
                T2Node.objects.filter(version_id=vid).delete()
                rows = [T2Node(version=version, id=n.id, nivel=n.nivel, padre_id=n.padre_id, prof_origen=n.prof_origen,
                               es_terminal_promovido=n.es_terminal_promovido, geom_original=_geos(n.geom_original),
                               geom=_geos(n.geom), propiedades=n.propiedades) for n in art.all_nodes()]
                T2Node.objects.bulk_create(rows, batch_size=250)
                T2Leaf.objects.bulk_create([T2Leaf(version=version, id_hoja=h, n2_id=n2, geom=_geos(g))
                                            for h, n2, g in hojas], batch_size=500)
                asig = assignments_from_postgis(connection, vid, ccpp, art.hoja_n2)
                aggregate_properties(art, asig)
                # Población oficial = la reportada por el censo (`pob_obs`: CCPP + distritos sin CCPP), sin imputados.
                # La suma de CCPP asignados queda aparte en `pob_ccpp`.
                for n in art.all_nodes():
                    n.propiedades["pob_ccpp"] = n.propiedades["pob"]
                    n.propiedades["pob"] = int(n.propiedades.get("pob_obs") or 0)
                T2CcppAssignment.objects.bulk_create(_assignment_rows(version, asig), batch_size=500)
                # Actualización masiva (un UPDATE ... FROM VALUES por bloque) en vez de uno por nodo.
                nodos = list(art.all_nodes())
                with connection.cursor() as cur:
                    for i in range(0, len(nodos), 1000):
                        bloque = nodos[i:i + 1000]
                        cur.execute(
                            "UPDATE t2_nodo t SET propiedades = v.p::jsonb FROM (VALUES "
                            + ",".join(["(%s,%s,%s)"] * len(bloque))
                            + ") AS v(nivel, id, p) WHERE t.version_id = %s AND t.nivel = v.nivel AND t.id = v.id",
                            [x for n in bloque for x in (n.nivel, n.id, json.dumps(n.propiedades))] + [vid],
                        )
        except CommandError:
            raise
        except Exception as exc:
            raise CommandError(f"carga T2 forma fallida: {exc}") from exc
        c = summary["counts"]
        self.stdout.write(self.style.SUCCESS(
            f"T2 forma: versión={vid}, macro={c['macro']}, region={c['region']}, N1={c['n1']}, N1.5={c['n1_5']}, "
            f"N2={c['n2']}, hojas={len(hojas)}, CCPP={len(ccpp)}"))
