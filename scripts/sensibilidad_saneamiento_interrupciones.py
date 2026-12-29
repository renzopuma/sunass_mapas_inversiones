from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "water_monitor.settings")


def main() -> None:
    import django

    django.setup()
    from django.db.models import Max

    from apps.catalog.interrupciones_saneamiento import Params, sanear_lote
    from apps.catalog.interrupciones_saneamiento_loader import (
        REFERENCIA_EPS_DEFAULT,
        cargar_referencia_eps,
        leer_eventos,
    )
    from apps.catalog.models import InterrupcionServicio, SectorUnidadT2

    ahora = InterrupcionServicio.objects.aggregate(m=Max("downloaded_at"))["m"]
    eventos, crudos = leer_eventos()
    ref = cargar_referencia_eps(REFERENCIA_EPS_DEFAULT)
    n15, n1 = {}, {}
    for sid, nivel, nodo in SectorUnidadT2.objects.filter(es_principal=True).values_list(
        "sector_id", "nivel", "node_id"
    ):
        (n15 if nivel == "t2-n1_5" else n1)[sid] = nodo
    sector_de = {e.objectid: e.sector_id for e in eventos}
    eps_de = {e.objectid: e.eps for e in eventos}

    def agg(res, clave_fn, campo="impacto_saneado", filtro="apto_ranking_espacial", canon=False):
        d = defaultdict(float)
        for r in res:
            if not r[filtro] or r[campo] is None:
                continue
            if canon and not r["es_canonico_evento"]:
                continue
            k = clave_fn(r["objectid"])
            if k is not None:
                d[k] += r[campo]
        return d

    def top(d, n):
        return [k for k, _ in sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]

    def corrida(params, ref_eps):
        return sanear_lote(eventos, params, ahora, ref_eps)

    def metricas(res):
        m = {
            "total": round(sum(r["impacto_saneado"] or 0 for r in res)),
            "atipicos": sum(1 for r in res if r["calidad_conexiones"] == "atipica_alta"),
            "vigentes": sum(1 for r in res if r["vigencia"] == "activo_vigente"),
            "sin_duracion": sum(1 for r in res if r["calidad_impacto"] == "parcial_sin_duracion"),
            "vigente_ch": round(
                sum((r["impacto_saneado"] or 0) for r in res if r["vigencia"] == "activo_vigente")
            ),
        }
        a15 = agg(res, lambda o: n15.get(sector_de[o]))
        a1 = agg(res, lambda o: n1.get(sector_de[o]))
        aeps = agg(res, lambda o: eps_de[o], filtro="apto_ranking_eps")
        aeps_d = agg(res, lambda o: eps_de[o], filtro="apto_ranking_eps", canon=True)
        asec = agg(res, lambda o: sector_de[o])
        m["top15_n15"] = top(a15, 15)
        m["top10_n1"] = top(a1, 10)
        m["top5_eps"] = top(aeps, 5)
        m["top5_eps_dedup"] = top(aeps_d, 5)
        m["eps_top1"] = (top(aeps, 1)[0], round(100 * max(aeps.values()) / sum(aeps.values()), 1))
        m["eps_top1_dedup"] = (
            top(aeps_d, 1)[0],
            round(100 * max(aeps_d.values()) / sum(aeps_d.values()), 1),
        )
        m["n15_top1"] = (top(a15, 1)[0], round(100 * max(a15.values()) / sum(a15.values()), 1))
        m["sector_top1"] = (
            top(asec, 1)[0],
            round(100 * max(asec.values()) / sum(asec.values()), 1),
        )
        m["total_n15_dedup"] = round(
            sum(agg(res, lambda o: n15.get(sector_de[o]), canon=True).values())
        )
        m["top15_n15_dedup"] = top(agg(res, lambda o: n15.get(sector_de[o]), canon=True), 15)
        ev = max((r for r in res if r["impacto_saneado"]), key=lambda r: r["impacto_saneado"])
        m["evento_max"] = (
            ev["objectid"],
            round(ev["impacto_saneado"]),
            round(100 * ev["impacto_saneado"] / m["total"], 2),
        )
        return m

    base = metricas(corrida(Params(), ref))
    out = {"base": base, "grid": []}
    crudo15 = defaultdict(float)
    crudo1 = defaultdict(float)
    for o, c in crudos.items():
        if c["impacto"] and sector_de[o] in n15:
            crudo15[n15[sector_de[o]]] += c["impacto"]
            crudo1[n1[sector_de[o]]] += c["impacto"]
    out["crudo_top15_n15"] = top(crudo15, 15)
    out["crudo_top10_n1"] = top(crudo1, 10)

    def solapa(a, b):
        return len(set(a) & set(b))

    def fila(nombre, params, ref_eps):
        m = metricas(corrida(params, ref_eps))
        return {
            "caso": nombre,
            "total": m["total"],
            "atipicos": m["atipicos"],
            "vigentes": m["vigentes"],
            "sin_duracion": m["sin_duracion"],
            "overlap_top15_n15_vs_base": solapa(m["top15_n15"], base["top15_n15"]),
            "mismo_orden_top5_n15": m["top15_n15"][:5] == base["top15_n15"][:5],
            "overlap_top10_n1_vs_base": solapa(m["top10_n1"], base["top10_n1"]),
            "eps_top1": m["eps_top1"],
            "n15_top1": m["n15_top1"],
            "sector_top1": m["sector_top1"],
            "evento_max": m["evento_max"],
            "top5_eps": m["top5_eps"],
        }

    for k in (2, 3, 5, 10):
        out["grid"].append(fila(f"k={k} vig=7", replace(Params(), umbral_atipico=k), ref))
    for v in (3, 7, 14, 30):
        out["grid"].append(fila(f"k=3 vig={v}", replace(Params(), vigencia_max_dias=v), ref))
    out["grid"].append(fila("k=3 vig=7 sin referencia INEI", Params(), {}))
    out["grid"].append(
        fila(
            "k=5 vig=14 sin referencia INEI",
            replace(Params(), umbral_atipico=5, vigencia_max_dias=14),
            {},
        )
    )
    out["grid"].append(
        fila("k=3 vig=7 dur_max=336h", replace(Params(), duracion_max_h=336), ref)
    )
    out["grid"].append(
        fila("k=3 vig=7 pctl_dur=0.95", replace(Params(), percentil_duracion=0.95), ref)
    )
    out["grid"].append(
        fila("k=3 vig=7 pctl_dur=0.999", replace(Params(), percentil_duracion=0.999), ref)
    )
    print(json.dumps(out, indent=1, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
