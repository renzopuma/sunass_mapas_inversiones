"""Lee los `forma_<REGION>.zip` (árbol con forma, hojas exactas) y los presenta como `T2Artifact` del esquema T2.

Mapeo de niveles (el mismo de `region_forma.NIVELES`): macro = unión de sus regiones (macro desde decisiones_t2.csv);
region (prof. 2); n1 = eje (prof. 3); n1_5 = nodos de prof. 4; n2 = terminales. Un terminal de prof. 4 se promueve a N2
con id `<id>.1` (misma convención que el importador del runner); un terminal de prof. >= 5 es N2 directamente y su
`padre_id` es su ancestro de prof. 4. Los nodos internos de prof. >= 5 no se publican. La geometría de cada nodo es la
exacta del ZIP (disolución de sus hojas): `geom == geom_original`; no hay derivación ni partición posterior.
Los ZIP son datos no confiables: solo se leen miembros Parquet con pyarrow y no se extrae nada a disco.
"""
from __future__ import annotations

import csv
import hashlib
import io
from pathlib import Path
from zipfile import ZipFile

import pyarrow.parquet as pq
from shapely import unary_union
from shapely.wkb import dumps as dump_wkb, loads as load_wkb

from .derivacion import SourceNode, T2Artifact, _as_multipolygon

MIEMBROS = ("arbol.parquet", "hojas.parquet", "nodos_geom.parquet", "hoja_nodo.parquet", "informe_tests.json")
PROF_REGION, PROF_EJE, PROF_N15 = 2, 3, 4


def _leer(zf: ZipFile, nombre: str, columnas=None):
    return pq.read_table(io.BytesIO(zf.read(nombre)), columns=columnas).to_pylist()


def _wkb_multi(geom):
    g = _as_multipolygon(geom)
    return g, dump_wkb(g)


