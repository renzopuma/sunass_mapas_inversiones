"""``assign_t2_rainfall`` contra PostGIS: asignación a N2 FORMA, agregación y verificación padre = hijos."""

from datetime import date
from io import StringIO

import numpy as np
import pytest
import rasterio
from django.contrib.gis.geos import GEOSGeometry, MultiPolygon
from django.core.management import CommandError, call_command
from rasterio.transform import from_origin
from shapely.geometry import box

from apps.catalog.management.commands.assign_t2_rainfall import verify_stored
from apps.catalog.models import T2Node, T2Version, TerritorialRainfallDaily

VERSION = "t2-forma-test"
TRANSFORM = from_origin(0, 4, 1, 1)
PRODUCT = dict(product="PISCO-SENAMHI", product_version="v3.0")


def _geos(geom):
    return MultiPolygon(GEOSGeometry(geom.wkt, srid=4326), srid=4326) if geom.geom_type == "Polygon" else GEOSGeometry(geom.wkt, srid=4326)


def _tif(path, bands):
    with rasterio.open(path, "w", driver="GTiff", height=4, width=4, count=len(bands), dtype="float32",
                       crs="EPSG:4326", transform=TRANSFORM, nodata=-9999.0) as dst:
        for i, b in enumerate(bands, 1):
            dst.write(np.asarray(b, dtype="float32").reshape(4, 4), i)


@pytest.fixture
def arbol(db):
    T2Version.objects.create(id=VERSION, zip_sha256="0" * 64)
    union = box(0, 0, 4, 2)
    spec = [
        ("macro", "M", None, union),
        ("region", "R", "M", union),
        ("n1", "N", "R", union),
        ("n1_5", "P1", "N", box(0, 0, 2, 2)),
        ("n1_5", "P2", "N", box(2, 0, 4, 2)),
    ] + [("n2", k, p, box(x, 0, x + 1, 2)) for k, p, x in (("a", "P1", 0), ("b", "P1", 1), ("c", "P2", 2), ("d", "P2", 3))]
    T2Node.objects.bulk_create([
        T2Node(version_id=VERSION, id=i, nivel=n, padre_id=p, prof_origen=0, geom_original=_geos(g), geom=_geos(g))
        for n, i, p, g in spec])


def _run(tmp_path, *extra, daily=None, **kw):
    d = tmp_path / "diario.tif"
    _tif(d, [daily if daily is not None else np.arange(16) + 1.0])
    h = tmp_path / "hist.tif"
    # tres días del año 2024, a +/-7 días del 2025-03-10: valores 2, 4 y 6 en todo el raster
    _tif(h, [np.full(16, 2.0), np.full(16, 4.0), np.full(16, 6.0)])
    out = StringIO()
    call_command("assign_t2_rainfall", "--version", VERSION, "--daily-raster", str(d), "--observed-date", "2025-03-10",
                 "--historical-raster", str(h), "--historical-start-date", "2024-03-09",
                 "--product", PRODUCT["product"], "--product-version", PRODUCT["product_version"], *extra,
                 stdout=out, stderr=StringIO(), **kw)
    return out.getvalue()


def _rows(level):
    return {r.node_id: r for r in TerritorialRainfallDaily.objects.filter(level=level)}


def test_carga_los_seis_niveles_incluyendo_nacional(arbol, tmp_path):
    out = _run(tmp_path)
    assert "Verificación padre = hijos: OK" in out
    counts = {lvl: TerritorialRainfallDaily.objects.filter(level=lvl).count()
              for lvl in ("t2-n2", "t2-n1_5", "t2-n1", "t2-region", "t2-macro", "t2-nacional")}
    assert counts == {"t2-n2": 4, "t2-n1_5": 2, "t2-n1": 1, "t2-region": 1, "t2-macro": 1, "t2-nacional": 1}
    n2 = _rows("t2-n2")
    # franja a = x[0,1], y[0,2] -> celdas (r3,c0)=13 y (r2,c0)=9 con igual area -> 11
    assert n2["a"].value_mm == pytest.approx(11.0, rel=1e-3)
    assert n2["a"].baseline == pytest.approx(4.0)  # mediana de 2, 4, 6
    assert n2["a"].anomaly_pct == pytest.approx(100 * (n2["a"].value_mm - 4.0) / 4.0)
    macro = TerritorialRainfallDaily.objects.get(level="t2-macro")
    assert macro.parent_node_id is None and macro.value_mm == pytest.approx(
        np.mean([n2[k].value_mm for k in "abcd"]), rel=1e-3)
    nacional = TerritorialRainfallDaily.objects.get(level="t2-nacional")
    assert nacional.node_id == "PERU" and nacional.parent_node_id is None
    assert nacional.value_mm == pytest.approx(macro.value_mm, rel=1e-6)
    assert macro.geometry_version == VERSION and macro.baseline_start == date(2024, 3, 9) and macro.baseline_window_days == 7
    assert verify_stored(VERSION, date(2025, 3, 10), PRODUCT["product"], PRODUCT["product_version"],
                         "T2_FORMA_AREA_WEIGHTED") == []


def test_recarga_es_idempotente_y_actualiza(arbol, tmp_path):
    _run(tmp_path)
    total = TerritorialRainfallDaily.objects.count()
    _run(tmp_path, daily=np.full(16, 3.0))
    assert TerritorialRainfallDaily.objects.count() == total == 10
    assert TerritorialRainfallDaily.objects.get(level="t2-macro").value_mm == pytest.approx(3.0)
    assert TerritorialRainfallDaily.objects.get(level="t2-nacional").value_mm == pytest.approx(3.0)


def test_cero_es_medida_y_sin_dato_no_es_cero(arbol, tmp_path):
    daily = np.arange(16) + 1.0
    daily[[0, 4, 8, 12]] = 0.0  # columna 0 = franja a: cero medido
    daily[[3, 7, 11, 15]] = -9999.0  # columna 3 = franja d: nodata
    _run(tmp_path, daily=daily)
    n2 = _rows("t2-n2")
    assert n2["a"].value_mm == 0.0 and n2["a"].missing_reason == "" and n2["a"].anomaly_pct == -100.0
    assert n2["d"].value_mm is None and n2["d"].missing_reason == "FUERA_DE_COBERTURA"
    # el padre P2 sale solo de c (d no aporta) y su cobertura es 50 %
    p2 = _rows("t2-n1_5")["P2"]
    assert p2.value_mm == pytest.approx(n2["c"].value_mm) and p2.valid_area_pct == pytest.approx(50.0, rel=1e-6)


def test_dry_run_no_escribe_y_version_inexistente_falla(arbol, tmp_path):
    out = _run(tmp_path, "--dry-run")
    assert "Simulación" in out and TerritorialRainfallDaily.objects.count() == 0
    d = tmp_path / "d.tif"
    _tif(d, [np.ones(16)])
    with pytest.raises(CommandError, match="No existe la versión"):
        call_command("assign_t2_rainfall", "--version", "no-existe", "--daily-raster", str(d),
                     "--observed-date", "2025-03-10", "--product", "PISCO-SENAMHI", "--product-version", "v3.0")


def test_producto_mixto_retiene_la_variacion_porcentual(arbol, tmp_path):
    _run(tmp_path, "--baseline-product", "SENAMHI-WCS-monitoreo-precipitacion")
    macro = TerritorialRainfallDaily.objects.get(level="t2-macro")
    assert macro.mixed_product and macro.anomaly_pct is None and macro.quality == "MIXED_PRODUCT_NO_CALIBRATION"
    assert macro.value_mm is not None and macro.baseline is not None
