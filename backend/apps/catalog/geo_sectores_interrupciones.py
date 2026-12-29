"""Verificación geográfica de los polígonos de sectores de interrupciones.

El importador conserva una sola geometría por sector (la del evento más
reciente) y la fuente contiene polígonos mal ubicados (p. ej. un sector de
Trujillo dibujado en Tumbes).  Este módulo comprueba cada polígono contra una
referencia independiente de límites (capas públicas de SUNASS ``Capa_Distritos``,
``Capa_provincias`` y ``capa_limites_departamentos``) y aplica una escalera de
resolución, siempre aditiva y reversible (``SectorGeoRevision``):

a. el polígono vigente es consistente           -> ``ok`` (sin cambio);
b. otro evento del sector tiene uno consistente  -> ``corregida_por_evento_anterior``
   (el más reciente de los consistentes);
c. ninguno es consistente                        -> ``no_confiable`` (se excluye de la
   asignación espacial; no se inventa ubicación).

Criterio de consistencia (por evento, con el departamento/provincia/distrito
declarados POR ESE evento):

* el punto representativo (``point_on_surface``, siempre dentro del polígono)
  cae dentro del departamento declarado, y
* al menos ``umbral`` (0,5 por defecto) del área del polígono **en tierra firme**
  (dentro de algún departamento) está dentro del departamento declarado (área
  plana en grados: basta para una fracción; el mar no penaliza a un sector costero).

El nivel alcanzado es informativo: ``distrito`` (el punto cae también en el
distrito declarado), ``provincia`` o ``departamento``.  LIMA y CALLAO se tratan
como equivalentes a nivel departamento (Lima Metropolitana incluye el Callao).
Un punto fuera de todo departamento pero a menos de ``TOLERANCIA_COSTA_GRADOS``
(~0,55 km) del declarado cuenta como consistente (borde costero/simplificación
de la referencia).
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from django.contrib.gis.geos import GeometryCollection, GEOSGeometry, MultiPolygon, Point
from django.db import transaction

from apps.catalog.conciliacion_interrupciones import normalizar_departamento
from apps.catalog.interrupciones_loader import polygonal_multipolygon
from apps.catalog.models import InterrupcionServicio, InterrupcionSector, SectorGeoRevision

logger = logging.getLogger(__name__)

UMBRAL_DEFECTO = 0.5
TOLERANCIA_COSTA_GRADOS = 0.005
EQUIVALENTES = {"LIMA": {"LIMA", "CALLAO"}, "CALLAO": {"LIMA", "CALLAO"}}
REFERENCIA_NOMBRE = (
    "SUNASS Hosted/capa_limites_departamentos + Capa_provincias + Capa_Distritos (FeatureServer/0)"
)
CAPAS_REFERENCIA = {
    "departamentos": ("capa_limites_departamentos", ("iddpto", "departamen")),
    "provincias": ("Capa_provincias", ("iddpto", "departamen", "idprov", "provincia")),
    "distritos": ("Capa_Distritos", ("iddpto", "departamen", "idprov", "provincia", "iddist", "distrito")),
}
REFERENCIA_BASE_URL = "https://geosunass.sunass.gob.pe/gisserver/rest/services/Hosted/{capa}/FeatureServer/0"
REFERENCIA_SIMPLIFY_DEG = 0.0005  # ~55 m; solo para el chequeo punto-en-polígono


def _n(valor: Any) -> str:
    return normalizar_departamento(valor)


def _geom(feature: dict) -> GEOSGeometry | None:
    raw = feature.get("geometry")
    if not raw:
        return None
    g = GEOSGeometry(json.dumps(raw), srid=4326)
    return g if g.valid else g.make_valid()


# --------------------------------------------------------------------------- referencia


class Referencia:
    """Límites departamentales/provinciales/distritales indexados por nombre normalizado."""

    def __init__(self, nombre: str = REFERENCIA_NOMBRE) -> None:
        self.nombre = nombre
        self.deptos: dict[str, GEOSGeometry] = {}
        self.provincias: dict[tuple[str, str], GEOSGeometry] = {}
        self.distritos: dict[tuple[str, str, str], GEOSGeometry] = {}
        self._pais: GEOSGeometry | None = None

    @property
    def pais(self) -> GEOSGeometry | None:
        """Unión de todos los departamentos (tierra firme): descarta el mar de un polígono costero."""
        if self._pais is None and self.deptos:
            self._pais = GeometryCollection(*self.deptos.values(), srid=4326).unary_union
        return self._pais

    @classmethod
    def desde_features(cls, deptos, provincias, distritos, nombre: str = REFERENCIA_NOMBRE) -> "Referencia":
        ref = cls(nombre)
        for f in deptos:
            g = _geom(f)
            if g is not None:
                ref.deptos[_n(f["properties"]["departamen"])] = g
        for f in provincias:
            g = _geom(f)
            if g is not None:
                p = f["properties"]
                ref.provincias[(_n(p["departamen"]), _n(p["provincia"]))] = g
        for f in distritos:
            g = _geom(f)
            if g is not None:
                p = f["properties"]
                ref.distritos[(_n(p["departamen"]), _n(p["provincia"]), _n(p["distrito"]))] = g
        return ref

    def depto_de(self, punto: Point) -> str | None:
        for nombre, g in self.deptos.items():
            if g.contains(punto):
                return nombre
        return None

    def declarado(self, dep: str) -> GEOSGeometry | None:
        """Unión de los departamentos equivalentes al declarado (LIMA/CALLAO)."""
        claves = EQUIVALENTES.get(dep, {dep})
        geoms = [self.deptos[c] for c in sorted(claves) if c in self.deptos]
        if not geoms:
            return None
        out = geoms[0]
        for g in geoms[1:]:
            out = out.union(g)
        return out

    def resumen(self) -> dict[str, int]:
        return {"departamentos": len(self.deptos), "provincias": len(self.provincias), "distritos": len(self.distritos)}


def cargar_referencia(
    *, cliente_factory=None, simplify_deg: float = REFERENCIA_SIMPLIFY_DEG, cache_dir: str | None = None
) -> Referencia:
    """Descarga (solo GET .../query, paginado) o lee de ``cache_dir`` las tres capas de referencia."""
    import os

    from apps.catalog.interrupciones_client import ArcGISClient

    cliente_factory = cliente_factory or (lambda url: ArcGISClient(url))
    capas: dict[str, list[dict]] = {}
    for clave, (capa, campos) in CAPAS_REFERENCIA.items():
        ruta = os.path.join(cache_dir, f"{capa}.geojson") if cache_dir else None
        if ruta and os.path.exists(ruta):
            with open(ruta, encoding="utf-8") as fh:
                capas[clave] = json.load(fh)["features"]
            continue
        cliente = cliente_factory(REFERENCIA_BASE_URL.format(capa=capa))
        feats: list[dict] = []
        while True:
            lote = cliente.fetch_features(
                campos, simplify_deg=simplify_deg, offset=len(feats), count=500, order_by="fid"
            )
            feats += lote
            if len(lote) < 500:
                break
        capas[clave] = feats
        if ruta:
            os.makedirs(cache_dir, exist_ok=True)
            with open(ruta, "w", encoding="utf-8") as fh:
                json.dump({"type": "FeatureCollection", "features": feats}, fh)
    return Referencia.desde_features(capas["departamentos"], capas["provincias"], capas["distritos"])


# --------------------------------------------------------------------------- evaluación


@dataclass
class Evaluacion:
    consistente: bool | None
    nivel: str  # distrito | provincia | departamento | ninguno | sin_referencia
    departamento_real: str | None = None
    fraccion_en_departamento: float | None = None
    punto: tuple[float, float] | None = None

    def como_dict(self) -> dict[str, Any]:
        return {
            "consistente": self.consistente,
            "nivel": self.nivel,
            "departamento_real": self.departamento_real,
            "fraccion_en_departamento": None
            if self.fraccion_en_departamento is None
            else round(self.fraccion_en_departamento, 4),
            "punto": None if self.punto is None else [round(self.punto[0], 5), round(self.punto[1], 5)],
        }


def evaluar_geometria(
    geom: GEOSGeometry, departamento: str, provincia: str, distrito: str, ref: Referencia,
    umbral: float = UMBRAL_DEFECTO,
) -> Evaluacion:
    dep, prov, dist = _n(departamento), _n(provincia), _n(distrito)
    declarado = ref.declarado(dep)
    if declarado is None:
        return Evaluacion(None, "sin_referencia")
    g = geom if geom.valid else geom.make_valid()
    punto = g.point_on_surface
    real = ref.depto_de(punto)
    xy = (punto.x, punto.y)
    # fracción sobre la parte en TIERRA FIRME (un polígono costero no se penaliza por su parte en el mar)
    tierra = g.intersection(ref.pais).area if ref.pais is not None else g.area
    fraccion = (g.intersection(declarado).area / tierra) if tierra else 0.0
    dentro = declarado.contains(punto) or (real is None and declarado.distance(punto) <= TOLERANCIA_COSTA_GRADOS)
    if tierra == 0 and dentro:
        fraccion = 1.0  # sin tierra firme en la referencia: decide solo el punto (tolerancia costera)
    if not dentro or fraccion < umbral:
        return Evaluacion(False, "ninguno", real, fraccion, xy)
    d_geom = ref.distritos.get((dep, prov, dist))
    p_geom = ref.provincias.get((dep, prov))
    if d_geom is not None and d_geom.contains(punto):
        nivel = "distrito"
    elif p_geom is not None and p_geom.contains(punto):
        nivel = "provincia"
    else:
        nivel = "departamento"
    return Evaluacion(True, nivel, real or dep, fraccion, xy)


# --------------------------------------------------------------------------- escalera


@dataclass
class Decision:
    sector_id: int
    estado: str
    metodo: str
    objectid_nuevo: int | None = None
    geometria_nueva: MultiPolygon | None = None
    evento_start_nuevo: Any = None
    evaluaciones: list[dict] = field(default_factory=list)
    motivo: str = ""


def _decidir(sector: InterrupcionSector, eventos: list[dict], client, ref: Referencia, umbral: float,
             simplify_deg: float | None) -> Decision:
    vigente = next((e for e in eventos if e["objectid"] == sector.geometry_objectid), None) or eventos[0]
    ev = evaluar_geometria(sector.geometry, vigente["departamento"], vigente["provincia"], vigente["distrito"],
                           ref, umbral)
    evaluaciones = [{"objectid": vigente["objectid"], "vigente": True, **ev.como_dict()}]
    if ev.consistente is None:
        return Decision(sector.pk, "no_verificada", "departamento_sin_referencia", evaluaciones=evaluaciones,
                        motivo="el departamento declarado no existe en la referencia")
    if ev.consistente:
        estado = "corregida_por_evento_anterior" if sector.geometria_estado == "corregida_por_evento_anterior" else "ok"
        metodo = "evento_anterior_consistente" if estado != "ok" else "poligono_vigente_consistente"
        return Decision(sector.pk, estado, metodo, evaluaciones=evaluaciones,
                        motivo=f"el punto representativo cae en {ev.nivel} declarado")
    candidatos = [e for e in eventos if e["objectid"] != vigente["objectid"]]
    if candidatos:
        feats = client.fetch_event_features([e["objectid"] for e in candidatos], simplify_deg)
        for e in candidatos:  # ya ordenados del más reciente al más antiguo
            f = feats.get(e["objectid"])
            if not f:
                evaluaciones.append({"objectid": e["objectid"], "consistente": None, "nivel": "sin_poligono"})
                continue
            try:
                g = polygonal_multipolygon(f["geometry"])
            except ValueError:
                evaluaciones.append({"objectid": e["objectid"], "consistente": None, "nivel": "poligono_invalido"})
                continue
            ev_c = evaluar_geometria(g, e["departamento"], e["provincia"], e["distrito"], ref, umbral)
            evaluaciones.append({"objectid": e["objectid"], **ev_c.como_dict()})
            if ev_c.consistente:
                return Decision(
                    sector.pk, "corregida_por_evento_anterior", "evento_anterior_consistente",
                    objectid_nuevo=e["objectid"], geometria_nueva=g, evento_start_nuevo=e["fecha_inicio"],
                    evaluaciones=evaluaciones,
                    motivo=f"el polígono vigente cae en {ev.departamento_real or 'fuera de referencia'} y el del "
                           f"evento {e['objectid']} es consistente a nivel {ev_c.nivel}",
                )
    return Decision(
        sector.pk, "no_confiable", "ningun_poligono_consistente", evaluaciones=evaluaciones,
        motivo=f"el polígono vigente cae en {ev.departamento_real or 'fuera de referencia'} y "
               f"{len(candidatos)} evento(s) alternativo(s) no aportan uno consistente",
    )


def _eventos_de(sector_ids: list[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    qs = (
        InterrupcionServicio.objects.filter(sector_id__in=sector_ids)
        .order_by("sector_id", "-fecha_inicio", "-objectid")
        .values("sector_id", "objectid", "fecha_inicio", "departamento", "provincia", "distrito")
    )
    for e in qs:
        out.setdefault(e["sector_id"], []).append(e)
    return out


def verificar_sectores(
    client, ref: Referencia, *, aplicar: bool = False, solo_discrepantes: bool = False,
    umbral: float = UMBRAL_DEFECTO, sector_ids: list[int] | None = None,
    simplify_deg: float | None = None, now=None, log=lambda m: None,
) -> dict[str, Any]:
    """Aplica la escalera a los sectores; escribe solo con ``aplicar=True``. Idempotente."""
    from django.utils import timezone

    now = now or timezone.now()
    qs = InterrupcionSector.objects.all().order_by("id")
    if solo_discrepantes:
        qs = qs.filter(conciliacion__departamento_discrepa=True)
    if sector_ids:
        qs = qs.filter(pk__in=sector_ids)
    sectores = list(qs)
    eventos = _eventos_de([s.pk for s in sectores])
    estados: Counter = Counter()
    filas: list[dict] = []
    cambios = 0
    for sector in sectores:
        evs = eventos.get(sector.pk, [])
        if sector.geometry is None or not evs:
            dec = Decision(sector.pk, "sin_geometria" if sector.geometry is None else "no_verificada",
                           "sin_poligono" if sector.geometry is None else "sin_eventos")
        else:
            dec = _decidir(sector, evs, client, ref, umbral, simplify_deg)
        estados[dec.estado] += 1
        ultimo = evs[0]["objectid"] if evs else None
        persistente = dec.estado in ("corregida_por_evento_anterior", "no_confiable")
        cambia = (
            dec.estado != sector.geometria_estado
            or dec.metodo != sector.geometria_metodo
            or dec.objectid_nuevo is not None
            or (persistente and ultimo != sector.geometria_ultimo_evento_evaluado)
        )
        cambios += bool(cambia)
        filas.append({
            "sector_id": sector.pk, "estado_anterior": sector.geometria_estado, "estado": dec.estado,
            "metodo": dec.metodo, "objectid_nuevo": dec.objectid_nuevo, "motivo": dec.motivo,
            "evaluaciones": dec.evaluaciones, "cambia": cambia,
        })
        if aplicar and cambia:
            with transaction.atomic():
                _aplicar(sector, dec, ref, umbral, ultimo, now)
    return {
        "aplicado": aplicar, "umbral": umbral, "referencia": ref.nombre, "referencia_resumen": ref.resumen(),
        "sectores_evaluados": len(sectores), "estados": dict(estados), "cambios": cambios, "filas": filas,
    }


def _aplicar(sector: InterrupcionSector, dec: Decision, ref: Referencia, umbral: float, ultimo, now) -> None:
    if dec.estado in ("corregida_por_evento_anterior", "no_confiable") and (
        dec.geometria_nueva is not None or sector.geometria_estado != dec.estado
    ):
        SectorGeoRevision.objects.create(
            sector=sector, estado_resultante=dec.estado, metodo=dec.metodo, motivo=dec.motivo,
            referencia=ref.nombre, umbral=umbral, geometria_original=sector.geometry,
            objectid_original=sector.geometry_objectid, event_start_original=sector.geometry_event_start,
            simplify_deg_original=sector.geometry_simplify_deg, estado_original=sector.geometria_estado,
            objectid_nuevo=dec.objectid_nuevo, detalle={"evaluaciones": dec.evaluaciones},
        )
    if dec.geometria_nueva is not None:
        sector.geometry = dec.geometria_nueva
        sector.geometry_objectid = dec.objectid_nuevo
        sector.geometry_event_start = dec.evento_start_nuevo
        sector.geometry_fetched_at = now
    sector.geometria_estado = dec.estado
    sector.geometria_metodo = dec.metodo
    sector.geometria_referencia = ref.nombre if dec.estado not in ("sin_geometria", "no_verificada") else ""
    sector.geometria_verificada_at = now
    sector.geometria_ultimo_evento_evaluado = ultimo if dec.estado in ("corregida_por_evento_anterior", "no_confiable") else None
    sector.save()


def revertir_sector(sector: InterrupcionSector, now=None) -> int:
    """Deshace las revisiones vigentes del sector (de la más reciente a la más antigua)."""
    from django.utils import timezone

    now = now or timezone.now()
    n = 0
    with transaction.atomic():
        for rev in SectorGeoRevision.objects.filter(sector=sector, revertida_at__isnull=True).order_by("-id"):
            if rev.geometria_original is not None and rev.objectid_nuevo is not None:
                sector.geometry = rev.geometria_original
                sector.geometry_objectid = rev.objectid_original
                sector.geometry_event_start = rev.event_start_original
                sector.geometry_simplify_deg = rev.simplify_deg_original
            sector.geometria_estado = "no_verificada"
            sector.geometria_metodo = ""
            sector.geometria_referencia = ""
            sector.geometria_verificada_at = None
            sector.geometria_ultimo_evento_evaluado = None
            rev.revertida_at = now
            rev.save(update_fields=["revertida_at"])
            n += 1
        if n:
            sector.save()
    return n
