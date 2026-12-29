"""Conciliación sector de interrupciones -> unidades T2 N1/N1.5 (geometrías sintéticas, sin red).

Mundo sintético cerca de Arequipa (lon -71, lat -16), cuadrados de ~3 km:

    N1  AREQ_1: x[-71.00,-70.94]   (padre de AREQ_1.1 y AREQ_1.2)
    N1  AREQ_2: x[-70.94,-70.88]   (padre de AREQ_2.1)
    N1.5 AREQ_1.1: x[-71.00,-70.97]   N1.5 AREQ_1.2: x[-70.97,-70.94]
    N1.5 AREQ_2.1: x[-70.94,-70.88]
"""

import pytest
from django.contrib.gis.geos import GEOSGeometry, MultiPolygon, Polygon
from django.core.management import call_command
from django.db import connection

from apps.catalog.conciliacion_interrupciones import (
    CRS_METRICO,
    conciliar,
    departamento_compatible,
    normalizar_departamento,
    sensibilidad_buffers,
)
from apps.catalog.models import InterrupcionSector, SectorConciliacion, SectorUnidadT2, T2Geometry

Y0, Y1 = -16.00, -15.98
V = "t2-test"


def sq(x0, x1, y0=Y0, y1=Y1):
    return MultiPolygon(Polygon(((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))), srid=4326)


def unidad(level, node_id, geom, parent=None, padre_region="AREQUIPA"):
    return T2Geometry.objects.create(
        level=level,
        node_id=node_id,
        parent_node_id=parent,
        geometry_version=V,
        geometry=geom,
        properties={"padre": padre_region} if level == "t2-n1" else {},
    )


def sector(clave, geom, departamento="AREQUIPA"):
    return InterrupcionSector.objects.create(
        eps_normalizada="EPS TEST S.A.", clave_sector=clave, nombre=clave, departamento=departamento, geometry=geom
    )


@pytest.fixture
def mundo(db):
    unidad("t2-n1", "AREQ_1", sq(-71.00, -70.94))
    unidad("t2-n1", "AREQ_2", sq(-70.94, -70.88))
    unidad("t2-n1_5", "AREQ_1.1", sq(-71.00, -70.97), parent="AREQ_1")
    unidad("t2-n1_5", "AREQ_1.2", sq(-70.97, -70.94), parent="AREQ_1")
    unidad("t2-n1_5", "AREQ_2.1", sq(-70.94, -70.88), parent="AREQ_2")


def area_geografica_m2(geom):
    with connection.cursor() as cur:
        cur.execute("SELECT ST_Area(ST_GeomFromEWKT(%s)::geography)", [geom.ewkt])
        return cur.fetchone()[0]


def principal(s, nivel):
    return SectorUnidadT2.objects.get(sector=s, nivel=nivel, es_principal=True)


def test_crs_metrico_documentado_es_de_area_igual(db):
    with connection.cursor() as cur:
        cur.execute("SELECT srtext FROM spatial_ref_sys WHERE srid = %s", [CRS_METRICO])
        assert "Equal_Area" in cur.fetchone()[0]


def test_sector_dentro_de_una_unidad_fraccion_uno_y_areas_correctas(mundo):
    g = sq(-70.99, -70.98)
    s = sector("S1", g)
    conciliar()
    fila = principal(s, "t2-n1_5")
    assert fila.node_id == "AREQ_1.1"
    assert fila.fraccion_del_sector == pytest.approx(1.0, abs=1e-3)
    assert fila.area_solape_m2 == pytest.approx(area_geografica_m2(g), rel=2e-3)
    u = T2Geometry.objects.get(level="t2-n1_5", node_id="AREQ_1.1")
    assert fila.fraccion_de_la_unidad == pytest.approx(area_geografica_m2(g) / area_geografica_m2(u.geometry), rel=5e-3)
    assert principal(s, "t2-n1").node_id == "AREQ_1"
    c = SectorConciliacion.objects.get(sector=s)
    assert c.estado == "asignado" and c.flags == [] and c.n1_coherente is True
    assert c.region == "AREQUIPA" and c.n1_5_node_id == "AREQ_1.1" and c.n1_node_id == "AREQ_1"


