"""Import canonical T2 N1/N1.5 GeoJSON into PostGIS."""

from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.catalog.models import T2Geometry
from apps.catalog.t2 import EXPECTED_T2_COUNTS, default_t2_data_dir, iter_t2_features


def _version_from_index(data_dir: Path) -> str:
    index_file = data_dir / "indice.json"
    if not index_file.is_file():
        return "geojson-import-v1"
    try:
        payload = json.loads(index_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return "geojson-import-v1"
    hash_salida = str(payload.get("hash_salida") or "").strip()
    partition = str(payload.get("particion_version") or "").strip()
    if partition.startswith("t2-forma-"):
        return partition[:100]
    if hash_salida:
        return f"geojson-{hash_salida}"[:100]
    if partition:
        return partition[:100]
    return "geojson-import-v1"


class Command(BaseCommand):
    help = (
        "Importa n1.geojson y n1_5.geojson a catalog_t2geometry. "
        "No deriva unidades ni incorpora GeoJSON al repositorio."
    )

    def add_arguments(self, parser):
        parser.add_argument("--n1-file", type=Path)
        parser.add_argument("--n1-5-file", type=Path)
        parser.add_argument(
            "--n2-file",
            type=Path,
            help="GeoJSON N2 opcional para compatibilidad interna; no se publica en navegación.",
        )
        parser.add_argument(
            "--geometry-version",
            default=None,
            help="Versión auditable de la geometría; por defecto se toma indice.json.",
        )
        parser.add_argument(
            "--replace",
            action="store_true",
            help="Activa la versión solicitada y desactiva la versión activa anterior de N1/N1.5.",
        )
        parser.add_argument(
            "--deactivate-old",
            action="store_true",
            help="Desactiva versiones activas anteriores antes de publicar la importación.",
        )
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument(
            "--allow-count-mismatch",
            action="store_true",
            help="Permite fixtures o cargas parciales; la carga nacional exige 130/642 (FORMA) por defecto.",
        )
        parser.add_argument("--expected-n1", type=int, default=EXPECTED_T2_COUNTS["t2-n1"])
        parser.add_argument("--expected-n1-5", type=int, default=EXPECTED_T2_COUNTS["t2-n1_5"])
        parser.add_argument(
            "--expected-n2",
            type=int,
            default=None,
            help="Conteo opcional de N2; por defecto N2 no tiene conteo nacional impuesto.",
        )

    def handle(self, *args, **options):
        data_dir = default_t2_data_dir(Path(settings.BASE_DIR))
        n1_file = options["n1_file"] or data_dir / "n1.geojson"
        n1_5_file = options["n1_5_file"] or data_dir / "n1_5.geojson"
        default_n2_file = data_dir / "n2.geojson"
        n2_file = options["n2_file"] or (default_n2_file if default_n2_file.is_file() else None)
        for path in (n1_file, n1_5_file):
            if not path.is_file():
                raise CommandError(
                    f"No existe el GeoJSON T2 requerido: {path}. "
                    "Monte/copie el artefacto de exportación o indique --n1-file/--n1-5-file."
                )
        if options["n2_file"] and not n2_file.is_file():
            raise CommandError(f"No existe el GeoJSON N2 indicado: {n2_file}")

        geometry_version = (options["geometry_version"] or _version_from_index(n1_file.parent)).strip()
        if not geometry_version:
            raise CommandError("--geometry-version no puede estar vacío.")
        if len(geometry_version) > 100:
            raise CommandError("--geometry-version no puede superar 100 caracteres.")

        try:
            records = []
            input_files = [("t2-n1", n1_file), ("t2-n1_5", n1_5_file)]
            if n2_file is not None:
                input_files.append(("t2-n2", n2_file))
            for level, path in input_files:
                level_records = list(iter_t2_features(path, level=level))
                expected = None
                if level == "t2-n1":
                    expected = options["expected_n1"]
                elif level == "t2-n1_5":
                    expected = options["expected_n1_5"]
                elif level == "t2-n2":
                    expected = options["expected_n2"]
                if not options["allow_count_mismatch"] and expected is not None:
                    if len(level_records) != expected:
                        raise CommandError(
                            f"{path}: se esperaban {expected} features para {level}, "
                            f"pero se encontraron {len(level_records)}. "
                            "Revise el artefacto canónico; use --allow-count-mismatch solo para fixtures/cargas parciales."
                        )
                seen = set()
                for record in level_records:
                    key = (level, record["node_id"])
                    if key in seen:
                        raise CommandError(f"ID duplicado en {path}: {record['node_id']}")
                    seen.add(key)
                    record["geometry_version"] = geometry_version
                    record["metadata"] = {
                        **record["metadata"],
                        "geometry_version": geometry_version,
                        "importer": "import_t2_geojson",
                    }
                    records.append(record)
            ids_by_level = {
                level: {record["node_id"] for record in records if record["level"] == level}
                for level in ("t2-n1", "t2-n1_5", "t2-n2")
            }
            for record in records:
                parent = record["parent_node_id"]
                if record["level"] == "t2-n1_5":
                    if not parent or parent not in ids_by_level["t2-n1"]:
                        raise CommandError(
                            f"Padre N1 inexistente para N1.5 {record['node_id']}: {parent or 'vacío'}. "
                            "No se derivan ni combinan unidades."
                        )
                if record["level"] == "t2-n2":
                    if not parent or not (
                        parent in ids_by_level["t2-n1_5"] or parent in ids_by_level["t2-n1"]
                    ):
                        raise CommandError(
                            f"Padre T2 inexistente para N2 {record['node_id']}: {parent or 'vacío'}. "
                            "El lote N2 debe traer la referencia original correspondiente."
                        )
        except CommandError:
            raise
        except (OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc

        counts = {
            "t2-n1": sum(record["level"] == "t2-n1" for record in records),
            "t2-n1_5": sum(record["level"] == "t2-n1_5" for record in records),
            "t2-n2": sum(record["level"] == "t2-n2" for record in records),
        }
        if options["dry_run"]:
            self.stdout.write(
                self.style.WARNING(
                    f"Simulación: {counts['t2-n1']} N1, {counts['t2-n1_5']} N1.5, "
                    f"{counts['t2-n2']} N2 opcionales, "
                    f"versión {geometry_version}; no se modificó PostGIS."
                )
            )
            return

        activate_new = True
        replace = options["replace"] or options["deactivate_old"]
        with transaction.atomic():
            levels = sorted({record["level"] for record in records})
            if not replace:
                conflict = T2Geometry.objects.filter(level__in=levels, active=True).exclude(
                    geometry_version=geometry_version
                )
                if conflict.exists():
                    raise CommandError(
                        "Ya existe una versión T2 activa distinta. Use --replace o --deactivate-old "
                        "para publicar la nueva versión de forma explícita."
                    )
            if replace:
                T2Geometry.objects.filter(level__in=levels, active=True).update(active=False)

            for record in records:
                T2Geometry.objects.update_or_create(
                    level=record["level"],
                    node_id=record["node_id"],
                    geometry_version=geometry_version,
                    defaults={
                        "parent_node_id": record["parent_node_id"],
                        "source_node_id": record["source_node_id"],
                        "geometry": record["geometry"],
                        "properties": record["properties"],
                        "metadata": record["metadata"],
                        "active": activate_new,
                    },
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"T2 PostGIS: {counts['t2-n1']} N1, {counts['t2-n1_5']} N1.5, "
                f"{counts['t2-n2']} N2 de compatibilidad, "
                f"versión activa {geometry_version}."
            )
        )
