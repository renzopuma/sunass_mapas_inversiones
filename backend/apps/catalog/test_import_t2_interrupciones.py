"""Comando import_t2_interrupciones con HTTP simulado (sin red real). Requiere PostGIS."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from io import StringIO
from unittest.mock import patch

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.catalog.interrupciones_client import OUT_FIELDS, PII_FIELDS_NEVER_REQUESTED, ArcGISClient
from apps.catalog.models import InterrupcionCarga, InterrupcionSector, InterrupcionServicio

UTC = timezone.utc
CMD = "apps.catalog.management.commands.import_t2_interrupciones.make_client"
LOADER_NOW = "apps.catalog.interrupciones_loader.timezone.now"
NOW = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)


def ms(dt):
    return int(dt.timestamp() * 1000)


def attrs(oid, **over):
    inicio = datetime(2025, 3, 1, 8, tzinfo=UTC) + timedelta(days=oid)
    base = {
        "objectid": oid, "globalid": "{%08d-0000-0000-0000-000000000000}" % oid, "c_digo": None, "ods": None,
        "departamento": "AREQUIPA", "provincia": "AREQUIPA", "distrito": "CERCADO", "localidad": "AREQUIPA",
        "eps": "SEDAPAR  S.A.", "cod_sector": "03017SEC01", "sector": "Sector 01",
        "n_de_conexiones_afectadas": 10, "tipo_de_interrupci_n": "IMPREVISTA",
        "servicio_afectado": "AGUA POTABLE", "motivo_de_interrupci_n": "ROTURA DE TUBERÍA",
        "detalle_de_motivo": "x", "clasificacion": "ROTURA DE TUBERÍAS",
        "fecha_de_inicio": ms(inicio), "fecha_estimada_de_restablecimie": ms(inicio + timedelta(hours=4)),
        "fecha_de_registro": ms(inicio), "tiempo_de_interrupci_n": 4, "situacion": "SERVICIO RESTABLECIDO",
        "estado": None, "fuente": "SISTEMA DE INTERRUPCIONES", "verificado": "SI",
        "created_date": ms(NOW - timedelta(days=30)), "last_edited_date": ms(NOW - timedelta(days=30)),
    }
    base.update(over)
    return base


def square(x, y, s=0.01):
    return {"type": "Polygon", "coordinates": [[[x, y], [x + s, y], [x + s, y + s], [x, y + s], [x, y]]]}


class FakeResponse:
    def __init__(self, payload, status=200):
        self._p, self.status_code = payload, status
        self.content = json.dumps(payload).encode()

    def json(self):
        return self._p


class FakeSession:
    """Simula FeatureServer/0/query.  Registra cada llamada."""

    def __init__(self, rows, geoms=None, fail_first=0, always_fail=False):
        self.rows = {r["objectid"]: r for r in rows}
        self.geoms = geoms or {}
        self.calls = []
        self.headers = {}
        self.fail_first, self.always_fail = fail_first, always_fail

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params)))
        if self.always_fail or self.fail_first > 0:
            self.fail_first -= 1
            raise requests.ConnectionError("boom")
        assert url.endswith("/query")
        if "objectIds" in params:
            ids = [int(i) for i in params["objectIds"].split(",")]
            feats = [
                {"type": "Feature", "properties": {"objectid": i}, "geometry": self.geoms.get(i)}
                for i in ids if i in self.rows
            ]
            return FakeResponse({"type": "FeatureCollection", "features": feats})
        where = params["where"]
        rows = sorted(self.rows.values(), key=lambda r: r["objectid"])
        m = re.search(r"objectid > (\d+)", where)
        if m:
            rows = [r for r in rows if r["objectid"] > int(m.group(1))]
        m = re.search(r"last_edited_date >= timestamp '([^']+)'", where)
        if m:
            t = ms(datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC))
            rows = [r for r in rows if r["last_edited_date"] >= t]
        rows = rows[: int(params["resultRecordCount"])]
        return FakeResponse({"features": [{"attributes": dict(r)} for r in rows]})


def run(session, *args, **kw):
    out = StringIO()
    client = ArcGISClient("https://fake.example/FeatureServer/0", session=session, sleep=lambda s: None, retries=2)
    with patch(CMD, return_value=client), patch(LOADER_NOW, return_value=kw.pop("now", NOW)):
        call_command("import_t2_interrupciones", *args, "--json", stdout=out, stderr=StringIO(), **kw)
    return json.loads(out.getvalue())


def dataset():
    rows = [
        attrs(1, cod_sector="A1", sector="S A"),
        attrs(2, cod_sector="A1", sector="S A"),  # mismo sector, evento más reciente
        attrs(3, eps="SEDACUSCO", cod_sector=None, sector="Sector  Cusco"),
        attrs(4, eps="OTRO PRESTADOR"),
        attrs(5, fecha_de_inicio=1022929200000, fecha_estimada_de_restablecimie=1022929200000 + 3600000),  # 2002
        attrs(6, situacion="SERVICIO INTERRUMPIDO", n_de_conexiones_afectadas=None, cod_sector="B1", sector="S B",
              fecha_de_inicio=ms(NOW - timedelta(hours=2)),
              fecha_estimada_de_restablecimie=ms(NOW + timedelta(hours=10)), tiempo_de_interrupci_n=12),
    ]
    geoms = {1: square(-71.0, -16.0), 2: square(-71.5, -16.5), 3: square(-72.0, -13.5), 6: square(-70.0, -15.0)}
    return rows, geoms


@pytest.mark.django_db
def test_import_completo_normaliza_descarta_y_deduplica_geometria():
    rows, geoms = dataset()
    session = FakeSession(rows, geoms)
    s = run(session)
    assert s["leidas"] == 6 and s["insertadas"] == 5 and s["actualizadas"] == 0
    assert s["descartadas"] == {"inicio_antes_de_desde": 1} and s["descartadas_total"] == 1
    assert not InterrupcionServicio.objects.filter(objectid=5).exists()
    assert InterrupcionServicio.objects.count() == 5
    # EPS inválida marcada, no descartada, sin sector
    inv = InterrupcionServicio.objects.get(objectid=4)
    assert inv.eps_normalizada is None and "eps_invalida" in inv.calidad_flags and inv.sector is None
    # normalización
    assert InterrupcionServicio.objects.get(objectid=3).eps_normalizada == "EPS SEDACUSCO S.A."
    # sectores: A1 (2 eventos) + NOM:SECTOR CUSCO + B1 (+ el evento 4 no crea sector)
    assert InterrupcionSector.objects.count() == 3
    sec = InterrupcionSector.objects.get(clave_sector="COD:A1")
    assert sec.eventos.count() == 2
    assert sec.geometry_objectid == 2  # geometría del evento más reciente
    assert sec.geometry.srid == 4326 and sec.geometry.geom_type == "MultiPolygon" and not sec.geometry.empty
    assert s["sectores_geometria_descargada"] == 3
    # geometría pedida una sola vez por sector: 3 ids (no 5 eventos) en una consulta
    geo_calls = [p for _, p in session.calls if "objectIds" in p]
    assert len(geo_calls) == 1 and sorted(geo_calls[0]["objectIds"].split(",")) == ["2", "3", "6"]
    assert s["eps_cubiertas_por_anio"] == {"2025": 2, "2026": 1}
    assert s["max_fecha_inicio"].startswith("2026-11-09")
    carga = InterrupcionCarga.objects.get()
    assert carga.status == "OK" and carga.summary["insertadas"] == 5


@pytest.mark.django_db
def test_evento_abierto_y_cerrado_derivados():
    rows, geoms = dataset()
    run(FakeSession(rows, geoms))
    cerrado = InterrupcionServicio.objects.get(objectid=1)
    assert cerrado.duracion_horas == 4.0 and cerrado.impacto_conexiones_hora == 40.0
    abierto = InterrupcionServicio.objects.get(objectid=6)
    assert abierto.duracion_abierta and abierto.duracion_horas == 2.0
    assert abierto.impacto_conexiones_hora is None and "conexiones_nulas" in abierto.calidad_flags


@pytest.mark.django_db
def test_idempotente_segunda_corrida_no_duplica_ni_reescribe_cerrados():
    rows, geoms = dataset()
    session = FakeSession(rows, geoms)
    run(session)
    antes = list(InterrupcionServicio.objects.order_by("objectid").values_list("objectid", "globalid", "updated_at"))
    s2 = run(session)
    assert s2["insertadas"] == 0
    assert InterrupcionServicio.objects.count() == 5 and InterrupcionSector.objects.count() == 3
    assert s2["sin_cambios"] == 4 and s2["actualizadas"] == 1  # solo el abierto se recalcula
    assert s2["sectores_geometria_descargada"] == 0  # no se vuelve a bajar geometría
    cerrados_despues = list(InterrupcionServicio.objects.exclude(objectid=6).order_by("objectid").values_list("objectid", "globalid", "updated_at"))
    assert cerrados_despues == [a for a in antes if a[0] != 6]


@pytest.mark.django_db
def test_upsert_actualiza_cuando_la_fuente_edita_un_registro():
    rows, geoms = dataset()
    session = FakeSession(rows, geoms)
    run(session)
    session.rows[1] = attrs(1, cod_sector="A1", sector="S A", n_de_conexiones_afectadas=50,
                            last_edited_date=ms(NOW - timedelta(days=1)))
    s = run(session)
    assert s["actualizadas"] >= 1 and s["insertadas"] == 0
    ev = InterrupcionServicio.objects.get(objectid=1)
    assert ev.conexiones_afectadas == 50 and ev.impacto_conexiones_hora == 200.0


@pytest.mark.django_db
def test_incremental_solo_pide_lo_editado_desde_el_maximo_cargado():
    rows, geoms = dataset()
    session = FakeSession(rows, geoms)
    run(session)
    session.rows[7] = attrs(7, cod_sector="A1", sector="S A", last_edited_date=ms(NOW - timedelta(hours=1)))
    session.geoms[7] = square(-71.9, -16.9)
    session.calls.clear()
    s = run(session, "--incremental")
    assert s["insertadas"] == 1
    where = [p["where"] for _, p in session.calls if "where" in p][0]
    assert "last_edited_date >= timestamp" in where
    # el sector A1 tiene un evento nuevo más reciente -> se refresca su geometría
    assert InterrupcionSector.objects.get(clave_sector="COD:A1").geometry_objectid == 7


@pytest.mark.django_db
def test_dry_run_no_escribe_nada():
    rows, geoms = dataset()
    session = FakeSession(rows, geoms)
    s = run(session, "--dry-run")
    assert s["dry_run"] and s["leidas"] == 6 and s["insertadas"] == 5
    assert not InterrupcionServicio.objects.exists() and not InterrupcionSector.objects.exists()
    assert not InterrupcionCarga.objects.exists()
    assert not [1 for _, p in session.calls if "objectIds" in p]  # ni geometría


@pytest.mark.django_db
def test_paginacion_por_batch_size_y_reanudacion_desde_objectid():
    rows, geoms = dataset()
    session = FakeSession(rows, geoms)
    s = run(session, "--batch-size", "2", "--no-geometry")
    assert s["paginas"] == 3 and s["leidas"] == 6
    InterrupcionServicio.objects.all().delete()
    s = run(FakeSession(rows, geoms), "--desde-objectid", "3", "--no-geometry")
    assert s["leidas"] == 3  # objectids 4,5,6
    assert set(InterrupcionServicio.objects.values_list("objectid", flat=True)) == {4, 6}


@pytest.mark.django_db
def test_desde_y_hasta_filtran_por_fecha_de_inicio():
    rows, geoms = dataset()
    s = run(FakeSession(rows, geoms), "--desde", "2025-03-03", "--hasta", "2025-03-04", "--no-geometry")
    # inicio = 2025-03-01 08:00 + oid dias -> oid 2 (03-03) y 3 (03-04)
    assert set(InterrupcionServicio.objects.values_list("objectid", flat=True)) == {2, 3}
    assert s["descartadas"]["inicio_antes_de_desde"] >= 1 and s["descartadas"]["inicio_despues_de_hasta"] >= 1


@pytest.mark.django_db
def test_eventos_abiertos_se_recalculan_con_el_paso_del_tiempo():
    rows, geoms = dataset()
    session = FakeSession(rows, geoms)
    run(session, "--no-geometry")
    assert InterrupcionServicio.objects.get(objectid=6).duracion_horas == 2.0
    s = run(session, "--incremental", "--no-geometry", now=NOW + timedelta(hours=3))
    ev = InterrupcionServicio.objects.get(objectid=6)
    assert ev.duracion_horas == 5.0
    assert s["abiertos_recalculados"] + s["actualizadas"] >= 1


@pytest.mark.django_db
def test_reintentos_de_red_y_fallo_definitivo():
    rows, geoms = dataset()
    session = FakeSession(rows, geoms, fail_first=2)
    s = run(session, "--no-geometry")
    assert s["leidas"] == 6 and len(session.calls) >= 3
    with pytest.raises(CommandError, match="Fallo de red"):
        run(FakeSession(rows, geoms, always_fail=True), "--no-geometry")
    assert InterrupcionCarga.objects.filter(status="FAILED").exists()


@pytest.mark.django_db
def test_seguridad_solo_get_query_y_outfields_explicitos_sin_pii():
    rows, geoms = dataset()
    session = FakeSession(rows, geoms)
    run(session)
    assert session.calls
    for url, params in session.calls:
        assert url.endswith("/FeatureServer/0/query")
        assert "applyEdits" not in url and "addFeatures" not in url and "updateFeatures" not in url
        fields = params.get("outFields", "")
        assert fields != "*" and "*" not in fields
        for banned in PII_FIELDS_NEVER_REQUESTED:
            assert banned not in fields
    assert "*" not in OUT_FIELDS
    assert all(f not in OUT_FIELDS for f in PII_FIELDS_NEVER_REQUESTED)
    assert not hasattr(FakeSession, "post")


def test_opciones_invalidas():
    with pytest.raises(CommandError):
        call_command("import_t2_interrupciones", "--desde", "2024-13-01")
    with pytest.raises(CommandError):
        call_command("import_t2_interrupciones", "--batch-size", "5000")
    with pytest.raises(CommandError):
        call_command("import_t2_interrupciones", "--desde", "2025-01-01", "--hasta", "2024-01-01")
