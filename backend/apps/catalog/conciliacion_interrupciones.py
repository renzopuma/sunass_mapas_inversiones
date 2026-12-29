"""Conciliación espacial: sectores de interrupciones -> unidades T2 N1 y N1.5.

Método (resumen; el detalle y los resultados reales están en
``docs/qa/informe_conciliacion_interrupciones_n1_n15.md``):

* Las geometrías se guardan en EPSG:4326; las áreas y distancias se calculan
  transformando a ``CRS_METRICO`` = ESRI:102033 (South America Albers Equal Area
  Conic).  Se eligió un CRS de **área igual** único para todo Perú: las
  fracciones de solape no dependen de la zona UTM (17S/18S/19S) y no hay que
  partir sectores por huso.  La distorsión de distancias dentro de Perú es de
  pocos por ciento, irrelevante para buffers de 100-500 m frente a la inestabilidad
  del polígono por sector (~1,5 km).  EPSG:9377 es el CRS de Colombia, no de Perú.
* Un sector se intersecta con N1 y con N1.5 **por separado** (N1 directo).  Se
  conserva una fila puente por solape que supere ``UMBRAL_MIN_M2`` **y**
  ``UMBRAL_MIN_FRACCION`` del área del sector.
* Principal = mayor solape (área redondeada a 0,01 m2 para absorber ruido de
  coma flotante; desempate: ``node_id`` ascendente).  El impacto se asigna
  completo a la principal; no se reparte.
* Los sectores con ``geometria_estado = no_confiable`` (ver
  ``apps.catalog.geo_sectores_interrupciones``) se EXCLUYEN: quedan como
  ``geometria_no_confiable``, sin fila puente y conservando sus eventos.
* Marca, no fuerza: ver ``FLAGS``.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from django.db import connection, transaction

from apps.catalog.models import InterrupcionSector, SectorConciliacion, SectorUnidadT2, T2Geometry
from apps.core.territory import (
    departments_for_region as _departamentos_de_region,
    normalize_unit_name as normalizar_departamento,
)

CRS_METRICO = 102033  # ESRI:102033 South America Albers Equal Area Conic (en spatial_ref_sys)
UMBRAL_MIN_M2 = 1.0
UMBRAL_MIN_FRACCION = 0.001  # 0,1 % del área del sector
UMBRAL_DOMINANTE = 0.8
UMBRAL_CUBIERTA = 0.95
REDONDEO_AREA = 2  # decimales (m2) para comparar solapes y desempatar
NIVELES = ("t2-n1", "t2-n1_5")
ESPERADOS = {"t2-n1": 130, "t2-n1_5": 650}

FLAGS = (
    "cruza_varias_unidades",
    "parcialmente_fuera_territorio",
    "geometria_corregida",
    "n1_incoherente_con_padre_n15",
    "departamento_discrepante",
    "sin_solape",
    "sin_geometria",
    "geometria_degenerada",
    "geometria_no_confiable",
)

_TEMP_U = "_conc_unidades"
_TEMP_S = "_conc_sectores"


# --------------------------------------------------------------------------- departamento


def departamento_compatible(departamento: Any, region: str) -> bool | None:
    """True/False si el departamento declarado cuadra con la región; None si no hay dato."""
    dep = normalizar_departamento(departamento)
    if not dep or not region:
        return None
    return dep in _departamentos_de_region(region)


# --------------------------------------------------------------------------- cálculo


@dataclass
class Resultado:
    sector_id: int
    estado: str
    area_m2: float | None = None
    corregida: bool = False
    # nivel -> lista ordenada [(node_id, area_solape, frac_sector, frac_unidad)]
    filas: dict[str, list[tuple[str, float, float, float]]] = field(default_factory=dict)

    def principal(self, nivel: str) -> str:
        filas = self.filas.get(nivel) or []
        return filas[0][0] if filas else ""


def _cargar_unidades(geometry_version: str | None) -> dict[str, dict[str, dict[str, Any]]]:
    qs = T2Geometry.objects.filter(active=True, level__in=NIVELES)
    if geometry_version:
        qs = qs.filter(geometry_version=geometry_version)
    meta: dict[str, dict[str, dict[str, Any]]] = {n: {} for n in NIVELES}
    for u in qs.only("level", "node_id", "parent_node_id", "properties", "geometry_version"):
        meta[u.level][u.node_id] = {
            "parent": u.parent_node_id or "",
            "region": (u.properties or {}).get("padre", "") or "",
            "version": u.geometry_version,
        }
    return meta


def _crear_temporales(cur, buffer_m: float, geometry_version: str | None) -> None:
    cur.execute(f"DROP TABLE IF EXISTS {_TEMP_U}")
    cur.execute(f"DROP TABLE IF EXISTS {_TEMP_S}")
    params: list[Any] = [CRS_METRICO, CRS_METRICO]
    filtro_v = ""
    if geometry_version:
        filtro_v = " AND geometry_version = %s"
        params.append(geometry_version)
    cur.execute(
        f"""CREATE TEMP TABLE {_TEMP_U} AS
            SELECT level AS nivel, node_id,
                   ST_Transform(geometry, %s) AS g,
                   ST_Area(ST_Transform(geometry, %s)) AS area_m2
            FROM {T2Geometry._meta.db_table}
            WHERE active AND level IN ('t2-n1', 't2-n1_5'){filtro_v}""",
        params,
    )
    cur.execute(f"CREATE INDEX ON {_TEMP_U} USING gist (g)")
    # Reparación con ST_MakeValid (solo partes poligonales) y buffer opcional, en CRS métrico.
    cur.execute(
        f"""CREATE TEMP TABLE {_TEMP_S} AS
            SELECT id,
                   (NOT ST_IsValid(geometry)) AS corregida,
                   CASE WHEN %s > 0 THEN ST_Buffer(m.g, %s) ELSE m.g END AS g
            FROM {InterrupcionSector._meta.db_table} s
            CROSS JOIN LATERAL (
                SELECT ST_CollectionExtract(ST_MakeValid(ST_Transform(s.geometry, %s)), 3) AS g
            ) m
            WHERE s.geometry IS NOT NULL AND s.geometria_estado <> 'no_confiable'""",
        [buffer_m, buffer_m, CRS_METRICO],
    )
    cur.execute(f"ALTER TABLE {_TEMP_S} ADD COLUMN area_m2 double precision")
    cur.execute(f"UPDATE {_TEMP_S} SET area_m2 = COALESCE(ST_Area(g), 0)")
    cur.execute(f"CREATE INDEX ON {_TEMP_S} USING gist (g)")
    cur.execute(f"ANALYZE {_TEMP_U}")
    cur.execute(f"ANALYZE {_TEMP_S}")


def calcular(
    buffer_m: float = 0.0,
    umbral_min_m2: float = UMBRAL_MIN_M2,
    umbral_min_fraccion: float = UMBRAL_MIN_FRACCION,
    geometry_version: str | None = None,
) -> list[Resultado]:
    """Solapes y rangos por sector (no escribe en las tablas de resultado)."""
    ids_todos = list(InterrupcionSector.objects.order_by("id").values_list("id", flat=True))
    resultados: dict[int, Resultado] = {}
    with connection.cursor() as cur:
        _crear_temporales(cur, float(buffer_m), geometry_version)
        try:
            cur.execute(f"SELECT id, corregida, area_m2 FROM {_TEMP_S}")
            for sid, corregida, area in cur.fetchall():
                estado = "geometria_degenerada" if not area or area <= 0 else "sin_solape"
                resultados[sid] = Resultado(sid, estado, float(area or 0), bool(corregida))
            cur.execute(
                f"""SELECT s.id, u.nivel, u.node_id,
                           ST_Area(ST_Intersection(s.g, u.g)) AS a, u.area_m2
                    FROM {_TEMP_S} s JOIN {_TEMP_U} u ON ST_Intersects(s.g, u.g)
                    WHERE s.area_m2 > 0"""
            )
            bruto = cur.fetchall()
        finally:
            cur.execute(f"DROP TABLE IF EXISTS {_TEMP_U}")
            cur.execute(f"DROP TABLE IF EXISTS {_TEMP_S}")

    por_sector: dict[tuple[int, str], list[tuple[str, float, float]]] = {}
    for sid, nivel, node_id, area, area_u in bruto:
        r = resultados[sid]
        if area is None or area < umbral_min_m2 or area / r.area_m2 < umbral_min_fraccion:
            continue
        por_sector.setdefault((sid, nivel), []).append((node_id, float(area), float(area_u)))

    for (sid, nivel), items in por_sector.items():
        r = resultados[sid]
        items.sort(key=lambda t: (-round(t[1], REDONDEO_AREA), t[0]))
        r.filas[nivel] = [(n, a, a / r.area_m2, a / au if au else 0.0) for n, a, au in items]
    for r in resultados.values():
        if r.filas:  # solape con N1 y/o N1.5 sobre el umbral
            r.estado = "asignado"
    no_confiables = set(
        InterrupcionSector.objects.filter(geometria_estado="no_confiable").values_list("id", flat=True)
    )
    return [
        resultados.get(sid)
        or Resultado(sid, "geometria_no_confiable" if sid in no_confiables else "sin_geometria")
        for sid in ids_todos
    ]


def _diagnosticar(
    r: Resultado,
    unidades: dict[str, dict[str, dict[str, Any]]],
    sector: InterrupcionSector,
    umbral_dominante: float,
) -> dict[str, Any]:
    flags: list[str] = []
    n1 = r.principal("t2-n1")
    n15 = r.principal("t2-n1_5")
    region = unidades["t2-n1"].get(n1, {}).get("region", "") if n1 else ""
    if not region and n15:
        region = unidades["t2-n1"].get(unidades["t2-n1_5"].get(n15, {}).get("parent", ""), {}).get("region", "")
    padre = unidades["t2-n1_5"].get(n15, {}).get("parent", "") if n15 else ""
    coherente = (n1 == padre) if (n1 and padre) else None
    frac15 = r.filas["t2-n1_5"][0][2] if r.filas.get("t2-n1_5") else None
    frac1 = r.filas["t2-n1"][0][2] if r.filas.get("t2-n1") else None
    cubierta = sum(f[2] for f in r.filas.get("t2-n1_5", [])) if r.filas.get("t2-n1_5") else None
    discrepa = departamento_compatible(sector.departamento, region) if region else None

    if r.estado in ("sin_geometria", "sin_solape", "geometria_degenerada", "geometria_no_confiable"):
        flags.append(r.estado)
    if r.corregida:
        flags.append("geometria_corregida")
    if frac15 is not None and frac15 < umbral_dominante:
        flags.append("cruza_varias_unidades")
    elif frac1 is not None and frac1 < umbral_dominante:
        flags.append("cruza_varias_unidades")
    if cubierta is not None and cubierta < UMBRAL_CUBIERTA:
        flags.append("parcialmente_fuera_territorio")
    if coherente is False:
        flags.append("n1_incoherente_con_padre_n15")
    if discrepa is False:
        flags.append("departamento_discrepante")
    return {
        "n1": n1,
        "n15": n15,
        "region": region,
        "padre": padre,
        "coherente": coherente,
        "frac1": frac1,
        "frac15": frac15,
        "cubierta": cubierta,
        "discrepa": None if discrepa is None else (not discrepa),
        "flags": flags,
    }


def conciliar(
    buffer_m: float = 0.0,
    umbral_dominante: float = UMBRAL_DOMINANTE,
    dry_run: bool = False,
    geometry_version: str | None = None,
) -> dict[str, Any]:
    """Reconstruye ``SectorUnidadT2`` y ``SectorConciliacion`` de forma determinista."""
    unidades = _cargar_unidades(geometry_version)
    resultados = calcular(buffer_m=buffer_m, geometry_version=geometry_version)
    sectores = {s.id: s for s in InterrupcionSector.objects.only("id", "departamento")}
    version = geometry_version or next(
        (m["version"] for n in NIVELES for m in unidades[n].values()), ""
    )

    puente: list[SectorUnidadT2] = []
    resumen_rows: list[SectorConciliacion] = []
    estados: Counter = Counter()
    flags_c: Counter = Counter()
    cobertura = {n: Counter() for n in NIVELES}
    unico = varios = 0
    coherentes: Counter = Counter()
    for r in resultados:
        d = _diagnosticar(r, unidades, sectores[r.sector_id], umbral_dominante)
        estados[r.estado] += 1
        flags_c.update(d["flags"])
        if d["n15"]:
            if len(r.filas["t2-n1_5"]) == 1:
                unico += 1
            else:
                varios += 1
        if d["coherente"] is not None:
            coherentes[d["coherente"]] += 1
        for nivel in NIVELES:
            if r.filas.get(nivel):
                cobertura[nivel][r.filas[nivel][0][0]] += 1
            for rango, (node, a, fs, fu) in enumerate(r.filas.get(nivel, []), start=1):
                puente.append(
                    SectorUnidadT2(
                        sector_id=r.sector_id,
                        nivel=nivel,
                        node_id=node,
                        geometry_version=unidades[nivel].get(node, {}).get("version", version),
                        buffer_m=buffer_m,
                        area_solape_m2=a,
                        fraccion_del_sector=fs,
                        fraccion_de_la_unidad=fu,
                        rango=rango,
                        es_principal=(rango == 1),
                    )
                )
        resumen_rows.append(
            SectorConciliacion(
                sector_id=r.sector_id,
                estado=r.estado,
                geometry_version=version,
                buffer_m=buffer_m,
                umbral_dominante=umbral_dominante,
                area_sector_m2=r.area_m2 if r.area_m2 else None,
                geometria_corregida=r.corregida,
                n1_node_id=d["n1"],
                n1_5_node_id=d["n15"],
                region=d["region"],
                fraccion_dominante_n1=d["frac1"],
                fraccion_dominante_n1_5=d["frac15"],
                fraccion_cubierta=d["cubierta"],
                n_unidades_n1=len(r.filas.get("t2-n1", [])),
                n_unidades_n1_5=len(r.filas.get("t2-n1_5", [])),
                n1_padre_del_n1_5=d["padre"],
                n1_coherente=d["coherente"],
                departamento_discrepa=d["discrepa"],
                flags=d["flags"],
            )
        )

    if not dry_run:
        with transaction.atomic():
            SectorUnidadT2.objects.all().delete()
            SectorConciliacion.objects.all().delete()
            SectorConciliacion.objects.bulk_create(resumen_rows, batch_size=1000)
            SectorUnidadT2.objects.bulk_create(puente, batch_size=2000)

    return {
        "dry_run": dry_run,
        "buffer_m": buffer_m,
        "umbral_dominante": umbral_dominante,
        "geometry_version": version,
        "crs_metrico": CRS_METRICO,
        "sectores": len(resultados),
        "estados": dict(estados),
        "n1_5_unico": unico,
        "n1_5_varios": varios,
        "flags": dict(flags_c),
        "coherencia_n1": {"coherente": coherentes[True], "incoherente": coherentes[False]},
        "filas_puente": len(puente),
        "unidades_con_sectores": {n: len(cobertura[n]) for n in NIVELES},
        "unidades_totales": {n: len(unidades[n]) for n in NIVELES},
    }


def sensibilidad_buffers(buffers=(100, 500), geometry_version: str | None = None) -> dict[float, dict[str, Any]]:
    """Reasigna con cada buffer (sin persistir) y compara contra buffer 0.

    ``cambian_n1_5``/``cambian_n1``: sectores asignados en ambos casos cuya principal difiere.
    ``nuevos_asignados``: sin solape con buffer 0 y con solape con buffer.
    """
    base = {r.sector_id: r for r in calcular(0.0, geometry_version=geometry_version)}
    base_asignados = [s for s, r in base.items() if r.principal("t2-n1_5")]
    out: dict[float, dict[str, Any]] = {}
    for b in buffers:
        alt = {r.sector_id: r for r in calcular(float(b), geometry_version=geometry_version)}
        asignados = [s for s, r in alt.items() if r.principal("t2-n1_5")]
        comunes = [s for s in base_asignados if alt[s].principal("t2-n1_5")]
        cambian15 = sum(1 for s in comunes if base[s].principal("t2-n1_5") != alt[s].principal("t2-n1_5"))
        cambian1 = sum(
            1
            for s in comunes
            if base[s].principal("t2-n1") and alt[s].principal("t2-n1") and base[s].principal("t2-n1") != alt[s].principal("t2-n1")
        )
        out[b] = {
            "base_asignados": len(base_asignados),
            "asignados": len(asignados),
            "nuevos_asignados": len([s for s in asignados if s not in set(base_asignados)]),
            "cambian_n1_5": cambian15,
            "cambian_n1": cambian1,
            "pct_cambian_n1_5": round(100 * cambian15 / len(comunes), 2) if comunes else 0.0,
            "pct_cambian_n1": round(100 * cambian1 / len(comunes), 2) if comunes else 0.0,
            "cambian_ids": [s for s in comunes if base[s].principal("t2-n1_5") != alt[s].principal("t2-n1_5")],
        }
    return out


def diagnosticar_desfase() -> dict[str, Any]:
    """Detecta si la tabla puente quedó desfasada respecto de las unidades T2 activas.

    Solo lectura. Tras ``import_t2_geojson --replace`` la tabla ``SectorUnidadT2`` conserva la
    ``geometry_version`` anterior hasta volver a correr ``conciliar_interrupciones_t2``.
    Desfase = (a) hay filas puente y sus versiones difieren de las versiones T2 activas, o
    (b) alguna fila puente apunta a un ``node_id`` que ya no está activo en ese nivel.
    Sin filas puente (nunca conciliado) no se considera desfase.
    """
    activas = list(T2Geometry.objects.filter(active=True, level__in=NIVELES).values_list("level", "node_id", "geometry_version"))
    versiones_activas = sorted({v for _, _, v in activas})
    nodos_activos = {n: {nid for lv, nid, _ in activas if lv == n} for n in NIVELES}
    puente = SectorUnidadT2.objects.filter(nivel__in=NIVELES)
    versiones_puente = sorted(
        {v for v in puente.values_list("geometry_version", flat=True).distinct() if v}
        | {v for v in SectorConciliacion.objects.exclude(geometry_version="").values_list("geometry_version", flat=True).distinct()}
    )
    huerfanos: dict[str, list[str]] = {}
    for nivel in NIVELES:
        nodos = set(puente.filter(nivel=nivel).values_list("node_id", flat=True).distinct())
        faltan = sorted(nodos - nodos_activos[nivel])
        if faltan:
            huerfanos[nivel] = faltan
    motivos: list[str] = []
    if versiones_puente and versiones_puente != versiones_activas:
        motivos.append(f"versión T2 activa {versiones_activas} distinta de la usada en la tabla puente {versiones_puente}")
    for nivel, nodos in huerfanos.items():
        motivos.append(f"{len(nodos)} unidad(es) {nivel} de la tabla puente ya no están activas en T2")
    return {
        "desfasada": bool(motivos),
        "motivos": motivos,
        "versiones_activas": versiones_activas,
        "versiones_puente": versiones_puente,
        "nodos_huerfanos": huerfanos,
    }
