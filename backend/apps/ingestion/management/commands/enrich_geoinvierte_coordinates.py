from __future__ import annotations

import json
import urllib.parse
import urllib.request
import ssl
from typing import Any

from django.contrib.gis.geos import Point
from django.core.management.base import BaseCommand
from django.db import connection, transaction
from django.db.models import Q

from apps.core.models import CentroPoblado, InvestmentProject, ProjectCentroPoblado


GEOINVIERTE_BASE = (
    "https://ws.mineco.gob.pe/server/rest/services/cartografia_pip_georef_edicion_lectura/MapServer"
)
GEOINVIERTE_POINTS_ENDPOINT = f"{GEOINVIERTE_BASE}/0/query"
GEOINVIERTE_LINES_ENDPOINT = f"{GEOINVIERTE_BASE}/1/query"
GEOINVIERTE_POLYGONS_ENDPOINT = f"{GEOINVIERTE_BASE}/2/query"


def parse_coordinates(feat: dict[str, Any]) -> tuple[float, float] | None:
    """Extrae latitud y longitud válidas, corrigiendo posibles inversiones de ejes."""
    attr = feat.get("attributes", {})
    geom = feat.get("geometry", {})

    gx = geom.get("x")
    gy = geom.get("y")

    # Si es punto directo en la geometría
    if gx is not None and gy is not None:
        try:
            v1, v2 = float(gy), float(gx)
            if -19.0 <= v1 <= 0.5 and -82.0 <= v2 <= -68.0:
                return v1, v2
            elif -19.0 <= v2 <= 0.5 and -82.0 <= v1 <= -68.0:
                return v2, v1
        except (ValueError, TypeError):
            pass

    # Si es línea (paths) o polígono (rings), calcular centroide
    paths = geom.get("paths") or geom.get("rings") or []
    if paths:
        all_pts = [pt for ring_or_path in paths for pt in ring_or_path if len(pt) >= 2]
        if all_pts:
            try:
                avg_x = sum(pt[0] for pt in all_pts) / len(all_pts)
                avg_y = sum(pt[1] for pt in all_pts) / len(all_pts)
                v1, v2 = float(avg_y), float(avg_x)
                if -19.0 <= v1 <= 0.5 and -82.0 <= v2 <= -68.0:
                    return v1, v2
                elif -19.0 <= v2 <= 0.5 and -82.0 <= v1 <= -68.0:
                    return v2, v1
            except (ValueError, TypeError, ZeroDivisionError):
                pass

    # Fallback a los campos de atributos X e Y
    ax = attr.get("X")
    ay = attr.get("Y")
    if ax is not None and ay is not None:
        try:
            v1, v2 = float(ay), float(ax)
            if -19.0 <= v1 <= 0.5 and -82.0 <= v2 <= -68.0:
                return v1, v2
            elif -19.0 <= v2 <= 0.5 and -82.0 <= v1 <= -68.0:
                return v2, v1
        except (ValueError, TypeError):
            pass

    return None


