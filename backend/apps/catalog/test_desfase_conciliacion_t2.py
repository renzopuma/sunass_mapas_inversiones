"""Aviso de tabla puente desfasada cuando T2 se recarga (``geometry_version`` activo distinto).

Tras ``import_t2_geojson --replace`` la tabla ``SectorUnidadT2`` conserva la versión anterior;
``diagnosticar_desfase`` lo detecta sin escribir nada y el comando lo expone con ``--verificar-desfase``.
"""

import pytest
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.catalog.conciliacion_interrupciones import conciliar, diagnosticar_desfase
from apps.catalog.models import InterrupcionSector, SectorUnidadT2, T2Geometry

V1, V2 = "t2-v1", "t2-v2"


def sq(x0, x1, y0=-16.00, y1=-15.98):
    return MultiPolygon(Polygon(((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))), srid=4326)


def unidad(level, node_id, geom, version, parent=None, active=True):
    return T2Geometry.objects.create(
        level=level, node_id=node_id, parent_node_id=parent, geometry_version=version,
        geometry=geom, active=active, properties={"padre": "AREQUIPA"} if level == "t2-n1" else {},
    )


@pytest.fixture
def conciliado(db):
    unidad("t2-n1", "AREQ_1", sq(-71.00, -70.94), V1)
    unidad("t2-n1_5", "AREQ_1.1", sq(-71.00, -70.94), V1, parent="AREQ_1")
    InterrupcionSector.objects.create(
        eps_normalizada="EPS TEST S.A.", clave_sector="S1", nombre="S1", departamento="AREQUIPA", geometry=sq(-70.99, -70.98)
    )
    conciliar()


def test_sin_puente_no_hay_desfase(db):
    unidad("t2-n1", "AREQ_1", sq(-71.00, -70.94), V1)
    r = diagnosticar_desfase()
    assert r["desfasada"] is False and r["versiones_puente"] == []


def test_puente_al_dia_no_esta_desfasado(conciliado):
    r = diagnosticar_desfase()
    assert r["desfasada"] is False
    assert r["versiones_activas"] == [V1] and r["versiones_puente"] == [V1]
    assert r["nodos_huerfanos"] == {}


def test_recarga_de_t2_con_nueva_version_marca_desfase(conciliado):
    T2Geometry.objects.update(active=False)
    unidad("t2-n1", "AREQ_1", sq(-71.00, -70.94), V2)
    unidad("t2-n1_5", "AREQ_1.1", sq(-71.00, -70.94), V2, parent="AREQ_1")
    r = diagnosticar_desfase()
    assert r["desfasada"] is True
    assert r["versiones_activas"] == [V2] and r["versiones_puente"] == [V1]
    assert any("versión" in m for m in r["motivos"])


def test_misma_version_pero_nodo_desaparecido_marca_huerfano(conciliado):
    T2Geometry.objects.filter(level="t2-n1_5", node_id="AREQ_1.1").update(active=False)
    r = diagnosticar_desfase()
    assert r["desfasada"] is True
    assert r["nodos_huerfanos"] == {"t2-n1_5": ["AREQ_1.1"]}


def test_diagnostico_no_escribe(conciliado):
    antes = SectorUnidadT2.objects.count()
    T2Geometry.objects.update(active=False)
    diagnosticar_desfase()
    assert SectorUnidadT2.objects.count() == antes


def test_comando_verificar_desfase_falla_si_desfasada_y_pasa_si_no(conciliado, capsys):
    call_command("conciliar_interrupciones_t2", "--verificar-desfase")
    T2Geometry.objects.update(active=False)
    unidad("t2-n1", "AREQ_1", sq(-71.00, -70.94), V2)
    with pytest.raises(CommandError, match="desfas"):
        call_command("conciliar_interrupciones_t2", "--verificar-desfase")
    # no escribió: el puente sigue en V1
    assert set(SectorUnidadT2.objects.values_list("geometry_version", flat=True)) == {V1}
