"""Geometría de sectores: reparación y respaldo con evento anterior (HTTP simulado)."""

import pytest

from apps.catalog.models import InterrupcionSector
from apps.catalog.test_import_t2_interrupciones import FakeSession, attrs, run, square


def test_polygonal_multipolygon_conserva_solo_partes_poligonales():
    from apps.catalog.interrupciones_loader import polygonal_multipolygon

    # corbata (autointersección): make_valid no devuelve un polígono simple
    bowtie = {"type": "Polygon", "coordinates": [[[0, 0], [2, 2], [2, 0], [0, 2], [0, 0]]]}
    g = polygonal_multipolygon(bowtie)
    assert g.geom_type == "MultiPolygon" and g.valid and not g.empty and g.srid == 4326
    # degenerado (línea): sin área -> error, no se inventa nada
    with pytest.raises(ValueError):
        polygonal_multipolygon({"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [2, 2], [0, 0]]]})


@pytest.mark.django_db
def test_sector_usa_geometria_del_evento_anterior_si_el_ultimo_no_trae_poligono():
    rows = [attrs(1, cod_sector="A1", sector="S A"), attrs(2, cod_sector="A1", sector="S A")]
    s = run(FakeSession(rows, {1: square(-71.0, -16.0), 2: None}))
    sec = InterrupcionSector.objects.get(clave_sector="COD:A1")
    assert sec.geometry_objectid == 1 and sec.geometry is not None
    assert s["sectores_geometria_de_evento_anterior"] == 1 and s["sectores_sin_geometria_utilizable"] == 0


@pytest.mark.django_db
def test_sector_sin_ningun_poligono_queda_con_geometria_nula_y_contado():
    s = run(FakeSession([attrs(1, cod_sector="A1", sector="S A")], {1: None}))
    assert InterrupcionSector.objects.get().geometry is None
    assert s["sectores_sin_geometria_utilizable"] == 1


@pytest.mark.django_db
def test_importador_no_revierte_un_sector_corregido_sin_eventos_nuevos():
    from apps.catalog.models import InterrupcionServicio

    rows = [attrs(1, cod_sector="A1", sector="S A"), attrs(2, cod_sector="A1", sector="S A")]
    session = FakeSession(rows, {1: square(-71.0, -16.0), 2: square(-71.5, -16.5)})
    run(session)
    # la verificación geográfica eligió el polígono del evento 1 (más antiguo)
    sec = InterrupcionSector.objects.get(clave_sector="COD:A1")
    ev1 = InterrupcionServicio.objects.get(objectid=1)
    sec.geometry_objectid, sec.geometry_event_start = 1, ev1.fecha_inicio
    sec.geometria_estado, sec.geometria_ultimo_evento_evaluado = "corregida_por_evento_anterior", 2
    sec.save()
    run(session)  # reimportación sin eventos nuevos
    sec.refresh_from_db()
    assert sec.geometry_objectid == 1 and sec.geometria_estado == "corregida_por_evento_anterior"
    # llega un evento más reciente: la geometría se baja de nuevo y debe verificarse otra vez
    session.rows[3] = attrs(3, cod_sector="A1", sector="S A", fecha_de_inicio=ev1.fecha_inicio.timestamp() * 1000 + 10**10)
    session.geoms[3] = square(-72.0, -16.0)
    run(session)
    sec.refresh_from_db()
    assert sec.geometry_objectid == 3 and sec.geometria_estado == "no_verificada"
