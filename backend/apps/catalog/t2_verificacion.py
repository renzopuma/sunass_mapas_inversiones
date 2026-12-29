"""Verificación G1-G3 de una versión T2 cargada en PostGIS (SQL + lectura del ZIP). Usada por
`manage.py verify_t2_original` y por los tests `slow`.

Reglas de medición (contrato G2): los residuales y solapes se miden en el PLANO 4326
(`ST_Area` en grados² por parte, escalado por (cos(lat)·111 319,49)²); proyectar slivers de 1e-16 deg² a
Albers/geography da cientos de m² de artefacto. Las áreas de unidades completas (anillos, IoU) van en geography.
"""

from __future__ import annotations

import csv
import math
from collections import Counter
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
from shapely.geometry import MultiPolygon, Polygon
from shapely.wkb import loads as load_wkb
from zipfile import ZipFile

from apps.catalog.t2_forma.derivacion import (
    _project_area,
    classify_population,
    read_artifact,
    read_ccpp_zip,
)

M_DEG = 111319.49079327357
LEVELS = ("macro", "region", "n1", "n1_5", "n2")
PARENT_CHILD = (("n1_5", "n2"), ("n1", "n1_5"), ("region", "n1"), ("macro", "region"))


def _planar(expr: str) -> str:
    """SQL: área en m² en el plano 4326 de una expresión geométrica (suma por partes, escala por cos(lat))."""

    return (f"(SELECT COALESCE(SUM(ST_Area(d.geom) * power(cos(radians(ST_Y(ST_Centroid(d.geom)))) * {M_DEG}, 2)), 0) "
            f"FROM ST_Dump({expr}) AS d)")


def _rows(cur, sql: str, params=()):
    cur.execute(sql, params)
    return cur.fetchall()


def _norm_multi_wkb(geom) -> bytes:
    g = geom if geom.geom_type == "MultiPolygon" else MultiPolygon([geom])
    return bytes(g.wkb)