class Command(BaseCommand):
    help = "Enriquece proyectos activos (priorizando SANEAMIENTO) consultando el servicio oficial ArcGIS GeoInvierte del MEF."

    def add_arguments(self, parser):
        parser.add_argument(
            "--funcion",
            type=str,
            default="SANEAMIENTO",
            help="Filtrar por función presupuestal (default: SANEAMIENTO; usar 'ALL' para todas).",
        )
        parser.add_argument("--batch-size", type=int, default=50, help="Tamaño de lote para consultas IN (...)")
        parser.add_argument("--limit", type=int, default=0, help="Límite de proyectos a enriquecer (0 para procesar todos)")
        parser.add_argument("--departamento", type=str, default="", help="Filtrar por departamento específico")
        parser.add_argument("--include-lines-polygons", action="store_true", default=True, help="Consultar también capas de líneas y polígonos si no está en puntos")
        parser.add_argument("--link-ccpp", action="store_true", default=True, help="Vincular automáticamente proyectos enriquecidos a centros poblados")
        parser.add_argument("--dry-run", action="store_true", help="Simulación sin guardar cambios en base de datos")

    def handle(self, *args, **options):
        funcion = options["funcion"].strip()
        batch_size = max(1, min(100, options["batch_size"]))
        limit = options["limit"]
        dept = options["departamento"].strip()
        dry_run = options["dry_run"]
        include_lines_polys = options["include_lines_polygons"]
        auto_link = options["link_ccpp"]

        # Filtrar proyectos activos que carecen de coordenadas válidas en Perú
        qs = InvestmentProject.objects.filter(active=True).filter(
            Q(latitud__isnull=True)
            | Q(longitud__isnull=True)
            | Q(geometry__isnull=True)
            | Q(latitud=0)
            | Q(longitud=0)
            | Q(latitud__lt=-19.0)
            | Q(latitud__gt=0.5)
            | Q(longitud__lt=-82.0)
            | Q(longitud__gt=-68.0)
        )

        if funcion and funcion.upper() != "ALL":
            qs = qs.filter(funcion__icontains=funcion)

        if dept:
            qs = qs.filter(departamento__iexact=dept)

        total_unlocated = qs.count()
        func_label = funcion.upper() if funcion else "TODAS"
        self.stdout.write(
            self.style.NOTICE(
                f"\n=== ENRIQUECIMIENTO GEOINVIERTE MEF (Función: {func_label}) ===\n"
                f"Proyectos activos pendientes de geolocalización: {total_unlocated}"
            )
        )

        if total_unlocated == 0:
            self.stdout.write(self.style.SUCCESS("Todos los proyectos seleccionados ya cuentan con coordenadas válidas."))
            return

        target_qs = qs if limit <= 0 else qs[:limit]
        projects_list = list(target_qs)
        self.stdout.write(f"Iniciando procesamiento de {len(projects_list)} proyectos en lotes de {batch_size}...\n")

        # Configurar contexto SSL permisivo para certificados del MEF
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

        enriched_points = 0
        enriched_lines_polys = 0
        not_found_count = 0
        enriched_projects: list[InvestmentProject] = []

        def query_layer(url: str, cuis: list[str]) -> list[dict[str, Any]]:
            where_clause = "COD_UNICO IN (" + ",".join(f"'{c}'" for c in cuis) + ")"
            params = {
                "where": where_clause,
                "outFields": "COD_UNICO,CODIGO_PRO,NOMBRE_PRO,DEPARTAMEN,PROVINCIA,DISTRITO,X,Y,ID_CCPP",
                "f": "json",
                "returnGeometry": "true",
                "outSR": "4326",
            }
            full_url = url + "?" + urllib.parse.urlencode(params)
            req = urllib.request.Request(
                full_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) WaterMonitor/1.0"},
            )
            try:
                with urllib.request.urlopen(req, timeout=25, context=ctx) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    return data.get("features", [])
            except Exception as e:
                self.stdout.write(self.style.WARNING(f"    [Advertencia] Error consultando capa {url}: {e}"))
                return []

        for i in range(0, len(projects_list), batch_size):
            chunk = projects_list[i : i + batch_size]
            cui_map = {p.codigo_inversion: p for p in chunk}
            pending_cuis = set(cui_map.keys())

            # 1. Consultar Capa 0: Puntos
            features_p0 = query_layer(GEOINVIERTE_POINTS_ENDPOINT, list(pending_cuis))
            with transaction.atomic():
                for feat in features_p0:
                    attr = feat.get("attributes", {})
                    cui = str(attr.get("COD_UNICO") or "").strip()
                    if cui not in cui_map or cui not in pending_cuis:
                        continue

                    coords = parse_coordinates(feat)
                    if not coords:
                        continue

                    lat, lon = coords
                    proj = cui_map[cui]
                    proj.latitud = lat
                    proj.longitud = lon
                    proj.geometry = Point(lon, lat, srid=4326)

                    if not dry_run:
                        proj.save(update_fields=["latitud", "longitud", "geometry", "updated_at"])

                    enriched_points += 1
                    enriched_projects.append(proj)
                    pending_cuis.remove(cui)
                    self.stdout.write(f"  📍 [Punto] CUI {cui}: ({lat:.5f}, {lon:.5f}) - {proj.distrito} | {proj.nombre[:40]}")

            # 2. Consultar Capa 1 (Líneas) y Capa 2 (Polígonos) para los que no se encontraron en puntos
            if pending_cuis and include_lines_polys:
                for layer_url, l_name in [
                    (GEOINVIERTE_LINES_ENDPOINT, "Línea/Red"),
                    (GEOINVIERTE_POLYGONS_ENDPOINT, "Polígono"),
                ]:
                    if not pending_cuis:
                        break
                    features_extra = query_layer(layer_url, list(pending_cuis))
                    with transaction.atomic():
                        for feat in features_extra:
                            attr = feat.get("attributes", {})
                            cui = str(attr.get("COD_UNICO") or "").strip()
                            if cui not in cui_map or cui not in pending_cuis:
                                continue

                            coords = parse_coordinates(feat)
                            if not coords:
                                continue

                            lat, lon = coords
                            proj = cui_map[cui]
                            proj.latitud = lat
                            proj.longitud = lon
                            proj.geometry = Point(lon, lat, srid=4326)

                            if not dry_run:
                                proj.save(update_fields=["latitud", "longitud", "geometry", "updated_at"])

                            enriched_lines_polys += 1
                            enriched_projects.append(proj)
                            pending_cuis.remove(cui)
                            self.stdout.write(f"  📐 [{l_name}] CUI {cui}: ({lat:.5f}, {lon:.5f}) - {proj.distrito} | {proj.nombre[:40]}")

            not_found_count += len(pending_cuis)

        # 3. Vincular espacialmente con Centros Poblados si no es simulación
        links_created = 0
        if not dry_run and auto_link and enriched_projects:
            self.stdout.write("\nActualizando vínculos espaciales con centros poblados...")
            project_ids = [p.id for p in enriched_projects]
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO core_projectcentropoblado
                        (project_id, centro_poblado_id, relation_type, distance_m, confidence, metadata)
                    SELECT DISTINCT ON (p.id)
                        p.id,
                        cp.id,
                        'GEOINVIERTE_PROXIMIDAD',
                        ST_Distance(cp.geometry, p.geometry::geography),
                        0.90,
                        jsonb_build_object('source', 'GeoInvierte MEF', 'method', 'nearest_ccpp_10km')
                    FROM core_investmentproject p
                    JOIN core_centropoblado cp
                      ON (cp.ubigeo = p.ubigeo OR ST_DWithin(cp.geometry, p.geometry::geography, 10000))
                    WHERE p.id = ANY(%s)
                      AND NOT EXISTS (
                          SELECT 1 FROM core_projectcentropoblado rel
                          WHERE rel.project_id = p.id AND rel.centro_poblado_id = cp.id
                      )
                    ORDER BY p.id, (cp.ubigeo = p.ubigeo) DESC, ST_Distance(cp.geometry, p.geometry::geography) ASC
                    """,
                    [project_ids],
                )
                links_created = cursor.rowcount

        # 4. Resumen final de resultados
        total_enriched = enriched_points + enriched_lines_polys
        self.stdout.write(
            self.style.SUCCESS(
                f"\n=== RESULTADOS DEL ENRIQUECIMIENTO GEOINVIERTE ===\n"
                f"• Proyectos procesados: {len(projects_list)}\n"
                f"• Enriquecidos con puntos directos: {enriched_points}\n"
                f"• Enriquecidos con centroides de líneas/redes: {enriched_lines_polys}\n"
                f"• Total geolocalizados exitosamente: {total_enriched} ({total_enriched / len(projects_list) * 100:.1f}% de éxito)\n"
                f"• No encontrados en cartografía MEF: {not_found_count}\n"
                f"• Nuevos vínculos espaciales con CCPP creados: {links_created}\n"
                + ("*** MODO DRY RUN (Sin cambios en base de datos) ***" if dry_run else "✅ Base de datos PostGIS actualizada.")
            )
        )
