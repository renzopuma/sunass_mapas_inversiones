"""Concilia los sectores de interrupciones con las unidades T2 N1/N1.5 (no modifica T2)."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from apps.catalog.conciliacion_interrupciones import (
    ESPERADOS,
    UMBRAL_DOMINANTE,
    conciliar,
    diagnosticar_desfase,
    sensibilidad_buffers,
)


class Command(BaseCommand):
    help = (
        "Reconstruye catalog_sectorunidadt2 y catalog_sectorconciliacion: cada sector con polígono recibe "
        "el N1 y el N1.5 de mayor solape (CRS de área igual). No modifica N1, N1.5 ni N2."
    )

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Calcula y resume sin escribir.")
        parser.add_argument("--umbral-dominante", type=float, default=UMBRAL_DOMINANTE)
        parser.add_argument("--buffer-m", type=float, default=0.0, help="Buffer del sector en metros (sensibilidad).")
        parser.add_argument("--geometry-version", default=None)
        parser.add_argument(
            "--sensibilidad",
            action="store_true",
            help="Además, reasigna con buffers de 100 y 500 m (sin escribir) y reporta cambios de N1.5.",
        )
        parser.add_argument(
            "--verificar-desfase",
            action="store_true",
            help="Solo lectura: falla si la tabla puente no corresponde a las unidades T2 activas (p. ej. tras recargar T2).",
        )
        parser.add_argument("--json", action="store_true", help="Resumen en JSON.")

    def handle(self, *args, **opts):
        if opts["verificar_desfase"]:
            d = diagnosticar_desfase()
            if d["desfasada"]:
                raise CommandError(
                    "Tabla puente desfasada respecto de T2: " + "; ".join(d["motivos"])
                    + ". Ejecute conciliar_interrupciones_t2."
                )
            self.stdout.write(f"Tabla puente al día (versiones T2 activas: {d['versiones_activas']}).")
            return
        r = conciliar(
            buffer_m=opts["buffer_m"],
            umbral_dominante=opts["umbral_dominante"],
            dry_run=opts["dry_run"],
            geometry_version=opts["geometry_version"],
        )
        for nivel, esperado in ESPERADOS.items():
            real = r["unidades_totales"].get(nivel, 0)
            if real != esperado:
                self.stderr.write(f"ADVERTENCIA: {nivel} tiene {real} unidades activas (esperado {esperado}).")
        if opts["sensibilidad"]:
            sens = sensibilidad_buffers((100, 500), geometry_version=opts["geometry_version"])
            r["sensibilidad"] = {str(k): {kk: vv for kk, vv in v.items() if kk != "cambian_ids"} for k, v in sens.items()}
        if opts["json"]:
            self.stdout.write(json.dumps(r, indent=2, ensure_ascii=False, sort_keys=True))
            return
        titulo = "DRY-RUN (no se escribió nada)" if r["dry_run"] else "Conciliación escrita"
        self.stdout.write(f"{titulo}: buffer {r['buffer_m']} m, umbral dominante {r['umbral_dominante']}, "
                          f"CRS ESRI:{r['crs_metrico']}, geometría {r['geometry_version']}")
        self.stdout.write(f"Sectores: {r['sectores']}")
        for estado, n in sorted(r["estados"].items()):
            self.stdout.write(f"  {estado}: {n}")
        self.stdout.write(f"N1.5 principal con una sola unidad: {r['n1_5_unico']}; con varias: {r['n1_5_varios']}")
        self.stdout.write(f"Coherencia N1 directo vs padre del N1.5: {r['coherencia_n1']}")
        self.stdout.write(f"Banderas: {r['flags']}")
        self.stdout.write(f"Filas puente: {r['filas_puente']}")
        self.stdout.write(
            "Unidades con al menos un sector principal: "
            + ", ".join(f"{n} {r['unidades_con_sectores'][n]}/{r['unidades_totales'][n]}" for n in r["unidades_totales"])
        )
        for b, v in r.get("sensibilidad", {}).items():
            self.stdout.write(f"Sensibilidad buffer {b} m: {v}")
