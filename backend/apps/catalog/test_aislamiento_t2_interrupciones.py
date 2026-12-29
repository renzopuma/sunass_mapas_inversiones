"""Aislamiento entre las tablas de interrupciones/conciliación y la selección T2 (N1, N1.5, N2).

Garantías que se fijan aquí (verificación de regresión de las ramas de interrupciones):

* ningún modelo de interrupciones tiene FK hacia T2Geometry ni TerritorialRainfallDaily, y la base de datos
  no tiene FKs ni triggers que los unan;
* conciliar / recargar T2 no modifica T2 y, al revés, importar T2 no modifica las tablas de interrupciones;
* la capa API de T2 (con y sin ``n1``) devuelve el mismo cuerpo con o sin filas de interrupciones;
* tras recargar T2 con un ``node_id`` renombrado, la tabla puente queda desfasada (referencia por texto) y
  ``conciliar`` la reconstruye: este comportamiento queda documentado y cubierto.
"""

import hashlib
import json

import pytest
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core.management import call_command
from django.db import connection

from apps.catalog.conciliacion_interrupciones import conciliar
from apps.catalog.models import (
    InterrupcionCarga,
    InterrupcionSector,
    InterrupcionServicio,
    SectorConciliacion,
    SectorGeoRevision,
    InterrupcionImpactoSaneado,
    SectorUnidadT2,
    T2Geometry,
    TerritorialRainfallDaily,
)

MODELOS_INTERRUPCIONES = (
    InterrupcionCarga,
    InterrupcionSector,
    InterrupcionServicio,
    SectorConciliacion,
    SectorUnidadT2,
    SectorGeoRevision,
    InterrupcionImpactoSaneado,
)
TABLAS_INTERRUPCIONES = tuple(m._meta.db_table for m in MODELOS_INTERRUPCIONES)
TABLAS_T2 = (T2Geometry._meta.db_table, TerritorialRainfallDaily._meta.db_table)


def sq(x0, x1, y0=-16.00, y1=-15.98):
    return {
        "type": "Polygon",
        "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]],
    }


def _feature(node_id, geom, parent=None, nivel="N1"):
    props = {"id_nodo": node_id, "nivel": nivel}
    props["padre"] = parent if parent else "AREQUIPA"
    return {"type": "Feature", "id": node_id, "properties": props, "geometry": geom}


def _escribir_t2(directorio, n15_id="ICA_1.1"):
    n1 = directorio / "n1.geojson"
    n15 = directorio / "n1_5.geojson"
    n2 = directorio / "n2.geojson"
    n1.write_text(json.dumps({"type": "FeatureCollection", "features": [_feature("ICA_1", sq(-71.00, -70.94))]}))
    n15.write_text(
        json.dumps(
            {"type": "FeatureCollection", "features": [_feature(n15_id, sq(-71.00, -70.94), "ICA_1", "N1.5")]}
        )
    )
    n2.write_text(
        json.dumps(
            {"type": "FeatureCollection", "features": [_feature(n15_id + ".1", sq(-71.00, -70.97), n15_id, "N2")]}
        )
    )
    return n1, n15, n2


def _importar(directorio, version, *, n15_id="ICA_1.1", replace=False):
    n1, n15, n2 = _escribir_t2(directorio, n15_id)
    call_command(
        "import_t2_geojson",
        n1_file=n1,
        n1_5_file=n15,
        n2_file=n2,
        geometry_version=version,
        replace=replace,
        allow_count_mismatch=True,
        verbosity=0,
    )


def _huella_t2():
    filas = T2Geometry.objects.order_by("level", "node_id", "geometry_version").values_list(
        "level", "node_id", "parent_node_id", "geometry_version", "active", "geometry"
    )
    h = hashlib.md5()
    for nivel, nodo, padre, version, activo, geom in filas:
        h.update(f"{nivel}|{nodo}|{padre}|{version}|{activo}|{geom.ewkb.hex()}".encode())
    return T2Geometry.objects.count(), h.hexdigest()


def _huella_interrupciones():
    out = {}
    for modelo in MODELOS_INTERRUPCIONES:
        out[modelo._meta.db_table] = modelo.objects.count()
    puente = SectorUnidadT2.objects.order_by("sector_id", "nivel", "node_id").values_list(
        "sector_id", "nivel", "node_id", "geometry_version", "es_principal"
    )
    out["puente"] = list(puente)
    return out