# ----------------------------------------------------------------------------------------------- G1
def g1(cur, version: str, zip_path, map_csv) -> dict[str, Any]:
    out: dict[str, Any] = {}
    cnt = {n: (c, p) for n, c, p in _rows(cur, "SELECT nivel, count(*), count(*) FILTER (WHERE es_terminal_promovido) FROM t2_nodo WHERE version_id=%s GROUP BY nivel", [version])}
    out["conteos"] = {n: cnt.get(n, (0, 0))[0] for n in LEVELS}
    out["n2_promovidos"] = cnt.get("n2", (0, 0))[1]
    out["n2_regulares"] = out["conteos"]["n2"] - out["n2_promovidos"]
    mapa = {r["id_n2"]: r for r in csv.DictReader(open(map_csv, newline="", encoding="utf-8"))}
    with ZipFile(zip_path) as zf, zf.open("arbol.parquet") as fh:
        arbol = {r["id_nodo"]: r for r in pq.read_table(fh, columns=["id_nodo", "padre", "profundidad", "terminal", "n_hijos"]).to_pylist()}
    db = {(n, i): (p, r) for n, i, p, r in _rows(cur, "SELECT nivel, id, padre_id, propiedades->>'n1_5_runner_id' FROM t2_nodo WHERE version_id=%s", [version])}
    esperado: dict[tuple[str, str], str | None] = {}
    for nid, r in arbol.items():
        d = int(r["profundidad"])
        if d in (1, 2, 3):
            esperado[({1: "macro", 2: "region", 3: "n1"}[d], nid)] = r["padre"]
        elif d == 5:
            esperado[("n2", nid)] = mapa[nid]["n1_5_final"]
        elif d == 4 and r["terminal"] and int(r["n_hijos"] or 0) == 0:
            esperado[("n2", f"{nid}.1")] = mapa[f"{nid}.1"]["n1_5_final"]
    finales = {r["n1_5_final"]: r["n1"] for r in mapa.values()}
    for g, n1 in finales.items():
        esperado[("n1_5", g)] = n1
    faltan = sorted(set(esperado) - set(db))
    sobran = sorted(set(db) - set(esperado))
    padres_distintos = sorted(k for k in set(esperado) & set(db) if db[k][0] != esperado[k])
    out["ids_faltantes"], out["ids_sobrantes"], out["padres_distintos"] = len(faltan), len(sobran), len(padres_distintos)
    out["ejemplos"] = {"faltan": faltan[:3], "sobran": sobran[:3], "padres": padres_distintos[:3]}
    out["padre_n2_igual_al_csv"] = sum(1 for k, (p, _) in db.items() if k[0] == "n2" and p == mapa[k[1]]["n1_5_final"])
    out["n1_5_runner_en_propiedades"] = sum(1 for k, (_, r) in db.items() if k[0] == "n2" and r == mapa[k[1]]["n1_5_runner"])
    out["n1_5_runner_como_nodos"] = len({r["n1_5_runner"] for r in mapa.values()} & {k[1] for k in db if k[0] == "n1_5"})
    # geom_original byte a byte
    art = read_artifact(zip_path)
    esperado_wkb: dict[tuple[str, str], tuple[bytes, Any]] = {}
    for lvl in ("macro", "region", "n1", "n2"):
        for nid, n in art.nodes[lvl].items():
            esperado_wkb[(lvl, nid)] = (bytes(n.raw_wkb) if load_wkb(n.raw_wkb).geom_type == "MultiPolygon" else _norm_multi_wkb(n.geom_original), n.geom_original)
    byte_ok = geom_ok = 0
    malos: list[Any] = []
    por_nivel: dict[str, list[int]] = {l: [0, 0, 0] for l in ("macro", "region", "n1", "n2")}
    cur.execute("SELECT nivel, id, ST_AsBinary(geom_original) FROM t2_nodo WHERE version_id=%s AND geom_original IS NOT NULL", [version])
    visto = 0
    for lvl, nid, wkb in cur.fetchall():
        exp = esperado_wkb.get((lvl, nid))
        if exp is None:
            continue
        visto += 1
        por_nivel[lvl][0] += 1
        if bytes(wkb) == exp[0]:
            byte_ok += 1
            por_nivel[lvl][1] += 1
            geom_ok += 1
            por_nivel[lvl][2] += 1
        elif load_wkb(bytes(wkb)).equals_exact(exp[1], 0):
            geom_ok += 1
            por_nivel[lvl][2] += 1
        else:
            malos.append((lvl, nid))
    out["geom_original"] = {"comparados": visto, "esperados": len(esperado_wkb), "byte_a_byte": byte_ok, "geom_exacta": geom_ok,
                            "distintos": len(malos), "ejemplos": malos[:3], "por_nivel[cmp,byte,geom]": por_nivel}
    out["n1_5_geom_original_null"] = _rows(cur, "SELECT count(*) FROM t2_nodo WHERE version_id=%s AND nivel='n1_5' AND geom_original IS NULL", [version])[0][0]
    out["otros_niveles_con_original_null"] = _rows(cur, "SELECT count(*) FROM t2_nodo WHERE version_id=%s AND nivel<>'n1_5' AND geom_original IS NULL", [version])[0][0]
    # promovidos: geom_original = geo_prof_4 del N1.5 terminal del runner
    prom_ok = prom_tot = 0
    cur.execute("SELECT id, ST_AsBinary(geom_original) FROM t2_nodo WHERE version_id=%s AND nivel='n2' AND es_terminal_promovido", [version])
    for nid, wkb in cur.fetchall():
        prom_tot += 1
        term = art.nodes["n1_5"][nid.rsplit(".", 1)[0]]
        if load_wkb(bytes(wkb)).equals_exact(term.geom_original, 0):
            prom_ok += 1
    out["promovidos_geom_original_igual_geo_prof_4"] = [prom_ok, prom_tot]
    out["_artifact"] = art
    return out


