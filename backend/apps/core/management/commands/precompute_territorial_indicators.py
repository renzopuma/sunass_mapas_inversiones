import re
import time
from django.core.management.base import BaseCommand
from django.db import connection
from apps.core.models import AdministrativeUnit, TerritorialIndicator


class Command(BaseCommand):
    help = (
        "Precalcula indicadores hidro-ambientales y socio-demográficos para todos los niveles territoriales "
        "(Departamento, Provincia, Distrito). "
        "Nota (v3-ola1): El déficit de agua se calcula ponderado por viviendas respondientes (CPV 2017): "
        "Σ(100 - agua_red_publica_pct) * viviendas_agua_respuesta / Σ viviendas_agua_respuesta "
        "(solo CCPP con ambos datos), reemplazando el promedio simple no ponderado."
    )

    def handle(self, *args, **options):
        start_time = time.time()
        self.stdout.write(self.style.NOTICE("Iniciando precalculo territorial multiescala (LOD)..."))

        levels = [
            ("DISTRICT", "distrito_id"),
            ("PROVINCE", "provincia_id"),
            ("DEPARTMENT", "departamento_id"),
        ]

        total_upserted = 0

        with connection.cursor() as cur:
            for level_name, fk_field in levels:
                self.stdout.write(f"Procesando nivel {level_name}...")
                query = f"""
                    WITH metrics AS (
                        SELECT 
                            cp.{fk_field} as unit_id,
                            ROUND(AVG(CASE WHEN it.code = 'ndwi' THEN iv.mean_value END)::numeric, 3) AS ndwi,
                            ROUND(AVG(CASE WHEN it.code = 'ndvi' THEN iv.mean_value END)::numeric, 3) AS ndvi,
                            ROUND(AVG(CASE WHEN it.code = 'precipitation_monthly_mm' THEN iv.mean_value END)::numeric, 1) AS precip,
                            ROUND(AVG(CASE WHEN it.code = 'aqueduct_bivar_cls' THEN iv.mean_value END)::numeric, 0) AS wri_cls,
                            COALESCE(SUM(cp.poblacion), 0) as poblacion,
                            COUNT(DISTINCT cp.id) as total_ccpp
                        FROM core_centropoblado cp
                        LEFT JOIN catalog_indicatorvalue iv ON iv.centro_poblado_id = cp.id
                        LEFT JOIN catalog_indicatortype it ON iv.indicator_type_id = it.id
                        WHERE cp.{fk_field} IS NOT NULL
                        GROUP BY cp.{fk_field}
                    ),
                    cuencas AS (
                        SELECT 
                            cp.{fk_field} as unit_id,
                            c.nombre as cuenca_nombre,
                            ROW_NUMBER() OVER (PARTITION BY cp.{fk_field} ORDER BY COUNT(cp.id) DESC) as rn
                        FROM core_cuenca c
                        JOIN core_centropoblado cp ON cp.cuenca_id = c.id
                        WHERE cp.{fk_field} IS NOT NULL
                        GROUP BY cp.{fk_field}, c.nombre
                    ),
                    deficits AS (
                        SELECT 
                            cp.{fk_field} as unit_id,
                            ROUND(
                                (
                                    SUM((100.0 - censo.agua_red_publica_pct) * censo.viviendas_agua_respuesta)
                                    / NULLIF(SUM(censo.viviendas_agua_respuesta), 0)
                                )::numeric,
                                1
                            ) as def_agua
                        FROM core_centropoblado cp
                        JOIN core_centropobladocenso2017 censo ON censo.centro_poblado_id = cp.id
                        WHERE cp.{fk_field} IS NOT NULL 
                          AND censo.agua_red_publica_pct IS NOT NULL
                          AND censo.viviendas_agua_respuesta IS NOT NULL
                          AND censo.viviendas_agua_respuesta > 0
                        GROUP BY cp.{fk_field}
                    )
                    SELECT 
                        u.id, u.code, u.name, u.level,
                        m.ndwi, m.ndvi, m.precip, m.wri_cls,
                        q.cuenca_nombre,
                        COALESCE(m.poblacion, 0),
                        COALESCE(m.total_ccpp, 0),
                        d.def_agua
                    FROM core_administrativeunit u
                    LEFT JOIN metrics m ON m.unit_id = u.id
                    LEFT JOIN cuencas q ON q.unit_id = u.id AND q.rn = 1
                    LEFT JOIN deficits d ON d.unit_id = u.id
                    WHERE u.level = %s;
                """
                cur.execute(query, [level_name])
                rows = cur.fetchall()

                records = []
                for row in rows:
                    unit_id, code, name, lvl, ndwi, ndvi, precip, wri_cls, cuenca_raw, pob, total_cp, def_agua = row
                    
                    cuenca_clean = ""
                    if cuenca_raw:
                        cuenca_clean = re.sub(r"\s*\(.*?\)", "", cuenca_raw).strip()
                        if not cuenca_clean.startswith("Cuenca"):
                            cuenca_clean = f"Cuenca {cuenca_clean}"

                    if wri_cls is not None:
                        wri_int = int(round(float(wri_cls)))
                        if wri_int <= 4:
                            wri_label = f"Clase {wri_int}/16 (Bajo Estrés Hídrico)"
                        elif wri_int <= 8:
                            wri_label = f"Clase {wri_int}/16 (Estrés Moderado)"
                        elif wri_int <= 12:
                            wri_label = f"Clase {wri_int}/16 (Estrés Medio-Alto)"
                        else:
                            wri_label = f"Clase {wri_int}/16 (Estrés Extremo)"
                    else:
                        wri_int = None
                        wri_label = ""

                    records.append(TerritorialIndicator(
                        admin_unit_id=unit_id,
                        code=code,
                        name=name,
                        level=lvl,
                        ndwi=float(ndwi) if ndwi is not None else None,
                        ndvi=float(ndvi) if ndvi is not None else None,
                        precipitation_monthly_mm=float(precip) if precip is not None else None,
                        wri_cls=wri_int,
                        wri_label=wri_label,
                        cuenca_nombre=cuenca_clean,
                        poblacion=int(pob) if pob is not None else 0,
                        total_ccpp=int(total_cp) if total_cp is not None else 0,
                        deficit_agua_promedio=float(def_agua) if def_agua is not None else None,
                    ))

                # Bulk upsert using update_conflicts
                TerritorialIndicator.objects.bulk_create(
                    records,
                    update_conflicts=True,
                    update_fields=[
                        "code", "name", "level", "ndwi", "ndvi",
                        "precipitation_monthly_mm", "wri_cls", "wri_label",
                        "cuenca_nombre", "poblacion", "total_ccpp",
                        "deficit_agua_promedio", "updated_at",
                    ],
                    unique_fields=["admin_unit_id"]
                )
                total_upserted += len(records)
                self.stdout.write(self.style.SUCCESS(f"  ✓ {len(records)} registros precalculados para {level_name}"))

        elapsed = round(time.time() - start_time, 2)
        self.stdout.write(self.style.SUCCESS(f"¡Precalculo completado! Total: {total_upserted} unidades en {elapsed}s"))
