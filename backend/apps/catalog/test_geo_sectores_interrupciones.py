"""Verificación geográfica de sectores de interrupciones (sin red: HTTP simulado y geometrías sintéticas).

Mundo sintético (grados; 1 grado ~ 111 km):

    AREQUIPA  x[-72,-71] y[-17,-16]  prov AREQUIPA  dist CERCADO x[-72,-71.5], YANAHUARA x[-71.5,-71]
    TUMBES    x[-71,-70] y[-17,-16]  prov TUMBES    dist TUMBES  x[-71,-70]
"""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from io import StringIO
from unittest.mock import patch

import pytest
from django.contrib.gis.geos import GEOSGeometry, MultiPolygon, Polygon
from django.core.management import call_command
from django.db import connection

from apps.catalog.geo_sectores_interrupciones import (
    Referencia,
    evaluar_geometria,
    revertir_sector,
    verificar_sectores,
)
from apps.catalog.interrupciones_client import ArcGISClient
from apps.catalog.models import (
    InterrupcionServicio,
    InterrupcionSector,
    SectorConciliacion,
    SectorGeoRevision,
    T2Geometry,
)
from apps.catalog.conciliacion_interrupciones import conciliar

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def rect(x0, x1, y0=-17.0, y1=-16.0):
    return Polygon(((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)))


def mp(x0, x1, y0=-17.0, y1=-16.0):
    return MultiPolygon(rect(x0, x1, y0, y1), srid=4326)


def feat(props, poly):
    return {"type": "Feature", "properties": props, "geometry": json.loads(poly.geojson)}


@pytest.fixture
def ref():
    deptos = [
        feat({"departamen": "AREQUIPA"}, rect(-72, -71)),
        feat({"departamen": "TUMBES"}, rect(-71, -70)),
    ]
    provs = [
        feat({"departamen": "AREQUIPA", "provincia": "AREQUIPA"}, rect(-72, -71)),
        feat({"departamen": "TUMBES", "provincia": "TUMBES"}, rect(-71, -70)),
    ]
    dists = [
        feat({"departamen": "AREQUIPA", "provincia": "AREQUIPA", "distrito": "CERCADO"}, rect(-72, -71.5)),
        feat({"departamen": "AREQUIPA", "provincia": "AREQUIPA", "distrito": "YANAHUARA"}, rect(-71.5, -71)),
        feat({"departamen": "TUMBES", "provincia": "TUMBES", "distrito": "TUMBES"}, rect(-71, -70)),
    ]
    return Referencia.desde_features(deptos, provs, dists, nombre="sintetica-test")


# ----------------------------------------------------------------- consistencia punto-en-distrito


def test_evaluar_nivel_distrito_cuando_el_punto_cae_en_el_distrito_declarado(ref):
    g = mp(-71.9, -71.8, -16.6, -16.5)
    ev = evaluar_geometria(g, "AREQUIPA", "AREQUIPA", "CERCADO", ref)
    assert ev.consistente and ev.nivel == "distrito"
    assert ev.departamento_real == "AREQUIPA"
    assert ev.fraccion_en_departamento == pytest.approx(1.0)


def test_evaluar_nivel_departamento_si_el_distrito_declarado_no_coincide(ref):
    g = mp(-71.9, -71.8, -16.6, -16.5)  # cae en CERCADO, se declara YANAHUARA
    ev = evaluar_geometria(g, "AREQUIPA", "AREQUIPA", "YANAHUARA", ref)
    assert ev.consistente and ev.nivel == "provincia"


def test_evaluar_departamento_equivocado_es_inconsistente_y_reporta_donde_cae(ref):
    g = mp(-70.6, -70.5, -16.6, -16.5)  # TUMBES
    ev = evaluar_geometria(g, "AREQUIPA", "AREQUIPA", "CERCADO", ref)
    assert not ev.consistente and ev.nivel == "ninguno"
    assert ev.departamento_real == "TUMBES"


def test_normalizacion_tildes_y_mayusculas(ref):
    g = mp(-71.9, -71.8, -16.6, -16.5)
    assert evaluar_geometria(g, "Arequipa", "arequipa", " Cercado ", ref).nivel == "distrito"


def test_departamento_sin_referencia_no_es_evaluable(ref):
    ev = evaluar_geometria(mp(-71.9, -71.8), "NARNIA", "X", "Y", ref)
    assert ev.consistente is None and ev.nivel == "sin_referencia"