# ----------------------------------------------------------------------------------------------- G2
def g2(cur, version: str, art=None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    out["validez"] = {n: {"total": t, "invalidas": inv, "vacias": vac, "srid_distinto": sr}
                      for n, t, inv, vac, sr in _rows(cur, """
        SELECT nivel, count(*), count(*) FILTER (WHERE NOT ST_IsValid(geom)), count(*) FILTER (WHERE ST_IsEmpty(geom)),
               count(*) FILTER (WHERE ST_SRID(geom) <> 4326) FROM t2_nodo WHERE version_id=%s GROUP BY nivel""", [version])}
    out["original_invalidas"] = _rows(cur, "SELECT count(*) FROM t2_nodo WHERE version_id=%s AND geom_original IS NOT NULL AND NOT ST_IsValid(geom_original)", [version])[0][0]
    out["padre_union_hijos"] = {}
    for padre, hijo in PARENT_CHILD:
        rows = _rows(cur, f"""
            SELECT p.id, {_planar('ST_SymDifference(p.geom, u.geom)')} AS m2
            FROM t2_nodo p JOIN LATERAL (SELECT ST_Union(c.geom) AS geom FROM t2_nodo c
                 WHERE c.version_id = p.version_id AND c.nivel = %s AND c.padre_id = p.id) u ON true
            WHERE p.version_id = %s AND p.nivel = %s ORDER BY m2 DESC""", [hijo, version, padre])
        out["padre_union_hijos"][f"{hijo}->{padre}"] = {"padres": len(rows), "max_m2": float(rows[0][1]) if rows else 0.0,
                                                          "argmax": rows[0][0] if rows else None, "mayores_1m2": sum(1 for r in rows if r[1] > 1)}
    out["solapes_hermanos"] = {}
    for padre, hijo in PARENT_CHILD:
        rows = _rows(cur, f"""
            SELECT a.padre_id, sum({_planar('ST_Intersection(a.geom, b.geom)')}) AS m2, max({_planar('ST_Intersection(a.geom, b.geom)')}) AS mx
            FROM t2_nodo a JOIN t2_nodo b ON b.version_id = a.version_id AND b.nivel = a.nivel AND b.padre_id = a.padre_id AND b.id > a.id
                 AND ST_Intersects(a.geom, b.geom)
            WHERE a.version_id = %s AND a.nivel = %s GROUP BY a.padre_id ORDER BY m2 DESC""", [version, hijo])
        out["solapes_hermanos"][hijo] = {"padres_con_pares": len(rows), "max_suma_por_padre_m2": float(rows[0][1]) if rows else 0.0,
                                         "padre": rows[0][0] if rows else None, "padres_sobre_1m2": sum(1 for r in rows if r[1] > 1),
                                         "max_par_m2": max((float(r[2]) for r in rows), default=0.0)}
    pares = _rows(cur, f"""
        SELECT a.id, b.id, {_planar('ST_Intersection(a.geom, b.geom)')} AS m2
        FROM t2_nodo a JOIN t2_nodo b ON b.version_id = a.version_id AND b.nivel = 'region' AND b.id > a.id AND ST_Intersects(a.geom, b.geom)
        WHERE a.version_id = %s AND a.nivel = 'region' ORDER BY m2 DESC""", [version])
    out["solapes_regiones"] = {"pares": len(pares), "suma_m2": float(sum(p[2] for p in pares)),
                               "mayores": [(p[0], p[1], round(float(p[2]), 1)) for p in pares[:3]]}
    # anillos interiores (geography): regla única, ninguno <10.000 m2 en ningún nodo; los mayores son vacíos derivados de los datos
    anillos = _rows(cur, """
        SELECT n.nivel, n.id, ST_Area(r.geom::geography) AS m2
        FROM t2_nodo n, LATERAL ST_Dump(n.geom) AS p, LATERAL ST_DumpRings(p.geom) AS r
        WHERE n.version_id = %s AND r.path[1] > 0""", [version])
    chicos = [a for a in anillos if a[2] < 10000]
    out["anillos"] = {"total": len(anillos), "menores_10000m2": len(chicos),
                      "ejemplos_menores": [(a[0], a[1], round(a[2], 1)) for a in chicos[:3]],
                      "mayores_o_iguales": len(anillos) - len(chicos)}
    # IoU geom vs geom_original (geography) para N1, N2, region; variación de área nacional por región
    iou = {}
    for lvl in ("region", "n1", "n2"):
        rows = _rows(cur, """
            SELECT id, ST_Area(ST_Intersection(geom, geom_original)::geography) / NULLIF(ST_Area(ST_Union(geom, geom_original)::geography), 0)
            FROM t2_nodo WHERE version_id = %s AND nivel = %s AND geom_original IS NOT NULL""", [version, lvl])
        vals = sorted((float(r[1]), r[0]) for r in rows)
        iou[lvl] = {"n": len(vals), "min": vals[0][0], "argmin": vals[0][1], "bajo_0.9999": sum(1 for v, _ in vals if v < 0.9999)}
    out["iou"] = iou
    a_geom, a_orig = _rows(cur, "SELECT sum(ST_Area(geom::geography)), sum(ST_Area(geom_original::geography)) FROM t2_nodo WHERE version_id=%s AND nivel='region'", [version])[0]
    out["variacion_area_regiones_pct"] = float(abs(a_geom - a_orig) / a_orig * 100)
    return out


def g2_huecos_nacionales(cur, version: str, art=None) -> dict[str, Any]:
    """Anillos interiores de la unión nacional de regiones (derivada vs `geo_prof_2` original), en geography.

    Regla única: ningún anillo <10.000 m² en la unión derivada; los ≥10.000 m² (vacíos) se listan desde los datos
    y deben coincidir con los de la fuente. No hay lista de ids.
    """

    cur.execute("DROP TABLE IF EXISTS t2v_nat")
    cur.execute("""CREATE TEMP TABLE t2v_nat AS
        SELECT 'derivada'::text AS src, ST_Union(geom) AS g FROM t2_nodo WHERE version_id=%s AND nivel='region'
        UNION ALL SELECT 'original', ST_Union(geom_original) FROM t2_nodo WHERE version_id=%s AND nivel='region'""", [version, version])
    rows = _rows(cur, """SELECT n.src, ST_Area(r.geom::geography)
        FROM t2v_nat n, LATERAL ST_Dump(n.g) p, LATERAL ST_DumpRings(p.geom) r WHERE r.path[1] > 0""")
    cur.execute("DROP TABLE t2v_nat")
    out: dict[str, Any] = {}
    for src in ("derivada", "original"):
        sel = [r[1] for r in rows if r[0] == src]
        out[src] = {"menores_10000m2": sum(1 for a in sel if a < 10000), "suma_menores_m2": round(sum(a for a in sel if a < 10000), 1),
                    "mayores_o_iguales": sum(1 for a in sel if a >= 10000),
                    "mayores_m2": sorted((round(a) for a in sel if a >= 10000), reverse=True)}
    out["vacios_iguales_a_la_fuente"] = out["derivada"]["mayores_m2"] == out["original"]["mayores_m2"]
    return out


def n15_runner_fidelidad(cur, version: str, art) -> dict[str, Any]:
    """INFORMATIVO: IoU (geography) de la unión de los N2 de cada N1.5 del runner (`n1_5_runner_id`) contra su `geo_prof_4`."""

    cur.execute("DROP TABLE IF EXISTS t2v_runner")
    cur.execute("CREATE TEMP TABLE t2v_runner (id text PRIMARY KEY, geom geometry(MultiPolygon,4326))")
    cur.executemany("INSERT INTO t2v_runner VALUES (%s, ST_GeomFromWKB(%s, 4326))",
                    [(i, bytes(n.geom_original.wkb)) for i, n in art.nodes["n1_5"].items()])
    rows = _rows(cur, """
        SELECT r.id, ST_Area(ST_Intersection(u.g, r.geom)::geography) / NULLIF(ST_Area(ST_Union(u.g, r.geom)::geography), 0)
        FROM t2v_runner r JOIN LATERAL (SELECT ST_Union(n.geom) AS g FROM t2_nodo n WHERE n.version_id=%s AND n.nivel='n2'
             AND n.propiedades->>'n1_5_runner_id' = r.id) u ON true""", [version])
    cur.execute("DROP TABLE t2v_runner")
    vals = sorted((float(v), i) for i, v in rows)
    return {"n": len(vals), "min": vals[0][0], "argmin": vals[0][1], "bajo_0.9999": sum(1 for v, _ in vals if v < 0.9999)}


def g2_residual_region(cur, version: str, region: str = "APURIMAC") -> dict[str, Any]:
    """Residual región derivada vs `geo_prof_2` (geom_original) en el plano 4326 y su origen (partes de la diferencia)."""

    row = _rows(cur, f"""SELECT {_planar('ST_SymDifference(geom, geom_original)')}, {_planar('ST_Difference(geom, geom_original)')},
                         {_planar('ST_Difference(geom_original, geom)')}
                         FROM t2_nodo WHERE version_id=%s AND nivel='region' AND id=%s""", [version, region])[0]
    partes = _rows(cur, f"""
        SELECT d.path[1], ST_Area(d.geom::geography), ST_AsText(ST_PointOnSurface(d.geom)),
               (SELECT count(*) FROM t2_nodo h, LATERAL ST_Dump(h.geom_original) p, LATERAL ST_DumpRings(p.geom) r
                WHERE h.version_id=%s AND h.nivel='region' AND h.id=%s AND r.path[1]>0 AND ST_Covers(r.geom, ST_PointOnSurface(d.geom)))
        FROM t2_nodo n, LATERAL ST_Dump(ST_SymDifference(n.geom, n.geom_original)) d
        WHERE n.version_id=%s AND n.nivel='region' AND n.id=%s ORDER BY 2 DESC LIMIT 10""", [version, region, version, region])
    return {"symdiff_m2": float(row[0]), "geom_menos_original_m2": float(row[1]), "original_menos_geom_m2": float(row[2]),
            "partes_mayores": [(p[0], round(float(p[1]), 2), p[2], int(p[3])) for p in partes]}


def region_residuals(cur, version: str) -> list[tuple[str, float]]:
    rows = _rows(cur, f"""SELECT id, {_planar('ST_SymDifference(geom, geom_original)')} FROM t2_nodo
                          WHERE version_id=%s AND nivel='region' ORDER BY 2 DESC""", [version])
    return [(r[0], float(r[1])) for r in rows]


# ----------------------------------------------------------------------------------------------- G3
def g3(cur, version: str, zip_path, ccpp_zip) -> dict[str, Any]:
    out: dict[str, Any] = {}
    puntos = read_ccpp_zip(ccpp_zip)
    out["ccpp_insumo"] = len(puntos)
    a = _rows(cur, "SELECT count(*), count(DISTINCT ccpp_id) FROM t2_ccpp_asignacion WHERE version_id=%s", [version])[0]
    out["filas_asignacion"], out["ccpp_distintos"] = a
    out["metodos"] = dict(_rows(cur, "SELECT metodo, count(*) FROM t2_ccpp_asignacion WHERE version_id=%s GROUP BY metodo", [version]))
    v = _rows(cur, "SELECT count(*), count(*) FILTER (WHERE distancia_m IS NOT NULL), min(distancia_m), max(distancia_m), count(*) FILTER (WHERE n1_id LIKE 'PUNO\\_%%') FROM t2_ccpp_asignacion WHERE version_id=%s AND metodo='vecindad'", [version])[0]
    out["vecindad"] = {"filas": v[0], "con_distancia": v[1], "min_m": v[2], "max_m": v[3], "en_puno": v[4]}
    out["lindero"] = _rows(cur, "SELECT metodo, n2_id, n1_5_id, n1_id, hoja_id FROM t2_ccpp_asignacion WHERE version_id=%s AND ccpp_id='0613090037'", [version])
    out["categorias"] = dict(_rows(cur, "SELECT categoria, count(*) FROM t2_ccpp_asignacion WHERE version_id=%s GROUP BY categoria", [version]))
    out["categoria_mal_clasificada"] = _rows(cur, """SELECT count(*) FROM t2_ccpp_asignacion WHERE version_id=%s AND categoria <>
        CASE WHEN poblacion >= 15000 THEN 'urbana' WHEN poblacion >= 2000 THEN 'pequeña_ciudad' ELSE 'otros' END""", [version])[0][0]
    out["pob_total_asignacion"] = _rows(cur, "SELECT sum(poblacion) FROM t2_ccpp_asignacion WHERE version_id=%s", [version])[0][0]
    # coherencia interna de propiedades
    out["suma_categorias_distinta_de_n_ccpp"] = _rows(cur, """SELECT count(*) FROM t2_nodo WHERE version_id=%s AND
        (propiedades->>'n_ccpp_urbana')::int + (propiedades->>'n_ccpp_pequena_ciudad')::int + (propiedades->>'n_ccpp_otros')::int <> (propiedades->>'n_ccpp')::int""", [version])[0][0]
    out["suma_hijos_padre"] = {}
    for padre, hijo in PARENT_CHILD:
        r = _rows(cur, """
            SELECT count(*) FILTER (WHERE (p.propiedades->>'pob')::bigint <> s.pob), count(*) FILTER (WHERE (p.propiedades->>'n_ccpp')::bigint <> s.n), count(*)
            FROM t2_nodo p JOIN (SELECT padre_id, sum((propiedades->>'pob')::bigint) pob, sum((propiedades->>'n_ccpp')::bigint) n
                                 FROM t2_nodo WHERE version_id=%s AND nivel=%s GROUP BY padre_id) s ON s.padre_id = p.id
            WHERE p.version_id=%s AND p.nivel=%s""", [version, hijo, version, padre])[0]
        out["suma_hijos_padre"][f"{hijo}->{padre}"] = {"pob_distinta": r[0], "n_ccpp_distinta": r[1], "padres": r[2]}
    tot = _rows(cur, "SELECT sum((propiedades->>'pob')::bigint), sum((propiedades->>'n_ccpp')::bigint), sum((propiedades->>'pob_obs')::bigint) FROM t2_nodo WHERE version_id=%s AND nivel='macro'", [version])[0]
    out["total_macro"] = {"pob": tot[0], "n_ccpp": tot[1], "pob_obs": tot[2]}
    with ZipFile(zip_path) as zf, zf.open("arbol.parquet") as fh:
        raiz = [r for r in pq.read_table(fh, columns=["id_nodo", "pob", "pob_obs", "n_ccpp"]).to_pylist() if r["id_nodo"] == "PERU"][0]
    out["total_zip_arbol_raiz"] = {"pob": raiz["pob"], "pob_obs": raiz["pob_obs"], "n_ccpp": raiz["n_ccpp"]}
    # control cruzado con hoja_nodo
    with ZipFile(zip_path) as zf, zf.open("hoja_nodo.parquet") as fh:
        hn = pq.read_table(fh, columns=["id_hoja", "profundidad", "id_nodo"]).to_pylist()
    p3 = {r["id_hoja"]: r["id_nodo"] for r in hn if r["profundidad"] == 3}
    p4 = {r["id_hoja"]: r["id_nodo"] for r in hn if r["profundidad"] == 4}
    p5 = {r["id_hoja"]: r["id_nodo"] for r in hn if r["profundidad"] == 5}
    runner = dict(_rows(cur, "SELECT id, propiedades->>'n1_5_runner_id' FROM t2_nodo WHERE version_id=%s AND nivel='n2'", [version]))
    padre_n2 = dict(_rows(cur, "SELECT id, padre_id FROM t2_nodo WHERE version_id=%s AND nivel='n2'", [version]))
    cur.execute("SELECT ccpp_id, n2_id, n1_5_id, n1_id, metodo, hoja_id FROM t2_ccpp_asignacion WHERE version_id=%s AND metodo='contiene'", [version])
    n_cmp = d2 = d15r = d15f = d1 = sin_hoja = 0
    disc = []
    for ccpp, n2, n15, n1, met, hoja in cur.fetchall():
        if ccpp not in p4:
            sin_hoja += 1
            continue
        n_cmp += 1
        esp_n2 = p5.get(ccpp) or f"{p4[ccpp]}.1"
        if n2 != esp_n2:
            d2 += 1
            disc.append((ccpp, "n2", n2, esp_n2))
        if runner.get(n2) != p4[ccpp]:
            d15r += 1
            disc.append((ccpp, "n1_5_runner", runner.get(n2), p4[ccpp]))
        if n15 != padre_n2.get(n2):
            d15f += 1
        if n1 != p3.get(ccpp):
            d1 += 1
            disc.append((ccpp, "n1", n1, p3.get(ccpp)))
    out["hoja_nodo"] = {"contiene_comparados": n_cmp, "contiene_sin_hoja": sin_hoja, "n2_distinto": d2, "n1_5_runner_distinto": d15r,
                        "n1_5_final_distinto_de_padre_n2": d15f, "n1_distinto": d1, "ejemplos": disc[:5]}
    # n_hojas != n_ccpp
    out["n_hojas_distinto_n_ccpp"] = {}
    for lvl in ("n2", "n1_5", "n1"):
        r = _rows(cur, "SELECT id, (propiedades->>'n_hojas')::int, (propiedades->>'n_ccpp')::int FROM t2_nodo WHERE version_id=%s AND nivel=%s AND (propiedades->>'n_hojas')::int <> (propiedades->>'n_ccpp')::int ORDER BY id", [version, lvl])
        out["n_hojas_distinto_n_ccpp"][lvl] = {"n": len(r), "ejemplos": [tuple(x) for x in r[:8]]}
    return out


def g3_bordes(cur, version: str, ccpp_zip) -> dict[str, Any]:
    """CCPP a ≤1 m del borde de su N2 (plano 4326, 1 m ≈ 8,98e-6 deg) y ambiguos por ST_Covers."""

    puntos = read_ccpp_zip(ccpp_zip)
    cur.execute("DROP TABLE IF EXISTS t2v_ccpp")
    cur.execute("CREATE TEMP TABLE t2v_ccpp (ccpp_id varchar(160) PRIMARY KEY, geom geometry(Point,4326))")
    cur.executemany("INSERT INTO t2v_ccpp VALUES (%s, ST_SetSRID(ST_Point(%s, %s), 4326))", [(p.ccpp_id, p.x, p.y) for p in puntos])
    cur.execute("CREATE INDEX t2v_ccpp_g ON t2v_ccpp USING gist (geom)")
    amb = _rows(cur, """SELECT count(*) FROM (SELECT c.ccpp_id FROM t2v_ccpp c JOIN t2_nodo n ON n.version_id=%s AND n.nivel='n2' AND ST_Covers(n.geom, c.geom)
                        GROUP BY c.ccpp_id HAVING count(*) > 1) x""", [version])[0][0]
    borde = _rows(cur, """SELECT count(*) FROM t2_ccpp_asignacion a JOIN t2v_ccpp c ON c.ccpp_id = a.ccpp_id
                          JOIN t2_nodo n ON n.version_id=a.version_id AND n.nivel='n2' AND n.id=a.n2_id
                          WHERE a.version_id=%s AND a.metodo='contiene' AND ST_DWithin(c.geom, ST_Boundary(n.geom), 8.98e-6)""", [version])[0][0]
    cur.execute("DROP TABLE t2v_ccpp")
    return {"ambiguos": amb, "a_1m_del_borde": borde}


def g4_hashes(cur, version: str) -> dict[str, str]:
    h = {}
    h["nodos"] = _rows(cur, """SELECT md5(string_agg(nivel||'|'||id||'|'||coalesce(padre_id,'')||'|'||prof_origen||'|'||es_terminal_promovido||'|'||
        md5(ST_AsBinary(geom)::text)||'|'||coalesce(md5(ST_AsBinary(geom_original)::text),'')||'|'||propiedades::text, ',' ORDER BY nivel, id))
        FROM t2_nodo WHERE version_id=%s""", [version])[0][0]
    h["asignaciones"] = _rows(cur, """SELECT md5(string_agg(ccpp_id||'|'||poblacion||'|'||categoria||'|'||coalesce(hoja_id,'')||'|'||n2_id||'|'||n1_5_id||'|'||n1_id||'|'||metodo||'|'||coalesce(distancia_m::text,''), ',' ORDER BY ccpp_id))
        FROM t2_ccpp_asignacion WHERE version_id=%s""", [version])[0][0]
    return h