def leer_macros(csv_path: Path) -> dict[str, str]:
    """id_region -> macro (decisiones_t2.csv: cod_prov,nombdep,nombprov,id_region,macro)."""
    out: dict[str, str] = {}
    with open(csv_path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if out.setdefault(r["id_region"], r["macro"]) != r["macro"]:
                raise ValueError(f"región {r['id_region']} con dos macros en {csv_path}")
    return out


def read_forma_dir(directorio: str | Path, decisiones_csv: str | Path):
    """Devuelve (T2Artifact, hojas) con hojas = [(id_hoja, n2_id, MultiPolygon)]."""
    base = Path(directorio)
    zips = sorted(base.glob("*/forma_*.zip")) or sorted(base.glob("forma_*.zip"))
    if not zips:
        raise ValueError(f"no hay forma_<REGION>.zip en {base}")
    macros = leer_macros(Path(decisiones_csv))
    h = hashlib.sha256()
    nodes = {k: {} for k in ("macro", "region", "n1", "n1_5", "n2")}
    hoja_n2: dict[str, str] = {}
    hojas = []
    arbol_all: dict[str, dict] = {}
    for zp in zips:
        sha = hashlib.sha256(zp.read_bytes()).hexdigest()
        h.update(f"{zp.name}:{sha}\n".encode())
        with ZipFile(zp) as zf:
            faltan = [m for m in MIEMBROS if m not in zf.namelist()]
            if faltan:
                raise ValueError(f"{zp.name}: faltan miembros {faltan}")
            arbol = {r["id_nodo"]: r for r in _leer(zf, "arbol.parquet")}
            geoms = {r["id_nodo"]: r["wkb"] for r in _leer(zf, "nodos_geom.parquet")}
            if set(arbol) != set(geoms):
                raise ValueError(f"{zp.name}: arbol y nodos_geom no coinciden")
            arbol_all.update(arbol)
            term = {i for i, r in arbol.items() if r["terminal"]}
            for i, r in arbol.items():
                p = int(r["profundidad"])
                if p < PROF_REGION or (p > PROF_N15 and i not in term):
                    continue
                nivel = {PROF_REGION: "region", PROF_EJE: "n1", PROF_N15: "n1_5"}.get(p, "n2")
                if p == PROF_REGION and i in term:
                    raise ValueError(f"{zp.name}: región terminal ({i}); no soportado")
                g, wkb = _wkb_multi(load_wkb(bytes(geoms[i])))
                padre = r["padre"]
                if nivel == "n2":
                    a = padre
                    while int(arbol[a]["profundidad"]) > PROF_N15:
                        a = arbol[a]["padre"]
                    padre = a
                nodes[nivel][i] = SourceNode(i, nivel, padre, p, g, wkb, _props(r, nivel), False, g)
                if i in term and p <= PROF_N15:
                    # terminal poco profundo: cadena de promovidos `<id>.1` hasta N2 (convención del runner)
                    prev, pid_prev = nodes[nivel][i], i
                    for niv in [n for n in ("n1_5", "n2") if (n == "n1_5" and p < PROF_N15) or n == "n2"]:
                        pid = f"{pid_prev}.1"
                        pr = dict(prev.propiedades)
                        pr.update({"n_hijos": 0, "promovido_desde": i, "n2_terminal_id": f"{i}.1" + (".1" if niv == "n1_5" else "")})
                        nodes[niv][pid] = SourceNode(pid, niv, pid_prev, p, g, wkb, pr, True, g)
                        prev, pid_prev = nodes[niv][pid], pid
            terminal_de = {}
            for r in _leer(zf, "hoja_nodo.parquet"):
                if r["id_nodo"] in term:
                    terminal_de[r["id_hoja"]] = r["id_nodo"]
            for r in _leer(zf, "hojas.parquet"):
                hid = r["id_hoja"]
                t = terminal_de[hid]
                while t not in nodes["n2"]:
                    t = f"{t}.1"
                hoja_n2[hid] = t
                hojas.append((hid, t, _as_multipolygon(load_wkb(bytes(r["wkb"])))))
    # macros: unión de sus regiones
    for rid, reg in nodes["region"].items():
        if rid not in macros:
            raise ValueError(f"región {rid} sin macro en decisiones")
        reg.padre_id = macros[rid]
    for m in sorted(set(macros[r] for r in nodes["region"])):
        hijos = [n for n in nodes["region"].values() if n.padre_id == m]
        g = _as_multipolygon(unary_union([n.geom for n in hijos]))
        pr = {k: sum(int(n.propiedades.get(k) or 0) for n in hijos)
              for k in ("pob", "pob_obs", "n_hojas", "n_ccpp")}
        pr.update({"n_hijos": len(hijos), "prof_origen": 1, "nivel_fuente": "macro"})
        nodes["macro"][m] = SourceNode(m, "macro", None, 1, g, dump_wkb(g), pr, False, g)
    art = T2Artifact(zips[0].parent, h.hexdigest(), nodes, hoja_n2)
    return art, hojas


def _props(r: dict, nivel: str) -> dict:
    return {
        "pob": int(r.get("pob") or 0), "pob_obs": int(r.get("pob_obs") or 0),
        "n_hojas": int(r.get("n_hojas") or 0), "n_ccpp": int(r.get("n_ccpp") or 0),
        "n_ccpp_urbana": 0, "n_ccpp_pequena_ciudad": 0, "n_ccpp_otros": 0,
        "n_hijos": int(r.get("n_hijos") or 0), "area_km2": float(r.get("area_m2") or 0) / 1e6,
        "polsby_popper": None, "prof_origen": int(r["profundidad"]), "terminal_fuente": bool(r["terminal"]),
        "nivel_fuente": str(r["nivel"]), "area_m2_fuente": float(r.get("area_m2") or 0), "n_huecos_fuente": 0,
        "pob_fuente": int(r.get("pob") or 0), "Sq": r.get("Sq"), "Q4": r.get("Q4"),
        "id_region": r.get("id_region"),
    }
