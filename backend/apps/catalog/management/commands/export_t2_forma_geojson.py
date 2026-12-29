"""Exporta de PostGIS (versión T2 FORMA) los GeoJSON que consumen el dashboard y `import_t2_geojson`.

Geometrías ORIGINALES (sin simplificar). Escribe `n1.geojson`, `n1_5.geojson`, `n2.geojson` e `indice.json` en `--out`
(por defecto `data/mapa_t2`). La fuente es `t2_nodo`: una sola verdad para BD y caché GeoJSON.
"""
from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from apps.catalog.models import T2Node, T2Version

NIVELES = (("n1", "N1", "n1.geojson"), ("n1_5", "N1.5", "n1_5.geojson"), ("n2", "N2", "n2.geojson"))
DEFAULT_OUT = Path(settings.REPO_ROOT) / "data" / "mapa_t2"


def _etiqueta(id_nodo: str) -> str:
    return id_nodo.rsplit("_", 1)[-1] if "_" in id_nodo else id_nodo


class Command(BaseCommand):
    help = "Exporta n1/n1_5/n2.geojson e indice.json desde una versión T2 FORMA."

    def create_parser(self, prog_name, subcommand, **kwargs):
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser):
        parser.add_argument("--version", dest="version", default=None)
        parser.add_argument("--out", type=Path, default=DEFAULT_OUT)

    def handle(self, *args, **o):
        qs = T2Version.objects.filter(id__startswith="t2-forma-").order_by("-creado_en")
        v = qs.filter(id=o["version"]).first() if o["version"] else qs.first()
        if v is None:
            raise CommandError("no hay versión t2-forma-*")
        out = o["out"]; out.mkdir(parents=True, exist_ok=True)
        padre_de = {}
        n_por_padre = {}
        for nivel, _, _ in NIVELES:
            for pid, in T2Node.objects.filter(version=v, nivel=nivel).values_list("padre_id"):
                n_por_padre[(nivel, pid)] = n_por_padre.get((nivel, pid), 0) + 1
        n2_por_n1 = Counter()
        n1_de_n15 = dict(T2Node.objects.filter(version=v, nivel="n1_5").values_list("id", "padre_id"))
        for pid, in T2Node.objects.filter(version=v, nivel="n2").values_list("padre_id"):
            n2_por_n1[n1_de_n15[pid]] += 1
        frag = {}
        for i, pid in sorted(n1_de_n15.items()):
            frag.setdefault(pid, []).append(i)
        conteos = {}
        with connection.cursor() as cur:
            cur.execute("SELECT nivel, id, ST_Area(geom::geography), ST_Perimeter(geom::geography) FROM t2_nodo "
                        "WHERE version_id=%s AND nivel IN ('n1','n1_5','n2')", [v.id])
            pp = {(n, i): (4 * math.pi * a / (p * p) if p else None) for n, i, a, p in cur.fetchall()}
        for nivel, etiqueta_nivel, nombre in NIVELES:
            feats = []
            for n in T2Node.objects.filter(version=v, nivel=nivel).order_by("id").iterator(chunk_size=500):
                pr = dict(n.propiedades)
                props = {
                    "id_nodo": n.id, "padre": n.padre_id, "nivel": etiqueta_nivel,
                    "pob": pr.get("pob", 0), "pob_ccpp": pr.get("pob_ccpp"),
                    "n_hojas": pr.get("n_hojas"), "n_ccpp": pr.get("n_ccpp"),
                    "n_ccpp_urbana": pr.get("n_ccpp_urbana"), "n_ccpp_pequena_ciudad": pr.get("n_ccpp_pequena_ciudad"),
                    "n_ccpp_otros": pr.get("n_ccpp_otros"),
                    "n2_hermanos": n_por_padre.get((nivel, n.padre_id)),
                    "polsby_popper": round(pp[(nivel, n.id)], 6) if pp.get((nivel, n.id)) else None,
                    "etiqueta": _etiqueta(n.id), "id_nodo_fuente": n.id, "nivel_fuente": pr.get("nivel_fuente"),
                    "id_region": pr.get("id_region"), "es_terminal": bool(pr.get("terminal_fuente")),
                    "promovido": n.es_terminal_promovido,
                }
                if nivel == "n1":
                    props.update(n1_sintetico=n.id, n1_canonico=n.id, n2_operativos=n2_por_n1[n.id], fragmentos_n1=frag.get(n.id, []))
                    props["n2_hermanos"] = n2_por_n1[n.id]
                elif nivel == "n1_5":
                    props.update(n1_sintetico=n.padre_id, n1_canonico=n.padre_id, n1_fragmento=n.id,
                                 n1_fragmento_original=n.id, nivel_operativo="N1.5", n2_operativos=n_por_padre.get(("n2", n.id), 0))
                else:
                    n1 = n1_de_n15[n.padre_id]
                    props.update(n1_sintetico=n1, n1_canonico=n1, n1_fragmento=n.padre_id,
                                 n1_fragmento_original=n.padre_id, nivel_operativo="N2", n2_del_n1=n2_por_n1[n1])
                feats.append({"type": "Feature", "properties": props, "geometry": json.loads(n.geom.geojson)})
            (out / nombre).write_text(json.dumps({"type": "FeatureCollection", "features": feats},
                                                 ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            conteos[nivel] = len(feats)
        indice = {"hash_salida": v.zip_sha256, "particion_version": v.id, "fuente": "FORMA (hojas exactas, λ=0,3)",
                  "geometria": "original, sin simplificar", "poblacion": "censo reportado (pob_obs)",
                  "conteos": conteos,
                  "canonicalizacion": {
                      "nivel": "N1", "regla": "N1 = eje de la región (profundidad 3 del árbol FORMA); sin fragmentos",
                      "n1_canonicos": conteos["n1"], "fragmentos_por_n1": sorted({n for (niv, _), n in n_por_padre.items() if niv == "n1_5"}),
                      "n2_agrupados_por_n1_canonico": conteos["n2"], "geometrias_disjuntas_sin_solape_de_area": True}, "archivos": {n: {"ruta": f"datos/{f}", "bytes": (out / f).stat().st_size}
                                                   for n, _, f in NIVELES}}
        (out / "indice.json").write_text(json.dumps(indice, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"exportado {conteos} de {v.id} a {out}"))