def test_umbral_de_fraccion_en_departamento(ref):
    # 43 % dentro de AREQUIPA y el punto representativo cae en TUMBES
    g = mp(-71.3, -70.6)
    assert not evaluar_geometria(g, "AREQUIPA", "AREQUIPA", "CERCADO", ref).consistente
    # 60 % en AREQUIPA con punto en AREQUIPA: pasa con 0,5 y falla con 0,7
    g2 = mp(-71.9, -70.4)  # 0,9/1,5 = 60 % dentro
    assert evaluar_geometria(g2, "AREQUIPA", "AREQUIPA", "CERCADO", ref, umbral=0.5).consistente
    assert not evaluar_geometria(g2, "AREQUIPA", "AREQUIPA", "CERCADO", ref, umbral=0.7).consistente


def test_sector_costero_no_se_penaliza_por_su_parte_en_el_mar(ref):
    # 0,6 x 0,6 en el mar (x < -72) + tira de 0,9 x 0,1 en tierra (AREQUIPA): 20 % del área total en el departamento
    costero = Polygon(((-72.6, -16.2), (-72.0, -16.2), (-72.0, -16.45), (-71.1, -16.45), (-71.1, -16.55),
                       (-72.0, -16.55), (-72.0, -16.8), (-72.6, -16.8), (-72.6, -16.2)))
    ev = evaluar_geometria(MultiPolygon(costero, srid=4326), "AREQUIPA", "AREQUIPA", "CERCADO", ref)
    assert ev.consistente and ev.fraccion_en_departamento == pytest.approx(1.0)


def test_lima_y_callao_son_equivalentes_a_nivel_departamento():
    deptos = [feat({"departamen": "CALLAO"}, rect(-72, -71)), feat({"departamen": "LIMA"}, rect(-71, -70))]
    r = Referencia.desde_features(deptos, [], [], nombre="x")
    assert evaluar_geometria(mp(-71.9, -71.8), "LIMA", "LIMA", "X", r).consistente
    assert evaluar_geometria(mp(-70.9, -70.8), "CALLAO", "CALLAO", "X", r).consistente


# ----------------------------------------------------------------- cliente: solo lectura


def test_cliente_pide_geometrias_con_campos_explicitos_sin_pii():
    from apps.catalog.test_import_t2_interrupciones import FakeResponse

    class S:
        headers = {}
        calls = []

        def get(self, url, params=None, timeout=None):
            self.calls.append((url, dict(params)))
            return FakeResponse({"type": "FeatureCollection", "features": [
                {"type": "Feature", "properties": {"objectid": 7, "sector": "A"},
                 "geometry": json.loads(rect(0, 1).geojson)}]})

    s = S()
    client = ArcGISClient("https://fake.example/FeatureServer/0", session=s, sleep=lambda x: None, retries=1)
    out = client.fetch_event_features([7, 8], simplify_deg=0.0001)
    url, p = s.calls[0]
    assert url.endswith("/query") and "applyEdits" not in url
    assert p["f"] == "geojson" and p["returnGeometry"] == "true" and p["outSR"] == 4326
    campos = p["outFields"].split(",")
    assert "*" not in campos
    for prohibido in ("encargado_del_registro", "created_user", "last_edited_user"):
        assert prohibido not in campos
    for requerido in ("objectid", "globalid", "eps", "departamento", "provincia", "distrito",
                      "cod_sector", "sector", "fecha_de_inicio", "fecha_de_registro"):
        assert requerido in campos
    assert 7 in out and out[7]["geometry"]["type"] == "Polygon"


def test_cliente_rechaza_campos_prohibidos():
    client = ArcGISClient("https://fake.example/FeatureServer/0", session=type("S", (), {"headers": {}})())
    with pytest.raises(ValueError):
        client.fetch_features(["objectid", "created_user"])
    with pytest.raises(ValueError):
        client.fetch_features(["*"])


# ----------------------------------------------------------------- escalera de resolución


class FakeEventClient:
    """Simula la capa de eventos: ``geoms`` = {objectid: Polygon}."""

    def __init__(self, geoms):
        self.geoms = geoms
        self.calls = []

    def fetch_event_features(self, objectids, simplify_deg=None):
        self.calls.append(list(objectids))
        return {
            oid: {"properties": {"objectid": oid}, "geometry": json.loads(self.geoms[oid].geojson)}
            for oid in objectids if oid in self.geoms
        }


