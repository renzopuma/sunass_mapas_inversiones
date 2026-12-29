"""Sanea (aditivamente) el impacto conexiones x duración de las interrupciones. No toca el dato crudo."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone

from django.core.management.base import BaseCommand, CommandError

from apps.catalog.interrupciones_saneamiento import PARAMS_SENSIBILIDAD, Params
from apps.catalog.interrupciones_saneamiento_loader import (
    REFERENCIA_EPS_DEFAULT,
    cargar_referencia_eps,
    ejecutar,
    limpiar,
)


class Command(BaseCommand):
    help = (
        "Calcula catalog_interrupcionimpactosaneado (1:1 con el evento): calidad de conexiones, vigencia, "
        "duración e impacto saneados, duplicados y variante de sensibilidad. Idempotente; --limpiar lo revierte. "
        "No modifica columnas crudas ni tablas T2."
    )

    def add_arguments(self, parser):
        d, s = Params(), PARAMS_SENSIBILIDAD
        parser.add_argument("--dry-run", action="store_true", help="Calcula y resume sin escribir.")
        parser.add_argument("--umbral-atipico", type=float, default=d.umbral_atipico,
                            help="k: atípico si conexiones > k x P99 de la EPS (por defecto %(default)s).")
        parser.add_argument("--umbral-atipico-sens", type=float, default=s.umbral_atipico)
        parser.add_argument("--vigencia-max-dias", type=float, default=d.vigencia_max_dias,
                            help="Edad máxima absoluta de un abierto vigente (días).")
        parser.add_argument("--vigencia-max-dias-sens", type=float, default=s.vigencia_max_dias)
        parser.add_argument("--duracion-max-h", type=float, default=d.duracion_max_h)
        parser.add_argument("--ahora", default=None,
                            help="Fecha de referencia ISO-8601 (por defecto, la última descarga de la carga).")
        parser.add_argument("--referencia-eps", default=str(REFERENCIA_EPS_DEFAULT),
                            help="JSON con viviendas INEI por EPS ('ninguna' para no usarlo).")
        parser.add_argument("--sin-sensibilidad", action="store_true")
        parser.add_argument("--limpiar", action="store_true", help="Borra la tabla derivada (revierte) y termina.")
        parser.add_argument("--json", action="store_true", help="Resumen en JSON.")

    def handle(self, *args, **opts):
        if opts["limpiar"]:
            n = limpiar()
            self.stdout.write(f"Filas saneadas eliminadas: {n} (el dato crudo no se tocó)")
            return
        ahora = None
        if opts["ahora"]:
            try:
                ahora = datetime.fromisoformat(opts["ahora"])
            except ValueError as exc:
                raise CommandError(f"--ahora inválido: {exc}") from exc
            if ahora.tzinfo is None:
                ahora = ahora.replace(tzinfo=timezone.utc)
        ref = None if opts["referencia_eps"].lower() == "ninguna" else cargar_referencia_eps(opts["referencia_eps"])
        params = replace(Params(), umbral_atipico=opts["umbral_atipico"],
                         vigencia_max_dias=opts["vigencia_max_dias"], duracion_max_h=opts["duracion_max_h"])
        sens = None if opts["sin_sensibilidad"] else replace(
            params, umbral_atipico=opts["umbral_atipico_sens"], vigencia_max_dias=opts["vigencia_max_dias_sens"])
        r = ejecutar(params=params, params_sens=sens, ahora=ahora, ref_eps=ref or {}, dry_run=opts["dry_run"])
        if opts["json"]:
            self.stdout.write(json.dumps(r, indent=2, ensure_ascii=False, sort_keys=True))
            return
        titulo = "DRY-RUN (no se escribió nada)" if r.get("dry_run") else "Saneamiento escrito"
        self.stdout.write(f"{titulo}: {r['eventos']} eventos, ahora_ref={r.get('ahora_ref')}, reglas {r.get('version_reglas')}")
        for k in ("por_vigencia", "por_calidad_conexiones", "por_calidad_impacto"):
            self.stdout.write(f"  {k}: {r[k]}")
        self.stdout.write(
            f"  conexiones-hora: crudo={r['conexiones_hora_crudo_total']:,} saneado={r['conexiones_hora_saneado_total']:,} "
            f"acotado={r['conexiones_hora_acotado_total']:,} ranking_espacial={r['conexiones_hora_saneado_ranking_espacial']:,}"
        )
        self.stdout.write(f"  huella_md5: {r['huella_md5']}")