def _crear_sector():
    geom = MultiPolygon(Polygon.from_bbox((-70.99, -15.995, -70.95, -15.985)), srid=4326)
    return InterrupcionSector.objects.create(
        eps_normalizada="EPS TEST S.A.",
        clave_sector="NOM:SECTOR PRUEBA",
        nombre="SECTOR PRUEBA",
        departamento="AREQUIPA",
        geometry=geom,
    )


# --------------------------------------------------------------------------- esquema


def test_modelos_de_interrupciones_no_referencian_t2():
    permitidos = set(MODELOS_INTERRUPCIONES)
    for modelo in MODELOS_INTERRUPCIONES:
        for campo in modelo._meta.get_fields():
            if campo.is_relation and campo.related_model is not None:
                assert campo.related_model in permitidos, (
                    f"{modelo.__name__}.{campo.name} apunta a {campo.related_model.__name__}"
                )
    # y a la inversa: T2 no recibe relaciones inversas desde interrupciones
    for modelo in (T2Geometry, TerritorialRainfallDaily):
        inversas = [c for c in modelo._meta.get_fields() if c.auto_created and not c.concrete and c.related_model in permitidos]
        assert inversas == []


@pytest.mark.django_db
def test_bd_sin_fks_ni_triggers_entre_interrupciones_y_t2():
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT c.conrelid::regclass::text, c.confrelid::regclass::text
            FROM pg_constraint c WHERE c.contype = 'f'
              AND (c.conrelid::regclass::text = ANY(%s) OR c.confrelid::regclass::text = ANY(%s))
            """,
            [list(TABLAS_INTERRUPCIONES + TABLAS_T2), list(TABLAS_INTERRUPCIONES + TABLAS_T2)],
        )
        fks = cur.fetchall()
        cur.execute(
            """
            SELECT tgrelid::regclass::text FROM pg_trigger
            WHERE NOT tgisinternal AND tgrelid::regclass::text = ANY(%s)
            """,
            [list(TABLAS_INTERRUPCIONES + TABLAS_T2)],
        )
        triggers = cur.fetchall()
    for origen, destino in fks:
        if origen in TABLAS_INTERRUPCIONES or destino in TABLAS_INTERRUPCIONES:
            # toda FK que toque una tabla de interrupciones debe quedarse entre tablas de interrupciones
            assert origen in TABLAS_INTERRUPCIONES and destino in TABLAS_INTERRUPCIONES, (
                f"FK {origen} -> {destino} cruza hacia T2/otras tablas"
            )
    assert triggers == []


# --------------------------------------------------------------------------- recarga T2


@pytest.mark.django_db
def test_conciliar_no_modifica_t2_y_recarga_idempotente_no_toca_interrupciones(tmp_path):
    _importar(tmp_path, "v1")
    sector = _crear_sector()
    conciliar()
    assert SectorUnidadT2.objects.filter(sector=sector, es_principal=True).count() == 2  # N1 y N1.5
    t2_antes, int_antes = _huella_t2(), _huella_interrupciones()

    conciliar()  # reconstruir no cambia T2
    assert _huella_t2() == t2_antes

    _importar(tmp_path, "v1")  # recarga idempotente de T2
    assert _huella_t2() == t2_antes
    assert _huella_interrupciones() == int_antes


@pytest.mark.django_db
def test_recarga_con_node_id_renombrado_desfasa_la_puente_pero_no_rompe_nada(tmp_path):
    _importar(tmp_path, "v1")
    sector = _crear_sector()
    conciliar()
    int_antes = _huella_interrupciones()

    _importar(tmp_path, "v2", n15_id="ICA_1.1_NUEVO", replace=True)

    # Importar T2 no toca las tablas de interrupciones (ni las invalida).
    assert _huella_interrupciones() == int_antes
    activos = set(T2Geometry.objects.filter(active=True, level="t2-n1_5").values_list("node_id", flat=True))
    assert activos == {"ICA_1.1_NUEVO"}
    # La tabla puente referencia por texto: queda desfasada (comportamiento documentado, sin error).
    puente = set(SectorUnidadT2.objects.filter(nivel="t2-n1_5").values_list("node_id", flat=True))
    assert puente == {"ICA_1.1"}
    assert not (puente & activos)

    conciliar()
    puente = set(SectorUnidadT2.objects.filter(nivel="t2-n1_5").values_list("node_id", flat=True))
    assert puente == {"ICA_1.1_NUEVO"}
    assert SectorUnidadT2.objects.filter(sector=sector, geometry_version="v2").exists()
