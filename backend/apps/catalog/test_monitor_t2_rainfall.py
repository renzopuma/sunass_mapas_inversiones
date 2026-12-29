"""``monitor_t2_rainfall`` contra PostGIS: cuatro ventanas x cinco niveles, idempotencia, proveniencia y padre = hijos."""

from datetime import timedelta
from io import StringIO

import numpy as np
import pytest
from django.contrib.gis.geos import GEOSGeometry, MultiPolygon
from django.core.management import CommandError, call_command
from shapely.geometry import box

from apps.catalog.models import SourceAsset, T2Node, T2Version, TerritorialRainfallDaily
from apps.catalog.rainfall_monitor import INDEX_CODE, anchor_for
from apps.catalog.rainfall_zonal import LEVEL_ORDER, verify_rows
from apps.catalog.test_rainfall_monitor import OBS

VERSION = "t2-forma-test"


def _geos(geom):
    return MultiPolygon(GEOSGeometry(geom.wkt, srid=4326), srid=4326)


@pytest.fixture
def arbol(db):
    T2Version.objects.create(id=VERSION, zip_sha256="0" * 64)
    union = box(0, 0, 4, 2)
    spec = [("macro", "M", None, union), ("region", "R", "M", union), ("n1", "N", "R", union),
            ("n1_5", "P1", "N", box(0, 0, 2, 2)), ("n1_5", "P2", "N", box(2, 0, 4, 2))]
    spec += [("n2", k, p, box(x, 0, x + 1, 2)) for k, p, x in (("a", "P1", 0), ("b", "P1", 1), ("c", "P2", 2), ("d", "P2", 3))]
    T2Node.objects.bulk_create([
        T2Node(version_id=VERSION, id=i, nivel=n, padre_id=p, prof_origen=0, geom_original=_geos(g), geom=_geos(g),
               propiedades={"pob": 100})
        for n, i, p, g in spec])


@pytest.fixture
def pila(tmp_path):
    rng = np.random.default_rng(3)
    dates = []
    for y in range(2018, 2026):
        a = anchor_for(y, OBS)
        dates += [a + timedelta(days=k) for k in range(-36, 8)]
    dates += [OBS - timedelta(days=k) for k in range(0, 30)]
    dates = sorted(set(dates))
    data = rng.gamma(2.0, 1.0, size=(len(dates), 4, 4)).astype("float32")
    for t, d in enumerate(dates):
        if d.year == 2026:
            data[t][:, 2:] *= 6.0  # lluvia 6x en el este el año observado
    path = tmp_path / "pila.npz"
    np.savez_compressed(
        path, data=data, dates=np.array([d.isoformat() for d in dates]),
        kind=np.array(["final" if d.year < 2026 else "prelim" for d in dates]), urls=np.array(["http://x/" + d.isoformat() for d in dates]),
        transform=np.array([1.0, 0.0, 0.0, 0.0, -1.0, 4.0]), observed=np.array(OBS.isoformat()),
        product=np.array("CHIRPS-v3.0-daily-sat"), sha256_data=np.array("ab" * 32))
    return path


def _run(pila, *extra):
    out = StringIO()
    call_command("monitor_t2_rainfall", "--version", VERSION, "--stack", str(pila), *extra, stdout=out, stderr=StringIO())
    return out.getvalue()


def test_carga_cuatro_ventanas_cinco_niveles_con_proveniencia(arbol, pila):
    out = _run(pila)
    assert "Verificación padre = hijos: OK" in out
    qs = TerritorialRainfallDaily.objects.filter(geometry_version=VERSION)
    assert qs.count() == 4 * (4 + 2 + 1 + 1 + 1)  # 9 nodos x 4 ventanas
    assert set(qs.values_list("index_code", flat=True)) == set(INDEX_CODE.values())
    asset = SourceAsset.objects.get(source="CHIRPS_V3_UCSB_CHC")
    assert asset.license.startswith("CC BY 4.0") and asset.metadata["kinds"]["prelim"] > 0
    assert set(qs.values_list("source_asset_id", flat=True)) == {asset.pk}
    assert not qs.filter(mixed_product=True).exists()  # mismo producto en observado e histórico
    assert set(qs.values_list("baseline_product", flat=True)) == {"CHIRPS-v3.0-daily-sat"}
    este = TerritorialRainfallDaily.objects.get(level="t2-n2", node_id="c", index_code="rainfall_acc15d")
    oeste = TerritorialRainfallDaily.objects.get(level="t2-n2", node_id="a", index_code="rainfall_acc15d")
    assert este.zscore > 2.0 and este.classification in {"lluvia_extrema", "lluvia_intensa"}
    assert este.anomaly_pct > 200 and este.percentile > 95
    assert oeste.classification not in {"lluvia_extrema"}  # no se contagia al oeste
    assert este.baseline_window_days == 7 and este.baseline_statistic == "mean"


def test_padre_es_media_ponderada_de_hijos_releyendo_la_base(arbol, pila):
    _run(pila)
    for index in INDEX_CODE.values():
        by_level = {n: [] for n in LEVEL_ORDER}
        for r in TerritorialRainfallDaily.objects.filter(index_code=index).values(
                "level", "node_id", "parent_node_id", "area_km2", "valid_area_pct", "value_mm", "baseline", "quality"):
            by_level[r["level"].removeprefix("t2-")].append(r)
        assert verify_rows(by_level) == []
    macro = TerritorialRainfallDaily.objects.get(level="t2-macro", index_code="rainfall_acc07d")
    hijos = TerritorialRainfallDaily.objects.filter(level="t2-n2", index_code="rainfall_acc07d")
    assert macro.value_mm == pytest.approx(np.mean([h.value_mm for h in hijos]), rel=1e-6)


def test_es_idempotente(arbol, pila):
    _run(pila)
    n = TerritorialRainfallDaily.objects.count()
    _run(pila)
    assert TerritorialRainfallDaily.objects.count() == n
    assert SourceAsset.objects.filter(source="CHIRPS_V3_UCSB_CHC").count() == 1


def test_dry_run_no_escribe(arbol, pila):
    out = _run(pila, "--dry-run")
    assert "Simulación" in out and not TerritorialRainfallDaily.objects.exists() and not SourceAsset.objects.exists()


def test_rechaza_version_inexistente_y_ventanas_invalidas(arbol, pila):
    with pytest.raises(CommandError):
        call_command("monitor_t2_rainfall", "--version", "no-existe", "--stack", str(pila), stdout=StringIO())
    with pytest.raises(CommandError):
        _run(pila, "--windows", "3")