def crear_sector(clave, geom, oid_vigente, eventos, dep="AREQUIPA", prov="AREQUIPA", dist="CERCADO"):
    """eventos: [(objectid, dias_desde_T0, dep, prov, dist)] ; el vigente debe ser uno de ellos."""
    s = InterrupcionSector.objects.create(
        eps_normalizada="EPS TEST", clave_sector=clave, nombre=clave, departamento=dep,
        provincia=prov, distrito=dist, geometry=geom, geometry_objectid=oid_vigente,
        geometry_event_start=T0 + timedelta(days=dict((e[0], e[1]) for e in eventos)[oid_vigente]),
    )
    for oid, dias, d, p, di in eventos:
        InterrupcionServicio.objects.create(
            objectid=oid, globalid=f"g{oid}", sector=s, eps_normalizada="EPS TEST", departamento=d,
            provincia=p, distrito=di, fecha_inicio=T0 + timedelta(days=dias), categoria_motivo="otros",
            situacion="Atendido", conexiones_afectadas=100, impacto_conexiones_hora=1000.0,
        )
    return s


def correr(ref, client, **kw):
    kw.setdefault("aplicar", True)
    return verificar_sectores(client, ref, now=T0 + timedelta(days=400), **kw)


def test_a_poligono_vigente_consistente_no_cambia(db, ref):
    g = mp(-71.9, -71.8, -16.6, -16.5)
    s = crear_sector("S", g, 1, [(1, 10, "AREQUIPA", "AREQUIPA", "CERCADO")])
    client = FakeEventClient({})
    r = correr(ref, client)
    s.refresh_from_db()
    assert s.geometria_estado == "ok" and s.geometria_metodo == "poligono_vigente_consistente"
    assert s.geometry.equals(g) and not SectorGeoRevision.objects.exists()
    assert client.calls == []  # sin red cuando el vigente ya es consistente
    assert r["estados"] == {"ok": 1}


def test_b_usa_el_poligono_consistente_mas_reciente_de_otro_evento(db, ref):
    mal = mp(-70.6, -70.5, -16.6, -16.5)  # TUMBES (evento más reciente, 30)
    bueno_viejo = mp(-71.9, -71.8, -16.6, -16.5)
    bueno_nuevo = mp(-71.7, -71.6, -16.6, -16.5)
    malo_medio = mp(-70.7, -70.6, -16.6, -16.5)
    s = crear_sector("S", mal, 30, [
        (30, 30, "AREQUIPA", "AREQUIPA", "CERCADO"),
        (20, 20, "AREQUIPA", "AREQUIPA", "CERCADO"),   # malo
        (10, 10, "AREQUIPA", "AREQUIPA", "CERCADO"),   # bueno más reciente
        (5, 5, "AREQUIPA", "AREQUIPA", "CERCADO"),     # bueno más antiguo
    ])
    client = FakeEventClient({20: malo_medio, 10: bueno_nuevo, 5: bueno_viejo})
    r = correr(ref, client)
    s.refresh_from_db()
    assert s.geometria_estado == "corregida_por_evento_anterior"
    assert s.geometry_objectid == 10 and s.geometry.equals(bueno_nuevo)
    assert s.geometry_event_start == T0 + timedelta(days=10)
    assert s.geometria_ultimo_evento_evaluado == 30
    rev = SectorGeoRevision.objects.get(sector=s)
    assert rev.geometria_original.equals(mal) and rev.objectid_original == 30 and rev.objectid_nuevo == 10
    assert rev.estado_resultante == "corregida_por_evento_anterior" and rev.motivo
    assert r["estados"] == {"corregida_por_evento_anterior": 1}


def test_c_ningun_poligono_consistente_queda_no_confiable_sin_inventar_ubicacion(db, ref):
    mal = mp(-70.6, -70.5, -16.6, -16.5)
    s = crear_sector("S", mal, 2, [
        (2, 20, "AREQUIPA", "AREQUIPA", "CERCADO"), (1, 10, "AREQUIPA", "AREQUIPA", "CERCADO")])
    client = FakeEventClient({1: mp(-70.7, -70.65, -16.6, -16.5)})
    correr(ref, client)
    s.refresh_from_db()
    assert s.geometria_estado == "no_confiable" and s.geometria_metodo == "ningun_poligono_consistente"
    assert s.eventos.count() == 2  # conserva sus eventos
    rev = SectorGeoRevision.objects.get(sector=s)
    assert rev.estado_resultante == "no_confiable" and rev.geometria_original.equals(mal)
    assert rev.detalle["evaluaciones"][0]["departamento_real"] == "TUMBES"