def test_sector_que_cruza_dos_unidades_asigna_por_mayor_solape_y_marca(mundo):
    s = sector("S2", sq(-70.99, -70.96))  # 2/3 en AREQ_1.1, 1/3 en AREQ_1.2
    conciliar()
    filas = SectorUnidadT2.objects.filter(sector=s, nivel="t2-n1_5").order_by("rango")
    assert [f.node_id for f in filas] == ["AREQ_1.1", "AREQ_1.2"]
    assert [f.es_principal for f in filas] == [True, False]
    assert filas[0].fraccion_del_sector == pytest.approx(2 / 3, abs=0.01)
    assert filas[1].fraccion_del_sector == pytest.approx(1 / 3, abs=0.01)
    assert sum(f.fraccion_del_sector for f in filas) == pytest.approx(1.0, abs=1e-3)
    # no se reparte el impacto: exactamente un principal por sector y nivel
    assert SectorUnidadT2.objects.filter(sector=s, es_principal=True).count() == 2  # N1 y N1.5
    c = SectorConciliacion.objects.get(sector=s)
    assert c.n_unidades_n1_5 == 2 and c.n_unidades_n1 == 1
    assert "cruza_varias_unidades" in c.flags
    assert c.fraccion_dominante_n1_5 == pytest.approx(2 / 3, abs=0.01)
    assert c.fraccion_dominante_n1 == pytest.approx(1.0, abs=1e-3)


def test_umbral_dominante_configurable(mundo):
    s = sector("S2", sq(-70.99, -70.96))
    conciliar(umbral_dominante=0.5)
    assert "cruza_varias_unidades" not in SectorConciliacion.objects.get(sector=s).flags


def test_sector_sin_solape_queda_sin_asignar_y_sin_filas_puente(mundo):
    s = sector("LEJOS", sq(-70.50, -70.49))
    conciliar()
    c = SectorConciliacion.objects.get(sector=s)
    assert c.estado == "sin_solape" and "sin_solape" in c.flags
    assert c.n1_5_node_id == "" and c.n1_node_id == "" and c.n1_coherente is None
    assert not SectorUnidadT2.objects.filter(sector=s).exists()


def test_sector_sin_geometria_no_se_inventa_ubicacion(mundo):
    s = sector("SINPOL", None)
    r = conciliar()
    c = SectorConciliacion.objects.get(sector=s)
    assert c.estado == "sin_geometria" and "sin_geometria" in c.flags and c.n1_5_node_id == ""
    assert not SectorUnidadT2.objects.filter(sector=s).exists()
    assert r["estados"]["sin_geometria"] == 1


def test_geometria_invalida_se_corrige_con_makevalid_y_se_marca(mundo):
    corbata = MultiPolygon(
        Polygon(((-70.99, -16.00), (-70.98, -15.98), (-70.98, -16.00), (-70.99, -15.98), (-70.99, -16.00))),
        srid=4326,
    )
    assert not corbata.valid
    s = sector("CORBATA", corbata)
    conciliar()
    c = SectorConciliacion.objects.get(sector=s)
    assert c.geometria_corregida is True and "geometria_corregida" in c.flags
    assert c.estado == "asignado" and c.n1_5_node_id == "AREQ_1.1"
    assert c.area_sector_m2 > 0


def test_desempate_determinista_mismo_solape_gana_node_id_menor(db):
    unidad("t2-n1", "AREQ_1", sq(-71.00, -70.94))
    # dos fragmentos con geometría idéntica -> solape idéntico
    unidad("t2-n1_5", "AREQ_1.2", sq(-71.00, -70.97), parent="AREQ_1")
    unidad("t2-n1_5", "AREQ_1.1", sq(-71.00, -70.97), parent="AREQ_1")
    s = sector("EMPATE", sq(-70.99, -70.98))
    conciliar()
    assert principal(s, "t2-n1_5").node_id == "AREQ_1.1"
    assert principal(s, "t2-n1_5").rango == 1
    assert SectorUnidadT2.objects.get(sector=s, node_id="AREQ_1.2").rango == 2


