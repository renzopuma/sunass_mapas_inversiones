from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation
from typing import Any

from django.contrib.gis.geos import Point
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.core.models import AdministrativeUnit, InvestmentChange, InvestmentProject, InvestmentSyncRun
from apps.ingestion.linking import link_scope


GEOINVIERTE_QUERY_ENDPOINT = (
    "https://ws.mineco.gob.pe/server/rest/services/cartografia_pip_georef_edicion_lectura/MapServer/0/query"
)
MEF_SCOPE_KEY = "geoinvierte-saneamiento-nacional"


def parse_decimal(val: Any) -> Decimal | None:
    if val in (None, ""):
        return None
    cleaned = re.sub(r"[^0-9,.-]", "", str(val)).replace(",", "")
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None


def parse_float(val: Any) -> float | None:
    if val in (None, ""):
        return None
    cleaned = str(val).strip().replace("%", "").replace(",", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


class Command(BaseCommand):
    help = "Descarga masiva y sincronización completa nacional de inversiones desde el ArcGIS Server de GeoInvierte (MEF)."

    def add_arguments(self, parser):
        parser.add_argument("--departamento", type=str, default="", help="Filtrar por departamento (vacío = 25 departamentos)")
        parser.add_argument("--funcion", type=str, default="SANEAMIENTO", help="Filtro de función (por defecto SANEAMIENTO)")
        parser.add_argument("--page-size", type=int, default=1000, help="Tamaño de lote por página")
        parser.add_argument("--skip-linking", action="store_true", help="Omitir el enlace espacial con centros poblados")

    def handle(self, *args, **options):
        dept_arg = options["departamento"].strip().upper()
        funcion = options["funcion"].strip().upper()
        page_size = max(100, min(2000, options["page_size"]))
        skip_linking = options["skip_linking"]

        departments = (
            [dept_arg]
            if dept_arg
            else list(
                AdministrativeUnit.objects.filter(level="DEPARTMENT")
                .order_by("name")
                .values_list("name", flat=True)
            )
        )

        if not departments:
            departments = [
                "AMAZONAS", "ANCASH", "APURIMAC", "AREQUIPA", "AYACUCHO", "CAJAMARCA", "CALLAO",
                "CUSCO", "HUANCAVELICA", "HUANUCO", "ICA", "JUNIN", "LA LIBERTAD", "LAMBAYEQUE",
                "LIMA", "LORETO", "MADRE DE DIOS", "MOQUEGUA", "PASCO", "PIURA", "PUNO",
                "SAN MARTIN", "TACNA", "TUMBES", "UCAYALI"
            ]

        self.stdout.write(self.style.NOTICE(f"=== INICIANDO SINCRONIZACIÓN NACIONAL GEOINVIERTE ==="))
        self.stdout.write(f"Departamentos objetivo: {len(departments)} | Función: {funcion}")

        run = InvestmentSyncRun.objects.create(
            resource_id="geoinvierte-mapserver-0",
            scope_key=MEF_SCOPE_KEY,
            filters={"funcion": funcion, "departamentos": departments},
            status="RUNNING",
        )

        total_inserted = 0
        total_updated = 0
        total_unchanged = 0
        failed_pages = 0

        for dept in departments:
            self.stdout.write(f"\n📍 Sincronizando departamento: {dept}...")
            where_conditions = []
            if funcion and funcion != "ALL":
                escaped_func = funcion.replace("'", "''")
                where_conditions.append(f"NOM_FUNCIO LIKE '%{escaped_func}%'")
            if dept:
                escaped_dept = dept.replace("'", "''")
                where_conditions.append(f"DEPARTAMEN = '{escaped_dept}'")

            where_clause = " AND ".join(where_conditions) if where_conditions else "1=1"

            # 1. Obtener conteo total para este departamento
            count_params = {
                "where": where_clause,
                "returnCountOnly": "true",
                "f": "json",
            }
            count_url = GEOINVIERTE_QUERY_ENDPOINT + "?" + urllib.parse.urlencode(count_params)
            req = urllib.request.Request(count_url, headers={"User-Agent": "Mozilla/5.0 WaterMonitor/1.0"})

            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    dept_count = data.get("count", 0)
            except Exception as e:
                self.stdout.write(self.style.WARNING(f"  Error obteniendo conteo para {dept}: {e}"))
                dept_count = 0

            self.stdout.write(f"  Total registros en GeoInvierte para {dept}: {dept_count}")
            if dept_count == 0:
                continue

            offset = 0
            dept_inserted = 0
            dept_updated = 0
            dept_unchanged = 0

            while offset < dept_count:
                query_params = {
                    "where": where_clause,
                    "outFields": "*",
                    "f": "json",
                    "returnGeometry": "true",
                    "outSR": "4326",
                    "resultOffset": offset,
                    "resultRecordCount": page_size,
                    "orderByFields": "OBJECTID_1 ASC",
                }
                page_url = GEOINVIERTE_QUERY_ENDPOINT + "?" + urllib.parse.urlencode(query_params)
                page_req = urllib.request.Request(page_url, headers={"User-Agent": "Mozilla/5.0 WaterMonitor/1.0"})

                try:
                    with urllib.request.urlopen(page_req, timeout=45) as page_resp:
                        page_data = json.loads(page_resp.read().decode("utf-8", errors="ignore"))
                        features = page_data.get("features", [])
                except Exception as e:
                    self.stdout.write(self.style.WARNING(f"  Error en página offset {offset}: {e}"))
                    failed_pages += 1
                    offset += page_size
                    continue

                if not features:
                    break

                with transaction.atomic():
                    for feat in features:
                        attr = feat.get("attributes", {})
                        cui = str(attr.get("COD_UNICO") or "").strip()
                        if not cui:
                            continue

                        snip = str(attr.get("CODIGO_PRO") or "").strip()
                        nombre = str(attr.get("NOMBRE_PRO") or "").strip()
                        func = str(attr.get("NOM_FUNCIO") or funcion).strip()
                        dep = str(attr.get("DEPARTAMEN") or dept).strip().upper()
                        prov = str(attr.get("PROVINCIA") or "").strip().upper()
                        dist = str(attr.get("DISTRITO") or "").strip().upper()
                        nivel = str(attr.get("NIVEL") or "").strip().upper()
                        estado = str(attr.get("DDV_ESTADO") or attr.get("ESTADO_SIT") or "ACTIVO").strip().upper()

                        costo = parse_decimal(attr.get("MONTO"))
                        devengado = parse_decimal(attr.get("DEVENGUE"))
                        avance = parse_float(attr.get("avance"))
                        if avance is None and costo and devengado and costo > 0:
                            avance = round(float(devengado / costo) * 100.0, 1)

                        x = parse_float(attr.get("X"))
                        y = parse_float(attr.get("Y"))

                        geom = None
                        if x is not None and y is not None and (-19.0 <= y <= 0.5 and -82.0 <= x <= -68.0):
                            geom = Point(x, y, srid=4326)

                        # Hash de verificación de cambios
                        raw_str = json.dumps(attr, sort_keys=True)
                        payload_hash = hashlib.sha256(raw_str.encode("utf-8")).hexdigest()

                        existing = InvestmentProject.objects.filter(
                            scope_key=MEF_SCOPE_KEY, codigo_inversion=cui
                        ).first()

                        if not existing:
                            # También buscar por CUI en ámbitos anteriores para actualizar
                            existing = InvestmentProject.objects.filter(codigo_inversion=cui).first()

                        if existing:
                            if existing.scope_key != MEF_SCOPE_KEY:
                                # Preservar scope_key y raw_payload de otros ámbitos (ej. MEF Datos Abiertos)
                                fields_to_update = ["last_seen_at"]
                                existing.last_seen_at = timezone.now()
                                if (existing.latitud is None or existing.longitud is None or existing.geometry is None) and (y is not None and x is not None):
                                    existing.latitud = y
                                    existing.longitud = x
                                    existing.geometry = geom
                                    fields_to_update.extend(["latitud", "longitud", "geometry"])
                                existing.save(update_fields=fields_to_update)
                                dept_unchanged += 1
                            elif existing.payload_hash == payload_hash and existing.latitud and existing.longitud:
                                dept_unchanged += 1
                                existing.last_seen_at = timezone.now()
                                existing.active = True
                                existing.save(update_fields=["last_seen_at", "active"])
                            else:
                                prev_hash = existing.payload_hash
                                existing.scope_key = MEF_SCOPE_KEY
                                existing.codigo_snip = snip or existing.codigo_snip
                                existing.nombre = nombre or existing.nombre
                                existing.funcion = func or existing.funcion
                                existing.departamento = dep or existing.departamento
                                existing.provincia = prov or existing.provincia
                                existing.distrito = dist or existing.distrito
                                existing.nivel = nivel or existing.nivel
                                existing.estado = estado or existing.estado
                                existing.costo_actualizado = costo if costo is not None else existing.costo_actualizado
                                existing.presupuesto_ejecutado = devengado if devengado is not None else existing.presupuesto_ejecutado
                                existing.avance_ejecucion = avance if avance is not None else existing.avance_ejecucion
                                if y is not None and x is not None:
                                    existing.latitud = y
                                    existing.longitud = x
                                    existing.geometry = geom
                                existing.raw_payload = attr
                                existing.payload_hash = payload_hash
                                existing.last_run = run
                                existing.last_seen_at = timezone.now()
                                existing.active = True
                                existing.save()

                                InvestmentChange.objects.create(
                                    run=run,
                                    project=existing,
                                    change_type="updated",
                                    previous_hash=prev_hash,
                                    new_hash=payload_hash,
                                )
                                dept_updated += 1
                        else:
                            new_proj = InvestmentProject.objects.create(
                                scope_key=MEF_SCOPE_KEY,
                                codigo_inversion=cui,
                                codigo_snip=snip,
                                nombre=nombre,
                                funcion=func,
                                departamento=dep,
                                provincia=prov,
                                distrito=dist,
                                nivel=nivel,
                                estado=estado,
                                costo_actualizado=costo,
                                presupuesto_ejecutado=devengado,
                                avance_ejecucion=avance,
                                latitud=y,
                                longitud=x,
                                geometry=geom,
                                raw_payload=attr,
                                payload_hash=payload_hash,
                                last_run=run,
                                active=True,
                            )
                            InvestmentChange.objects.create(
                                run=run,
                                project=new_proj,
                                change_type="inserted",
                                previous_hash="",
                                new_hash=payload_hash,
                            )
                            dept_inserted += 1

                offset += len(features)
                self.stdout.write(f"    Procesados {offset}/{dept_count} registros...")

            self.stdout.write(
                f"  Resultado {dept}: +{dept_inserted} nuevos, ~{dept_updated} actualizados, ={dept_unchanged} sin cambios."
            )
            total_inserted += dept_inserted
            total_updated += dept_updated
            total_unchanged += dept_unchanged

        run.status = "PARTIAL_FAILURE" if failed_pages > 0 else "SUCCESS"
        run.finished_at = timezone.now()
        run.records_received = total_inserted + total_updated + total_unchanged
        run.records_synced = total_inserted + total_updated
        run.inserted = total_inserted
        run.updated = total_updated
        run.unchanged = total_unchanged
        run.save()

        self.stdout.write(self.style.SUCCESS(f"\n=== SINCRONIZACIÓN GEOINVIERTE COMPLETADA ==="))
        self.stdout.write(f"Total Nuevos Insertados: {total_inserted}")
        self.stdout.write(f"Total Actualizados: {total_updated}")
        self.stdout.write(f"Total Sin Cambios: {total_unchanged}")

        if not skip_linking:
            self.stdout.write("\n🔗 Ejecutando vinculación espacial con Centros Poblados y Cuencas...")
            link_res = link_scope(MEF_SCOPE_KEY, distance_m=10000)
            self.stdout.write(
                self.style.SUCCESS(
                    f"Vínculos generados: {link_res.get('links')} para {link_res.get('projects')} proyectos."
                )
            )