def test_sector_sin_geometria_se_marca_sin_geometria(db, ref):
    s = InterrupcionSector.objects.create(eps_normalizada="E", clave_sector="X", departamento="AREQUIPA")
    correr(ref, FakeEventClient({}))
    s.refresh_from_db()
    assert s.geometria_estado == "sin_geometria"


def test_dry_run_no_escribe(db, ref):
    mal = mp(-70.6, -70.5, -16.6, -16.5)
    s = crear_sector("S", mal, 1, [(1, 10, "AREQUIPA", "AREQUIPA", "CERCADO")])
    r = correr(ref, FakeEventClient({}), aplicar=False)
    s.refresh_from_db()
    assert s.geometria_estado == "no_verificada" and not SectorGeoRevision.objects.exists()
    assert r["estados"] == {"no_confiable": 1} and r["aplicado"] is False


def test_idempotencia(db, ref):
    mal = mp(-70.6, -70.5, -16.6, -16.5)
    crear_sector("A", mal, 30, [(30, 30, "AREQUIPA", "AREQUIPA", "CERCADO"), (10, 10, "AREQUIPA", "AREQUIPA", "CERCADO")])
    crear_sector("B", mal, 2, [(2, 5, "AREQUIPA", "AREQUIPA", "CERCADO")])
    crear_sector("C", mp(-71.9, -71.8, -16.6, -16.5), 3, [(3, 5, "AREQUIPA", "AREQUIPA", "CERCADO")])
    client = FakeEventClient({10: mp(-71.7, -71.6, -16.6, -16.5)})

    def foto():
        return (
            [(s.pk, s.geometria_estado, s.geometria_metodo, s.geometry_objectid, s.geometry.wkb.hex(), s.geometria_verificada_at)
             for s in InterrupcionSector.objects.order_by("pk")],
            SectorGeoRevision.objects.count(),
        )

    correr(ref, client)
    antes = foto()
    r2 = correr(ref, client)
    assert foto() == antes
    assert r2["cambios"] == 0


def test_reversibilidad(db, ref):
    mal = mp(-70.6, -70.5, -16.6, -16.5)
    s = crear_sector("S", mal, 30, [(30, 30, "AREQUIPA", "AREQUIPA", "CERCADO"), (10, 10, "AREQUIPA", "AREQUIPA", "CERCADO")])
    n = crear_sector("N", mal, 2, [(2, 5, "AREQUIPA", "AREQUIPA", "CERCADO")])
    correr(ref, FakeEventClient({10: mp(-71.7, -71.6, -16.6, -16.5)}))
    revertir_sector(s)
    revertir_sector(n)
    s.refresh_from_db(), n.refresh_from_db()
    assert s.geometry.equals(mal) and s.geometry_objectid == 30
    assert s.geometry_event_start == T0 + timedelta(days=30)
    assert s.geometria_estado == "no_verificada" and n.geometria_estado == "no_verificada"
    assert SectorGeoRevision.objects.filter(revertida_at__isnull=True).count() == 0
    assert InterrupcionServicio.objects.count() == 3


def test_solo_discrepantes_limita_a_sectores_con_bandera(db, ref):
    mal = mp(-70.6, -70.5, -16.6, -16.5)
    a = crear_sector("A", mal, 1, [(1, 5, "AREQUIPA", "AREQUIPA", "CERCADO")])
    b = crear_sector("B", mal, 2, [(2, 5, "AREQUIPA", "AREQUIPA", "CERCADO")])
    SectorConciliacion.objects.create(sector=a, estado="asignado", departamento_discrepa=True)
    SectorConciliacion.objects.create(sector=b, estado="asignado", departamento_discrepa=False)
    r = correr(ref, FakeEventClient({}), solo_discrepantes=True)
    a.refresh_from_db(), b.refresh_from_db()
    assert a.geometria_estado == "no_confiable" and b.geometria_estado == "no_verificada"
    assert r["sectores_evaluados"] == 1


