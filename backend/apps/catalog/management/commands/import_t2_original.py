"""Import the original T2 runner ZIP into the strict PostGIS contract."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from django.conf import settings
from django.contrib.gis.geos import GEOSGeometry
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from shapely.wkb import loads as load_wkb

from apps.catalog.models import T2CcppAssignment, T2Node, T2Version
from apps.catalog.t2_forma.agrupacion_n15_final import (
    aplicar_agrupacion_n15,
    leer_mapa_n15,
    validar_jerarquia_final,
)
from apps.catalog.t2_forma.derivacion import (
    CcppAssignment,
    aggregate_properties,
    artifact_summary,
    assignments_from_postgis,
    derive_geometries,
    read_artifact,
    read_ccpp_zip,
)


REPO_ROOT = Path(settings.REPO_ROOT)
DEFAULT_T2_ZIP = Path(os.environ.get("T2_ZIP", str(REPO_ROOT / "data/local/t2_colab/resultados_T2.zip")))
DEFAULT_CCPP_ZIP = Path(os.environ.get("T2_CCPP_ZIP", str(REPO_ROOT / "data/local/t2_colab/t2_paquete.zip")))
DEFAULT_N15_MAP = Path(os.environ.get("T2_N15_MAP", str(REPO_ROOT / "data/local/t2_colab/n2_a_n15_final.csv")))


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _geos(geometry):
    # memoryview: GEOSGeometry interpreta `bytes` como texto (HEX/WKT); un buffer binario se lee como WKB.
    return GEOSGeometry(memoryview(bytes(geometry.wkb)), srid=4326)


def _geos_original(node):
    if node.nivel == "n1_5":
        # N1.5 final (D16): unión de N2, sin geometría en el ZIP -> geom_original NULL.
        return None
    # Keep the source WKB for an already-MultiPolygon member. A Polygon source
    # is wrapped exactly once because the contract column is MultiPolygon.
    source = load_wkb(node.raw_wkb)
    if source.geom_type == "MultiPolygon":
        return GEOSGeometry(memoryview(bytes(node.raw_wkb)), srid=4326)
    return _geos(node.geom_original)


def _version_id(requested: str | None, zip_sha256: str, map_sha256: str) -> str:
    version = (requested or f"t2-{zip_sha256[:16]}-n15-{map_sha256[:8]}").strip()
    if not version or len(version) > 100:
        raise CommandError("--version debe tener entre 1 y 100 caracteres")
    return version


def _node_rows(artifact, version):
    for node in artifact.all_nodes():
        yield T2Node(
            version=version,
            id=node.id,
            nivel=node.nivel,
            padre_id=node.padre_id,
            prof_origen=node.prof_origen,
            es_terminal_promovido=node.es_terminal_promovido,
            geom_original=_geos_original(node),
            geom=_geos(node.geom),
            propiedades=node.propiedades,
        )


def _assignment_rows(version, assignments: list[CcppAssignment]):
    return [
        T2CcppAssignment(
            version=version,
            ccpp_id=assignment.ccpp_id,
            poblacion=assignment.poblacion,
            categoria=assignment.categoria,
            hoja_id=assignment.hoja_id,
            n2_id=assignment.n2_id,
            n1_5_id=assignment.n1_5_id,
            n1_id=assignment.n1_id,
            metodo=assignment.metodo,
            distancia_m=assignment.distancia_m,
        )
        for assignment in assignments
    ]


class Command(BaseCommand):
    help = "Carga el ZIP original T2, deriva la jerarquía y asigna CCPP por ST_Covers."

    def create_parser(self, prog_name, subcommand, **kwargs):
        # Django registra su propio --version; aquí --version es el id de la versión T2 (se resuelve el conflicto).
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser):
        parser.add_argument("--zip", dest="zip_path", type=Path, default=DEFAULT_T2_ZIP)
        parser.add_argument("--ccpp-zip", dest="ccpp_zip", type=Path, default=None)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--version", dest="version", default=None)
        parser.add_argument(
            "--n15-map",
            dest="n15_map",
            type=Path,
            default=DEFAULT_N15_MAP,
            help="CSV N2 -> N1.5 final (id_n2, n1, n1_5_final, n1_5_runner). Por defecto el versionado en docs/qa.",
        )

    def handle(self, *args, **options):
        zip_path = options["zip_path"]
        if not zip_path.is_file():
            raise CommandError(f"no existe el ZIP T2: {zip_path}")
        ccpp_zip = options["ccpp_zip"]
        if ccpp_zip is not None and not ccpp_zip.is_file():
            raise CommandError(f"no existe el ZIP CCPP: {ccpp_zip}")

        n15_map = options["n15_map"]
        if not n15_map.is_file():
            raise CommandError(f"no existe el mapeo N1.5: {n15_map}")
        map_sha256 = _sha256_file(n15_map)

        try:
            artifact = derive_geometries(read_artifact(zip_path))
            aplicar_agrupacion_n15(artifact, leer_mapa_n15(n15_map, artifact))
            validate = validar_jerarquia_final(artifact)
            ccpp_points = read_ccpp_zip(ccpp_zip) if ccpp_zip is not None else []
        except (OSError, ValueError, KeyError, TypeError, AssertionError) as exc:
            raise CommandError(str(exc)) from exc

        version_id = _version_id(options["version"], artifact.zip_sha256, map_sha256)
        summary = artifact_summary(artifact)
        summary["n15_map_sha256"] = map_sha256
        summary["validacion_jerarquia"] = validate
        summary["ccpp_input"] = len(ccpp_points)
        if options["dry_run"]:
            self.stdout.write(self.style.WARNING(f"Simulación: {summary}; no se modificó PostGIS."))
            return

        try:
            with transaction.atomic():
                version, created = T2Version.objects.get_or_create(
                    id=version_id,
                    defaults={
                        "zip_sha256": artifact.zip_sha256,
                        "umbrales": {
                            "urbana": ">=15000",
                            "pequeña_ciudad": ">=2000 y <15000",
                            "otros": "<2000 o sin dato",
                        },
                        "notas": (
                            "T2 original; geom derivada por partición determinista y sin reglas por departamento; "
                            f"N1.5 final (D16) desde {n15_map.name}; n15_map_sha256={map_sha256}."
                        ),
                    },
                )
                if not created and version.zip_sha256 != artifact.zip_sha256:
                    raise CommandError(
                        f"la versión {version_id!r} ya existe con otro SHA-256; use otro --version"
                    )
                if not created and f"n15_map_sha256={map_sha256}" not in version.notas:
                    raise CommandError(
                        f"la versión {version_id!r} ya existe con otro mapeo N1.5; use otro --version"
                    )
                T2CcppAssignment.objects.filter(version_id=version_id).delete()
                T2Node.objects.filter(version_id=version_id).delete()

                node_rows = list(_node_rows(artifact, version))
                T2Node.objects.bulk_create(node_rows, batch_size=250)

                assignments: list[CcppAssignment] = []
                if ccpp_points:
                    assignments = assignments_from_postgis(
                        connection,
                        version_id,
                        ccpp_points,
                        artifact.hoja_n2,
                    )
                    aggregate_properties(artifact, assignments)
                    T2CcppAssignment.objects.bulk_create(
                        _assignment_rows(version, assignments),
                        batch_size=500,
                    )
                    for node in artifact.all_nodes():
                        T2Node.objects.filter(
                            version_id=version_id,
                            nivel=node.nivel,
                            id=node.id,
                        ).update(propiedades=node.propiedades)
                else:
                    version.notas = (
                        "T2 original; geom derivada por partición determinista; "
                        f"N1.5 final (D16) desde {n15_map.name}; n15_map_sha256={map_sha256}; "
                        "sin ZIP CCPP, asignación pendiente."
                    )
                    version.save(update_fields=["notas"])
        except CommandError:
            raise
        except Exception as exc:
            raise CommandError(f"carga T2 original fallida: {exc}") from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"T2 original: versión={version_id}, "
                f"macro={summary['counts']['macro']}, region={summary['counts']['region']}, "
                f"N1={summary['counts']['n1']}, N1.5={summary['counts']['n1_5']}, "
                f"N2={summary['counts']['n2']}, CCPP={len(ccpp_points)}"
            )
        )
