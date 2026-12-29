from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.core.models import AdministrativeUnit, CentroPoblado
from apps.ingestion.loaders import geometry_from_row, integer, iter_rows, value


def unit(level: str, code: str | None, name: str | None, parent: AdministrativeUnit | None = None) -> AdministrativeUnit | None:
    if not code:
        return None
    obj, _ = AdministrativeUnit.objects.update_or_create(
        code=str(code).strip(), defaults={"name": (name or str(code)).strip(), "level": level, "parent": parent}
    )
    return obj


class Command(BaseCommand):
    help = "Carga el Directorio Nacional de Centros Poblados desde CSV, JSON o GeoJSON."

    def add_arguments(self, parser):
        parser.add_argument("--file", type=Path, required=True, help="Archivo exportado del INEI.")
        parser.add_argument("--limit", type=int, default=0, help="Limita filas para una prueba; 0 carga todo.")
        parser.add_argument("--source", default="INEI · Directorio Nacional de Centros Poblados 2017")
        parser.add_argument("--year", type=int, default=2017)

    def handle(self, *args, **options):
        path: Path = options["file"]
        if options["limit"] < 0:
            raise CommandError("--limit no puede ser negativo")
        created = updated = skipped = 0
        for index, row in enumerate(iter_rows(path), start=1):
            if options["limit"] and index > options["limit"]:
                break
            code = value(row, "codigo_inei", "codigo_ccpp", "ccpp", "cod_ccpp", "codigo_centro_poblado", "id_ccpp")
            name = value(row, "nombre", "nombre_centro_poblado", "centro_poblado", "ccpp_nombre")
            if code in (None, "") or name in (None, ""):
                skipped += 1
                continue
            ubigeo = str(value(row, "ubigeo", "ubigeo_distrito", "codigo_ubigeo") or "").strip()
            dep_code = value(row, "codigo_departamento", "cod_departamento", "departamento_codigo") or (ubigeo[:2] if len(ubigeo) >= 2 else None)
            prov_code = value(row, "codigo_provincia", "cod_provincia", "provincia_codigo") or (ubigeo[:4] if len(ubigeo) >= 4 else None)
            dist_code = value(row, "codigo_distrito", "cod_distrito", "distrito_codigo") or (ubigeo[:6] if len(ubigeo) >= 6 else None)
            dep = unit("DEPARTMENT", dep_code, value(row, "departamento", "department"))
            prov = unit("PROVINCE", prov_code, value(row, "provincia", "province"), dep)
            dist = unit("DISTRICT", dist_code, value(row, "distrito", "district"), prov)
            defaults = {
                "nombre": str(name).strip(),
                "tipo": str(value(row, "tipo", "area", "ambito") or "").upper()[:10] or None,
                "departamento": dep,
                "provincia": prov,
                "distrito": dist,
                "ubigeo": ubigeo,
                "geometry": geometry_from_row(row),
                "poblacion": integer(value(row, "poblacion", "poblacion_censada", "habitantes")),
                "viviendas": integer(value(row, "viviendas", "viviendas_particulares")),
                "altitud_msnm": value(row, "altitud_msnm", "altitud"),
                "fuente": options["source"],
                "anio_referencia": options["year"],
            }
            _, was_created = CentroPoblado.objects.update_or_create(codigo_inei=str(code).strip(), defaults=defaults)
            created += int(was_created)
            updated += int(not was_created)
        self.stdout.write(self.style.SUCCESS(f"Centros poblados: {created} nuevos, {updated} actualizados, {skipped} omitidos."))