def test_comando_dry_run_por_defecto_y_aplicar(db, ref):
    mal = mp(-70.6, -70.5, -16.6, -16.5)
    s = crear_sector("S", mal, 1, [(1, 5, "AREQUIPA", "AREQUIPA", "CERCADO")])
    base = "apps.catalog.management.commands.verificar_geo_sectores_interrupciones"
    with patch(f"{base}.obtener_cliente", return_value=FakeEventClient({})), \
         patch(f"{base}.obtener_referencia", return_value=ref):
        out = StringIO()
        call_command("verificar_geo_sectores_interrupciones", "--dry-run", "--json", stdout=out)
        s.refresh_from_db()
        assert s.geometria_estado == "no_verificada" and json.loads(out.getvalue())["aplicado"] is False
        call_command("verificar_geo_sectores_interrupciones", "--aplicar", "--json", stdout=StringIO())
        s.refresh_from_db()
        assert s.geometria_estado == "no_confiable"
        with pytest.raises(Exception):
            call_command("verificar_geo_sectores_interrupciones", "--aplicar", "--dry-run", stdout=StringIO())
        call_command("verificar_geo_sectores_interrupciones", "--revertir", stdout=StringIO())
        s.refresh_from_db()
        assert s.geometria_estado == "no_verificada"


# ----------------------------------------------------------------- integración con la conciliación


V = "t2-geo-test"


def _t2_mundo():
    for level, node, parent, geom, props in (
        ("t2-n1", "AREQ_1", None, mp(-72, -71), {"padre": "AREQUIPA"}),
        ("t2-n1_5", "AREQ_1.1", "AREQ_1", mp(-72, -71), {}),
    ):
        T2Geometry.objects.create(level=level, node_id=node, parent_node_id=parent, geometry_version=V,
                                  geometry=geom, properties=props)


def test_conciliacion_excluye_no_confiable_y_mantiene_el_resto(db):
    _t2_mundo()
    bueno = InterrupcionSector.objects.create(eps_normalizada="E", clave_sector="B", departamento="AREQUIPA",
                                              geometry=mp(-71.9, -71.8, -16.6, -16.5))
    malo = InterrupcionSector.objects.create(eps_normalizada="E", clave_sector="M", departamento="AREQUIPA",
                                             geometry=mp(-71.7, -71.6, -16.6, -16.5), geometria_estado="no_confiable")
    corr = InterrupcionSector.objects.create(eps_normalizada="E", clave_sector="C", departamento="AREQUIPA",
                                             geometry=mp(-71.5, -71.4, -16.6, -16.5),
                                             geometria_estado="corregida_por_evento_anterior")
    r = conciliar()
    assert r["estados"] == {"asignado": 2, "geometria_no_confiable": 1}
    assert SectorConciliacion.objects.get(sector=malo).estado == "geometria_no_confiable"
    assert "geometria_no_confiable" in SectorConciliacion.objects.get(sector=malo).flags
    assert SectorConciliacion.objects.get(sector=bueno).n1_5_node_id == "AREQ_1.1"
    assert SectorConciliacion.objects.get(sector=corr).n1_5_node_id == "AREQ_1.1"
    assert not malo.unidades_t2.exists()
    assert r["geometry_version"] == V


# ----------------------------------------------------------------- T2 intacto


def _hash_t2():
    with connection.cursor() as cur:
        cur.execute(
            "SELECT count(*), md5(string_agg(level||node_id||geometry_version||ST_AsEWKB(geometry)::text, "
            "'|' ORDER BY level, node_id, geometry_version)) FROM catalog_t2geometry"
        )
        return cur.fetchone()


def test_las_tablas_t2_no_cambian(db, ref):
    _t2_mundo()
    T2Geometry.objects.create(level="t2-n2", node_id="N2_X", geometry_version=V, geometry=mp(-72, -71.5))
    mal = mp(-70.6, -70.5, -16.6, -16.5)
    crear_sector("S", mal, 30, [(30, 30, "AREQUIPA", "AREQUIPA", "CERCADO"), (10, 10, "AREQUIPA", "AREQUIPA", "CERCADO")])
    crear_sector("N", mal, 2, [(2, 5, "AREQUIPA", "AREQUIPA", "CERCADO")])
    antes = _hash_t2()
    correr(ref, FakeEventClient({10: mp(-71.7, -71.6, -16.6, -16.5)}))
    conciliar()
    for s in InterrupcionSector.objects.all():
        revertir_sector(s)
    assert _hash_t2() == antes and antes[0] == 3