def test_idempotencia_misma_tabla_tras_repetir(mundo):
    sector("A", sq(-70.99, -70.98))
    sector("B", sq(-70.99, -70.96))
    sector("C", sq(-70.50, -70.49))
    sector("D", None)

    def foto():
        puente = list(
            SectorUnidadT2.objects.order_by("sector_id", "nivel", "node_id").values_list(
                "sector_id", "nivel", "node_id", "area_solape_m2", "fraccion_del_sector", "es_principal", "rango"
            )
        )
        res = list(
            SectorConciliacion.objects.order_by("sector_id").values_list(
                "sector_id", "estado", "n1_node_id", "n1_5_node_id", "flags", "fraccion_dominante_n1_5"
            )
        )
        return puente, res

    conciliar()
    a = foto()
    conciliar()
    b = foto()
    assert a == b
    assert SectorConciliacion.objects.count() == 4


def test_reconstruye_y_elimina_filas_obsoletas(mundo):
    s = sector("A", sq(-70.99, -70.98))
    conciliar()
    SectorUnidadT2.objects.create(
        sector=s, nivel="t2-n1_5", node_id="FANTASMA", area_solape_m2=1, fraccion_del_sector=0.1,
        fraccion_de_la_unidad=0.1, rango=9,
    )
    conciliar()
    assert not SectorUnidadT2.objects.filter(node_id="FANTASMA").exists()


def test_dry_run_no_escribe_pero_devuelve_resumen(mundo):
    sector("A", sq(-70.99, -70.98))
    r = conciliar(dry_run=True)
    assert r["estados"]["asignado"] == 1
    assert SectorUnidadT2.objects.count() == 0 and SectorConciliacion.objects.count() == 0


def test_coherencia_n1_directo_con_padre_del_n15_asignado(db):
    unidad("t2-n1", "AREQ_1", sq(-71.00, -70.94))
    unidad("t2-n1", "AREQ_2", sq(-70.94, -70.88))
    unidad("t2-n1_5", "AREQ_1.1", sq(-71.00, -70.97), parent="AREQ_1")
    # N1.5 geométricamente dentro de AREQ_2 pero cuyo padre declarado es AREQ_1 (incoherente)
    unidad("t2-n1_5", "AREQ_1.9", sq(-70.93, -70.90), parent="AREQ_1")
    ok = sector("OK", sq(-70.99, -70.98))
    mal = sector("MAL", sq(-70.92, -70.91))
    conciliar()
    c_ok = SectorConciliacion.objects.get(sector=ok)
    c_mal = SectorConciliacion.objects.get(sector=mal)
    assert c_ok.n1_coherente is True and c_ok.n1_padre_del_n1_5 == "AREQ_1"
    assert c_mal.n1_node_id == "AREQ_2" and c_mal.n1_padre_del_n1_5 == "AREQ_1"
    assert c_mal.n1_coherente is False and "n1_incoherente_con_padre_n15" in c_mal.flags


def test_umbral_minimo_descarta_solapes_despreciables(db):
    unidad("t2-n1", "AREQ_1", sq(-71.00, -70.94))
    unidad("t2-n1_5", "AREQ_1.1", sq(-71.00, -70.97), parent="AREQ_1")
    unidad("t2-n1_5", "AREQ_1.2", sq(-70.97, -70.94), parent="AREQ_1")
    # ~1 % del sector invade AREQ_1.2: se conserva como solape secundario
    s1 = sector("RASPA1", sq(-70.9801, -70.9699))
    # ~0,05 % (menos de 0,1 %): se descarta como ruido de borde
    s2 = sector("RASPA2", sq(-70.98, -70.969995))
    conciliar()
    nodos1 = set(SectorUnidadT2.objects.filter(sector=s1, nivel="t2-n1_5").values_list("node_id", flat=True))
    assert nodos1 == {"AREQ_1.1", "AREQ_1.2"}
    nodos2 = set(SectorUnidadT2.objects.filter(sector=s2, nivel="t2-n1_5").values_list("node_id", flat=True))
    assert nodos2 == {"AREQ_1.1"}
    c2 = SectorConciliacion.objects.get(sector=s2)
    assert c2.n_unidades_n1_5 == 1 and "cruza_varias_unidades" not in c2.flags


