"""Asigna cada ficha de inversion (resultado del pipeline LLM) a nodos T-v2 N2 y N1.

Evidencia, de mas precisa a menos (un CUI puede tener varias; los nodos se unen):
  coordenada : latitud/longitud validas de la ficha -> punto en poligono N2 (si cae fuera de
               un N2 pero dentro de un N1, solo se asigna el N1).
  ccpp       : CCPP imputados por el LLM (nivel A/B) -> nodo del CCPP en hoja_nodo.parquet.
  distrito   : solo si no hay coordenada ni CCPP: todos los nodos que contienen CCPP del
               distrito de la ficha (procedencia ficha|coordenadas|texto; el alcance
               potencial NO se expande a nodos).

Salida (gitignored): data/mapa_t2/inversiones_nodo.json, que sirve la API.
Solo lectura de la BD (SELECT). Uso desde la raiz del repo:
  python scripts/fichas_llm/asignar_nodos.py
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]
BACKEND = RAIZ / "backend"
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(BACKEND))

DATOS = RAIZ / "data/mapa_t2"
ZIP_T2 = Path(os.environ.get("T2_ZIP", str(RAIZ / "data/local/t2_colab/resultados_T2.zip")))
PROF_N1, PROF_N2 = 4, 5
TOLERANCIA_GRADOS = 0.02  # ~2 km: poligonos N2 simplificados dejan huecos en el borde
ORDEN_VIA = {"coordenada": 0, "ccpp": 1, "distrito": 2}

Q_FINANZAS = """
SELECT row_to_json(x)::text FROM (
  SELECT DISTINCT ON (codigo_inversion) codigo_inversion AS cui, latitud, longitud,
         costo_actualizado, presupuesto_ejecutado, avance_ejecucion, nombre
  FROM core_investmentproject
  ORDER BY codigo_inversion, active DESC, updated_at DESC
) x
"""


def leer_jsonl(ruta):
    filas = []
    with open(ruta, encoding="utf-8") as f:
        for linea in f:
            try:
                filas.append(json.loads(linea))
            except ValueError:
                continue
    return filas


def cargar_estructura(zip_t2, datos):
    """ccpp -> (n2, n1_canonico); poligonos N2/N1; ubigeo -> CCPP."""
    import pyarrow.parquet as pq
    from shapely.geometry import shape

    n1 = json.loads((datos / "n1.geojson").read_text(encoding="utf-8"))["features"]
    n2 = json.loads((datos / "n2.geojson").read_text(encoding="utf-8"))["features"]
    n1_ids = {f["properties"]["id_nodo"] for f in n1}
    frag_a_n1 = {fr: f["properties"]["id_nodo"] for f in n1
                 for fr in f["properties"].get("fragmentos_n1", [])}
    n2_a_n1 = {f["properties"]["id_nodo"]: f["properties"]["n1_canonico"] for f in n2}

    with zipfile.ZipFile(zip_t2) as zf:
        tabla = pq.read_table(io.BytesIO(zf.read("hoja_nodo.parquet")),
                              columns=["id_hoja", "profundidad", "id_nodo"]).to_pydict()
    por_prof = {PROF_N1: {}, PROF_N2: {}}
    macro_de_hoja, region_de_hoja = {}, {}
    for h, p, nodo in zip(tabla["id_hoja"], tabla["profundidad"], tabla["id_nodo"]):
        if p in por_prof:
            por_prof[p][str(h)] = str(nodo)
        elif p == 1:
            macro_de_hoja[str(h)] = str(nodo)
        elif p == 2:
            region_de_hoja[str(h)] = str(nodo)
    macro_de_region = {r: macro_de_hoja[h] for h, r in region_de_hoja.items() if h in macro_de_hoja}
    jerarquia = defaultdict(lambda: defaultdict(list))
    for f in n1:
        region = f["properties"]["padre"]
        jerarquia[macro_de_region.get(region, "SIN_MACRO")][region].append(f["properties"]["id_nodo"])

    ccpp_nodo = {}
    for h, frag in por_prof[PROF_N1].items():
        canon = frag_a_n1.get(frag, frag if frag in n1_ids else None)
        nodo2 = por_prof[PROF_N2].get(h)
        if nodo2 in n2_a_n1:
            canon = n2_a_n1[nodo2]
        else:
            nodo2 = None
        if canon is not None:
            ccpp_nodo[h] = (nodo2, canon)

    ubigeo_ccpp = defaultdict(list)
    for h in ccpp_nodo:
        ubigeo_ccpp[h[:6]].append(h)
    geoms2 = [(f["properties"]["id_nodo"], shape(f["geometry"])) for f in n2]
    geoms1 = [(f["properties"]["id_nodo"], shape(f["geometry"])) for f in n1]
    return ccpp_nodo, ubigeo_ccpp, geoms2, geoms1, n2_a_n1, {m: dict(r) for m, r in jerarquia.items()}


def cargar_estructura_forma(forma_dir, datos, decisiones):
    """Igual que `cargar_estructura` pero desde los `forma_<REGION>.zip` (árbol FORMA, hojas exactas).

    N1 = eje, N2 = terminal (con promovidos `<id>.1`); los polígonos salen de n1/n2.geojson ya exportados (originales)."""
    from shapely.geometry import shape
    from apps.catalog.t2_forma.lector_forma import read_forma_dir

    art, _ = read_forma_dir(forma_dir, decisiones)
    n1 = json.loads((datos / "n1.geojson").read_text(encoding="utf-8"))["features"]
    n2 = json.loads((datos / "n2.geojson").read_text(encoding="utf-8"))["features"]
    n2_a_n1 = {f["properties"]["id_nodo"]: f["properties"]["n1_canonico"] for f in n2}
    ccpp_nodo = {}
    for h, nodo2 in art.hoja_n2.items():
        if nodo2 in n2_a_n1 and not h.startswith("SINCCPP"):
            ccpp_nodo[h] = (nodo2, n2_a_n1[nodo2])
    ubigeo_ccpp = defaultdict(list)
    for h in ccpp_nodo:
        ubigeo_ccpp[h[:6]].append(h)
    jerarquia = defaultdict(lambda: defaultdict(list))
    for f in n1:
        region = f["properties"]["padre"]
        jerarquia[art.nodes["region"][region].padre_id][region].append(f["properties"]["id_nodo"])
    geoms2 = [(f["properties"]["id_nodo"], shape(f["geometry"])) for f in n2]
    geoms1 = [(f["properties"]["id_nodo"], shape(f["geometry"])) for f in n1]
    return ccpp_nodo, ubigeo_ccpp, geoms2, geoms1, n2_a_n1, {m: dict(r) for m, r in jerarquia.items()}


class Localizador:
    """Punto -> nodo (poligono que contiene, o el mas cercano dentro de la tolerancia)."""

    def __init__(self, geoms):
        from shapely.strtree import STRtree
        self.ids = [g[0] for g in geoms]
        self.geoms = [g[1] for g in geoms]
        self.arbol = STRtree(self.geoms)

    def buscar(self, lon, lat):
        from shapely.geometry import Point
        p = Point(lon, lat)
        for i in self.arbol.query(p, predicate="intersects"):
            return self.ids[int(i)]
        i = int(self.arbol.nearest(p))
        if self.geoms[i].distance(p) <= TOLERANCIA_GRADOS:
            return self.ids[i]
        return None


def asignar_proyecto(ficha, lat, lon, ccpp_nodo, ubigeo_ccpp, loc2, loc1, estado_coord, n2_a_n1,
                     descartes=None):
    """Devuelve {(n2|None, n1): via_mejor} para una ficha.

    La coordenada se descarta si su N1 no contiene CCPP de ningun distrito de la ficha
    (p. ej. coordenadas placeholder repetidas en el centro de Lima): manda el distrito.
    Si el distrito no tiene CCPP en el arbol no se puede verificar y se acepta."""
    nodos = {}
    n1_distritos = {
        ccpp_nodo[c][1]
        for e in ficha.get("ubigeos_beneficiados") or []
        if not e.get("potencial") and e.get("procedencia") != "alcance_potencial"
        for c in ubigeo_ccpp.get(e["ubigeo"], [])
    }

    def anotar(n2, n1, via):
        clave = (n2, n1)
        if clave not in nodos or ORDEN_VIA[via] < ORDEN_VIA[nodos[clave]]:
            nodos[clave] = via

    if estado_coord(lat, lon) == "valida":
        n2 = loc2.buscar(lon, lat)
        n1 = n2_a_n1[n2] if n2 is not None else loc1.buscar(lon, lat)
        if n1 is not None and n1_distritos and n1 not in n1_distritos:
            if descartes is not None:
                descartes["coordenada_fuera_del_distrito"] += 1
        elif n1 is not None:
            anotar(n2, n1, "coordenada")
    for cod in ficha.get("mencionados") or []:
        if cod in ccpp_nodo:
            anotar(*ccpp_nodo[cod], "ccpp")
    if not nodos:
        for e in ficha.get("ubigeos_beneficiados") or []:
            if e.get("potencial") or e.get("procedencia") == "alcance_potencial":
                continue
            for cod in ubigeo_ccpp.get(e["ubigeo"], []):
                anotar(*ccpp_nodo[cod], "distrito")
    return nodos


def construir(resultados, finanzas, estructura, estado_coord):
    ccpp_nodo, ubigeo_ccpp, geoms2, geoms1, n2_a_n1, _ = estructura
    loc2, loc1 = Localizador(geoms2), Localizador(geoms1)
    proyectos, por_nodo, stats = {}, defaultdict(dict), Counter()
    descartes = Counter()
    for r in resultados:
        cui = str(r["cui"])
        fin = finanzas.get(cui, {})
        nodos = asignar_proyecto(r, fin.get("latitud"), fin.get("longitud"), ccpp_nodo,
                                 ubigeo_ccpp, loc2, loc1, estado_coord, n2_a_n1, descartes)
        campos = r.get("campos_ficha") or {}
        costo = fin.get("costo_actualizado")
        ejec = fin.get("presupuesto_ejecutado")
        proyectos[cui] = {
            "nombre": fin.get("nombre") or "",
            "entidad": campos.get("uei") or campos.get("uep") or "",
            "formulador": campos.get("uf") or "",
            "monitorea": campos.get("opmi") or "",
            "tipo": r.get("tipo_norm") or "",
            "estado": r.get("estado") or "",
            "grupo": r.get("grupo") or "",
            "orden": r.get("orden"),
            "costo_actualizado": float(costo) if costo is not None else None,
            "presupuesto_ejecutado": float(ejec) if ejec is not None else None,
            "avance_pct": fin.get("avance_ejecucion"),
            "nivel_localizacion": r.get("nivel") or "",
            "n_nodos": len({n2 or n1 for n2, n1 in nodos}),
        }
        if not nodos:
            stats["sin_nodo"] += 1
            continue
        stats["con_nodo"] += 1
        stats["via_" + min((ORDEN_VIA[v], v) for v in nodos.values())[1]] += 1
        for (n2, n1), via in nodos.items():
            for nodo in (n2, n1):
                if nodo is None:
                    continue
                previo = por_nodo[nodo].get(cui)
                if previo is None or ORDEN_VIA[via] < ORDEN_VIA[previo]:
                    por_nodo[nodo][cui] = via
    # prioridad: activos primero, luego mas recientes (orden de cola ya refleja fecha desc)
    def clave(cui):
        p = proyectos[cui]
        return (p["grupo"] != "activo", p["orden"] if p["orden"] is not None else 10**9)
    salida = {n: [[c, v] for c, v in sorted(d.items(), key=lambda kv: clave(kv[0]))]
              for n, d in sorted(por_nodo.items())}
    stats.update(descartes)
    return proyectos, salida, dict(stats)


def acuerdo_coordenada_ccpp(resultados, finanzas, estructura, estado_coord):
    """Valida: de las fichas con coordenada valida y CCPP imputado, cuantas coinciden en N1."""
    ccpp_nodo, _, geoms2, geoms1, n2_a_n1, _ = estructura
    loc2 = Localizador(geoms2)
    ok = total = 0
    for r in resultados:
        fin = finanzas.get(str(r["cui"]), {})
        lat, lon = fin.get("latitud"), fin.get("longitud")
        cods = [c for c in (r.get("mencionados") or []) if c in ccpp_nodo]
        if not cods or estado_coord(lat, lon) != "valida":
            continue
        n2 = loc2.buscar(lon, lat)
        if n2 is None:
            continue
        total += 1
        ok += n2_a_n1[n2] in {ccpp_nodo[c][1] for c in cods}
    return ok, total


def fecha_max_registro(ruta_cola):
    import csv
    if not ruta_cola.is_file():
        return ""
    with open(ruta_cola, encoding="utf-8", newline="") as f:
        return max((fila.get("fecha_registro", "")[:10] for fila in csv.DictReader(f)), default="")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--resultados", default=str(RAIZ / "scripts/fichas_llm/salida/resultados.jsonl"))
    ap.add_argument("--zip-t2", default=str(ZIP_T2))
    ap.add_argument("--datos", default=str(DATOS))
    ap.add_argument("--forma-dir", default=None, help="carpeta con forma_<REGION>.zip (árbol FORMA); sustituye a --zip-t2")
    ap.add_argument("--decisiones", default=str(RAIZ / "data/local/t2_colab/decisiones_t2.csv"))
    a = ap.parse_args()
    import extraer
    datos = Path(a.datos)
    resultados = leer_jsonl(a.resultados)
    finanzas = {str(f["cui"]): f for f in extraer.psql_json(Q_FINANZAS)}
    estructura = (cargar_estructura_forma(Path(a.forma_dir), datos, a.decisiones) if a.forma_dir
                  else cargar_estructura(Path(a.zip_t2), datos))
    proyectos, por_nodo, stats = construir(resultados, finanzas, estructura, extraer.estado_coordenada)
    ok, total = acuerdo_coordenada_ccpp(resultados, finanzas, estructura, extraer.estado_coordenada)
    indice = json.loads((datos / "indice.json").read_text(encoding="utf-8"))
    meta = {
        "fuente": "MEF / Invierte.pe · fichas de saneamiento con extracción LLM de localidades",
        "unidad": "S/ (soles)",
        "n_proyectos": len(proyectos),
        "fecha_max_registro": fecha_max_registro(Path(a.resultados).parent / "cola.csv"),
        "hash_salida": indice.get("hash_salida"),
        "particion_version": indice.get("particion_version"),
        "estadisticas": stats,
        "acuerdo_coordenada_vs_ccpp_n1": {"coinciden": ok, "comparables": total},
    }
    destino = datos / "inversiones_nodo.json"
    destino.write_text(json.dumps({"meta": meta, "jerarquia": estructura[5], "proyectos": proyectos, "por_nodo": por_nodo},
                                  ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=1))
    print(f"escrito {destino} ({destino.stat().st_size/1e6:.1f} MB)")


if __name__ == "__main__":
    main()
