"""Orquestación (BD) del saneamiento del impacto de interrupciones: lee crudo, escribe solo la tabla 1:1."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from django.db import transaction
from django.db.models import Max

from apps.catalog.interrupciones_saneamiento import (
    PARAMS_SENSIBILIDAD,
    VERSION_REGLAS,
    EventoEntrada,
    Params,
    sanear_lote,
)
from apps.catalog.models import InterrupcionImpactoSaneado, InterrupcionServicio

REFERENCIA_EPS_DEFAULT = Path(__file__).resolve().parent / "data" / "referencia_viviendas_eps_inei2017.json"
CAMPOS = [
    "version_reglas", "params", "ahora_ref", "vigencia", "edad_dias", "calidad_conexiones",
    "conexiones_saneadas", "conexiones_acotadas", "tope_conexiones", "duracion_saneada_h",
    "impacto_saneado_conexiones_hora", "impacto_acotado_conexiones_hora", "calidad_impacto",
    "apto_ranking_eps", "apto_ranking_espacial", "es_duplicado", "duplicado_de", "evento_clave",
    "n_filas_evento", "es_canonico_evento", "sector_geo_no_confiable", "flags", "vigencia_sens",
    "calidad_conexiones_sens", "conexiones_saneadas_sens", "duracion_saneada_sens_h",
    "impacto_saneado_sens_conexiones_hora", "calidad_impacto_sens", "calculado_at",
]


def cargar_referencia_eps(path: Path | str | None) -> dict[str, float]:
    if path is None:
        return {}
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {eps: float(v["viviendas"]) for eps, v in data["eps"].items()}


def leer_eventos() -> tuple[list[EventoEntrada], dict[int, dict[str, Any]]]:
    eventos, crudos = [], {}
    qs = InterrupcionServicio.objects.select_related("sector").order_by("objectid")
    for r in qs.iterator(chunk_size=5000):
        eventos.append(
            EventoEntrada(
                objectid=r.objectid,
                sector_id=r.sector_id,
                eps=r.eps_normalizada,
                tipo=r.tipo,
                situacion=r.situacion,
                conexiones=r.conexiones_afectadas,
                inicio=r.fecha_inicio,
                fin=r.fecha_fin_estimada,
                duracion_horas=r.duracion_horas,
                duracion_abierta=r.duracion_abierta,
                geo_no_confiable=bool(r.sector_id and r.sector.geometria_estado == "no_confiable"),
                codigo=r.codigo or "",
            )
        )
        crudos[r.objectid] = {"pk": r.pk, "impacto": r.impacto_conexiones_hora, "conexiones": r.conexiones_afectadas}
    return eventos, crudos


def huella(resultados: list[dict]) -> str:
    """md5 estable del resultado (sin ``calculado_at``): sirve para comparar dos corridas."""
    h = hashlib.md5()
    for r in sorted(resultados, key=lambda x: x["objectid"]):
        h.update(json.dumps(r, sort_keys=True, default=str).encode())
    return h.hexdigest()


def _suma(valores) -> float:
    return float(sum(v for v in valores if v is not None))


def resumir(resultados: list[dict], crudos: dict[int, dict[str, Any]]) -> dict[str, Any]:
    r = {}
    r["eventos"] = len(resultados)
    r["por_vigencia"] = dict(sorted(Counter(x["vigencia"] for x in resultados).items()))
    r["por_calidad_conexiones"] = dict(sorted(Counter(x["calidad_conexiones"] for x in resultados).items()))
    r["por_calidad_impacto"] = dict(sorted(Counter(x["calidad_impacto"] for x in resultados).items()))
    imp_crudo = defaultdict(float)
    imp_san = defaultdict(float)
    imp_vig = defaultdict(float)
    for x in resultados:
        c = crudos[x["objectid"]]["impacto"]
        imp_crudo[x["calidad_impacto"]] += c or 0.0
        imp_san[x["calidad_impacto"]] += x["impacto_saneado"] or 0.0
        imp_vig[x["vigencia"]] += x["impacto_saneado"] or 0.0
    r["conexiones_hora_crudo_total"] = round(_suma(c["impacto"] for c in crudos.values()))
    r["conexiones_hora_saneado_total"] = round(_suma(x["impacto_saneado"] for x in resultados))
    r["conexiones_hora_acotado_total"] = round(_suma(x["impacto_acotado"] for x in resultados))
    r["conexiones_hora_saneado_ranking_espacial"] = round(
        _suma(x["impacto_saneado"] for x in resultados if x["apto_ranking_espacial"])
    )
    r["conexiones_hora_crudo_por_calidad_impacto"] = {k: round(v) for k, v in sorted(imp_crudo.items())}
    r["conexiones_hora_saneado_por_calidad_impacto"] = {k: round(v) for k, v in sorted(imp_san.items())}
    r["conexiones_hora_saneado_por_vigencia"] = {k: round(v) for k, v in sorted(imp_vig.items())}
    if resultados and "sens" in resultados[0]:
        r["sensibilidad"] = {
            "conexiones_hora_saneado_total": round(_suma(x["sens"]["impacto_saneado"] for x in resultados)),
            "por_vigencia": dict(sorted(Counter(x["sens"]["vigencia"] for x in resultados).items())),
            "por_calidad_impacto": dict(sorted(Counter(x["sens"]["calidad_impacto"] for x in resultados).items())),
        }
    r["huella_md5"] = huella(
        [{k: v for k, v in x.items()} for x in resultados]
    )
    return r


def _fila(x: dict, pk: int, params: Params, ahora: datetime) -> InterrupcionImpactoSaneado:
    s = x.get("sens") or {}
    return InterrupcionImpactoSaneado(
        evento_id=pk,
        version_reglas=VERSION_REGLAS,
        params=params.as_dict(),
        ahora_ref=ahora,
        vigencia=x["vigencia"],
        edad_dias=x["edad_dias"],
        calidad_conexiones=x["calidad_conexiones"],
        conexiones_saneadas=x["conexiones_saneadas"],
        conexiones_acotadas=x["conexiones_acotadas"],
        tope_conexiones=x["tope_conexiones"],
        duracion_saneada_h=x["duracion_saneada_h"],
        impacto_saneado_conexiones_hora=x["impacto_saneado"],
        impacto_acotado_conexiones_hora=x["impacto_acotado"],
        calidad_impacto=x["calidad_impacto"],
        apto_ranking_eps=x["apto_ranking_eps"],
        apto_ranking_espacial=x["apto_ranking_espacial"],
        es_duplicado=x["es_duplicado"],
        duplicado_de=x["duplicado_de"],
        evento_clave=x["evento_clave"] or "",
        n_filas_evento=x["n_filas_evento"],
        es_canonico_evento=x["es_canonico_evento"],
        sector_geo_no_confiable=x["geo_no_confiable"],
        flags=x["flags"],
        vigencia_sens=s.get("vigencia", ""),
        calidad_conexiones_sens=s.get("calidad_conexiones", ""),
        conexiones_saneadas_sens=s.get("conexiones_saneadas"),
        duracion_saneada_sens_h=s.get("duracion_saneada_h"),
        impacto_saneado_sens_conexiones_hora=s.get("impacto_saneado"),
        calidad_impacto_sens=s.get("calidad_impacto", ""),
    )


def limpiar() -> int:
    """Revierte el saneamiento: borra solo la tabla derivada (el crudo no se toca)."""
    n, _ = InterrupcionImpactoSaneado.objects.all().delete()
    return n


def ejecutar(
    *,
    params: Params,
    params_sens: Params | None = PARAMS_SENSIBILIDAD,
    ahora: datetime | None = None,
    ref_eps: dict[str, float] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    if ahora is None:
        ahora = InterrupcionServicio.objects.aggregate(m=Max("downloaded_at"))["m"]
    if ahora is None:
        return {"eventos": 0, "mensaje": "sin eventos"}
    eventos, crudos = leer_eventos()
    resultados = sanear_lote(eventos, params, ahora, ref_eps or {}, params_sens=params_sens)
    resumen = resumir(resultados, crudos)
    resumen.update(
        dry_run=dry_run, ahora_ref=ahora.isoformat(), version_reglas=VERSION_REGLAS, params=params.as_dict(),
        params_sens=params_sens.as_dict() if params_sens else None,
        eps_con_referencia=len(ref_eps or {}),
    )
    if dry_run:
        return resumen
    filas = [_fila(x, crudos[x["objectid"]]["pk"], params, ahora) for x in resultados]
    update_fields = [c for c in CAMPOS]
    with transaction.atomic():
        for i in range(0, len(filas), 2000):
            InterrupcionImpactoSaneado.objects.bulk_create(
                filas[i : i + 2000],
                update_conflicts=True,
                unique_fields=["evento"],
                update_fields=update_fields,
            )
        InterrupcionImpactoSaneado.objects.exclude(evento_id__in=[f.evento_id for f in filas]).delete()
    return resumen