def test_sector_parcialmente_fuera_de_territorio_se_marca(db):
    unidad("t2-n1", "AREQ_1", sq(-71.00, -70.94))
    unidad("t2-n1_5", "AREQ_1.1", sq(-71.00, -70.97), parent="AREQ_1")
    s = sector("BORDE", sq(-71.01, -70.99))  # mitad fuera del territorio
    conciliar()
    c = SectorConciliacion.objects.get(sector=s)
    assert c.estado == "asignado"
    assert c.fraccion_cubierta == pytest.approx(0.5, abs=0.01)
    assert "parcialmente_fuera_territorio" in c.flags and "cruza_varias_unidades" in c.flags


def test_normalizacion_de_departamento_y_lima():
    assert normalizar_departamento("  Apurímac ") == "APURIMAC"
    assert normalizar_departamento("SAN MARTÍN") == "SAN MARTIN"
    assert departamento_compatible("LIMA", "LIMA_METROPOLITANA")
    assert departamento_compatible("Lima", "LIMA_REGION_NORTE")
    assert departamento_compatible("LIMA", "LIMA_REGION_SUR")
    assert departamento_compatible("CALLAO", "LIMA_METROPOLITANA")
    assert not departamento_compatible("CALLAO", "LIMA_REGION_SUR")
    assert departamento_compatible("LA LIBERTAD", "LA_LIBERTAD")
    assert departamento_compatible("Apurímac", "APURIMAC")
    assert not departamento_compatible("CUSCO", "AREQUIPA")
    assert departamento_compatible("", "AREQUIPA") is None  # sin dato: no se puede juzgar
    assert departamento_compatible("SEDE CENTRAL", "AREQUIPA") is False


def test_discrepancia_de_departamento_se_marca_sin_reasignar(mundo):
    ok = sector("OK", sq(-70.99, -70.98), departamento="Arequipa")
    mal = sector("MAL", sq(-70.99, -70.98), departamento="CUSCO")
    sin = sector("SIN", sq(-70.99, -70.98), departamento="")
    conciliar()
    assert SectorConciliacion.objects.get(sector=ok).departamento_discrepa is False
    c = SectorConciliacion.objects.get(sector=mal)
    assert c.departamento_discrepa is True and "departamento_discrepante" in c.flags
    assert c.n1_5_node_id == "AREQ_1.1"  # no se fuerza otra unidad
    assert SectorConciliacion.objects.get(sector=sin).departamento_discrepa is None


def test_buffer_asigna_sector_cercano_que_sin_buffer_no_solapa(mundo):
    # a ~300 m al oeste de AREQ_1 (1 grado de lon ~ 107 km a -16: 0.003 grados ~ 320 m)
    s = sector("CERCA", sq(-71.0060, -71.0030))
    conciliar()
    assert SectorConciliacion.objects.get(sector=s).estado == "sin_solape"
    conciliar(buffer_m=500)
    c = SectorConciliacion.objects.get(sector=s)
    assert c.estado == "asignado" and c.buffer_m == 500 and c.n1_5_node_id == "AREQ_1.1"
    conciliar(buffer_m=100)
    assert SectorConciliacion.objects.get(sector=s).estado == "sin_solape"


def test_sensibilidad_buffers_cuenta_cambios_de_n15_sin_escribir(mundo):
    # sector con ~50 % / 50 % de reparto aparente: el buffer puede cambiar la principal
    sector("A", sq(-70.99, -70.98))  # estable
    sector("CERCA", sq(-71.0060, -71.0030))  # entra con 500 m
    conciliar()
    antes = SectorUnidadT2.objects.count()
    r = sensibilidad_buffers((100, 500))
    assert SectorUnidadT2.objects.count() == antes  # no persiste
    assert r[100]["asignados"] == 1 and r[500]["asignados"] == 2
    assert r[500]["nuevos_asignados"] == 1
    assert r[500]["cambian_n1_5"] == 0 and r[100]["cambian_n1_5"] == 0
    assert r[500]["base_asignados"] == 1


def test_comando_dry_run_y_resumen(mundo, capsys):
    sector("A", sq(-70.99, -70.98))
    call_command("conciliar_interrupciones_t2", "--dry-run")
    out = capsys.readouterr().out
    assert "asignado" in out and "DRY-RUN" in out
    assert SectorConciliacion.objects.count() == 0
    call_command("conciliar_interrupciones_t2", "--umbral-dominante", "0.8", "--buffer-m", "0")
    assert SectorConciliacion.objects.count() == 1
    assert isinstance(GEOSGeometry("POINT(0 0)").srid, (int, type(None)))
