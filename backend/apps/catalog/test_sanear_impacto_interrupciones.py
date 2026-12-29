"""Comando ``sanear_impacto_interrupciones``: aditivo, idempotente, reversible y sin tocar crudo ni T2."""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from io import StringIO

import pytest
from django.core.management import call_command

from apps.catalog.models import (
    InterrupcionImpactoSaneado,
    InterrupcionSector,
    InterrupcionServicio,
    T2Geometry,
    TerritorialRainfallDaily,
)

UTC = timezone.utc
AHORA = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)
EPS = "EPS PRUEBA S.A."


def crear(oid, *, sector, conexiones=800, dur_h=5.0, situacion="SERVICIO RESTABLECIDO", dias_atras=20.0,
          tipo="IMPREVISTA", codigo="", fin=None):
    inicio = AHORA - timedelta(days=dias_atras)
    abierta = situacion == "SERVICIO INTERRUMPIDO"
    fin = fin or inicio + timedelta(hours=dur_h)
    dur = (min(AHORA, fin) - inicio).total_seconds() / 3600
    if dur < 0:  # inicio futuro: el importador deja la duración nula
        dur = None
    return InterrupcionServicio.objects.create(
        objectid=oid, globalid=f"G{oid}", eps_normalizada=EPS, tipo=tipo, situacion=situacion,
        categoria_motivo="OTROS", fecha_inicio=inicio, fecha_fin_estimada=fin, conexiones_afectadas=conexiones,
        duracion_horas=dur, duracion_abierta=abierta, sector=sector, codigo=codigo, downloaded_at=AHORA,
        impacto_conexiones_hora=None if conexiones is None or dur is None else conexiones * dur,
    )


@pytest.fixture
def mundo(db):
    s_ok = InterrupcionSector.objects.create(eps_normalizada=EPS, clave_sector="COD:A", geometria_estado="ok")
    s_nc = InterrupcionSector.objects.create(eps_normalizada=EPS, clave_sector="COD:B", geometria_estado="no_confiable")
    for i in range(120):  # historia normal de la EPS (>= 100 eventos para el P99 propio)
        crear(1000 + i, sector=InterrupcionSector.objects.create(eps_normalizada=EPS, clave_sector=f"COD:S{i}"),
              conexiones=500 + (i % 11) * 50, dur_h=2 + i % 9, dias_atras=20 + i % 40)
    crear(1, sector=s_ok, conexiones=1_260_000, dur_h=7)  # atípico alto
    crear(2, sector=s_ok, conexiones=None, dur_h=3, dias_atras=3)  # conexiones nulas
    crear(3, sector=s_ok, conexiones=900, situacion="SERVICIO INTERRUMPIDO", dias_atras=120, dur_h=8)  # antiguo
    crear(4, sector=s_ok, conexiones=900, situacion="SERVICIO INTERRUMPIDO", dias_atras=0.4,
          fin=AHORA + timedelta(hours=5))  # vigente
    crear(5, sector=s_ok, conexiones=900, tipo="PROGRAMADA", situacion="SERVICIO INTERRUMPIDO", dias_atras=-9, dur_h=6)
    crear(6, sector=s_nc, conexiones=700, dur_h=4, dias_atras=7)  # sector no confiable
    crear(7, sector=s_ok, conexiones=600, dur_h=4, dias_atras=9)
    crear(8, sector=s_ok, conexiones=600, dur_h=4, dias_atras=9)  # duplicado de 7 (mismo sector+inicio+fin)
    return s_ok


def _crudo():
    h = hashlib.md5()
    for r in InterrupcionServicio.objects.order_by("objectid").values_list(
        "objectid", "conexiones_afectadas", "duracion_horas", "impacto_conexiones_hora", "horas_reportadas",
        "fecha_inicio", "fecha_fin_estimada", "calidad_flags", "situacion", "updated_at",
    ):
        h.update(repr(r).encode())
    return InterrupcionServicio.objects.count(), h.hexdigest()


def _t2():
    return T2Geometry.objects.count(), TerritorialRainfallDaily.objects.count()


def _derivado():
    h = hashlib.md5()
    for r in InterrupcionImpactoSaneado.objects.order_by("evento_id").values():
        r.pop("calculado_at")
        h.update(repr(sorted(r.items())).encode())
    return h.hexdigest()


def correr(*args):
    out = StringIO()
    call_command("sanear_impacto_interrupciones", "--ahora", AHORA.isoformat(), "--referencia-eps", "ninguna",
                 "--json", *args, stdout=out)
    return json.loads(out.getvalue())


def fila(oid):
    return InterrupcionImpactoSaneado.objects.get(evento__objectid=oid)


def test_casos_principales_en_base(mundo):
    r = correr()
    assert r["eventos"] == InterrupcionImpactoSaneado.objects.count() == InterrupcionServicio.objects.count()
    a = fila(1)
    assert (a.calidad_conexiones, a.calidad_impacto, a.conexiones_saneadas) == ("atipica_alta", "excluido_atipico", None)
    assert a.conexiones_acotadas == pytest.approx(a.tope_conexiones) and a.impacto_acotado_conexiones_hora > 0
    assert fila(2).calidad_impacto == "parcial_sin_conexiones"
    assert (fila(3).vigencia, fila(3).calidad_impacto) == ("abierto_antiguo", "completo")
    assert fila(3).duracion_saneada_h == pytest.approx(8.0)
    assert fila(4).vigencia == "activo_vigente"
    assert (fila(5).vigencia, fila(5).calidad_impacto) == ("programado_futuro", "parcial_sin_duracion")
    assert fila(6).calidad_impacto == "excluido_geo_no_confiable" and fila(6).apto_ranking_eps
    assert not fila(6).apto_ranking_espacial
    assert (fila(7).calidad_impacto, fila(8).calidad_impacto) == ("completo", "duplicado")
    assert fila(8).duplicado_de == 7 and fila(8).impacto_saneado_conexiones_hora is None
    # sensibilidad persistida: con k=5 el atípico de 1,26 M sigue siendo atípico
    assert fila(1).calidad_conexiones_sens == "atipica_alta"


def test_crudo_y_t2_no_cambian_conteos_ni_md5(mundo):
    antes, t2 = _crudo(), _t2()
    correr()
    correr()
    correr("--dry-run")
    assert _crudo() == antes and _t2() == t2


def test_idempotente_y_determinista_misma_huella_y_mismas_filas(mundo):
    r1 = correr()
    d1, n1 = _derivado(), InterrupcionImpactoSaneado.objects.count()
    ids1 = list(InterrupcionImpactoSaneado.objects.order_by("evento_id").values_list("id", flat=True))
    r2 = correr()
    assert r1["huella_md5"] == r2["huella_md5"]
    assert _derivado() == d1 and InterrupcionImpactoSaneado.objects.count() == n1
    assert list(InterrupcionImpactoSaneado.objects.order_by("evento_id").values_list("id", flat=True)) == ids1


def test_dry_run_no_escribe(mundo):
    r = correr("--dry-run")
    assert r["dry_run"] is True and InterrupcionImpactoSaneado.objects.count() == 0


def test_limpiar_revierte_sin_tocar_crudo(mundo):
    antes = _crudo()
    correr()
    assert InterrupcionImpactoSaneado.objects.exists()
    out = StringIO()
    call_command("sanear_impacto_interrupciones", "--limpiar", stdout=out)
    assert InterrupcionImpactoSaneado.objects.count() == 0 and _crudo() == antes


def test_recalcular_con_otro_umbral_actualiza_en_sitio(mundo):
    correr("--umbral-atipico", "3")
    assert fila(1).calidad_conexiones == "atipica_alta"
    crear(9, sector=mundo, conexiones=2_300, dur_h=2)
    correr("--umbral-atipico", "3")
    assert fila(9).calidad_conexiones == "ok"
    correr("--umbral-atipico", "0.5")
    assert fila(9).calidad_conexiones == "atipica_alta"
    assert fila(9).params["umbral_atipico"] == 0.5


def test_resumen_totales_crudo_vs_saneado(mundo):
    r = correr()
    assert r["conexiones_hora_saneado_total"] < r["conexiones_hora_crudo_total"]
    assert r["por_calidad_impacto"]["duplicado"] == 1
    assert r["conexiones_hora_saneado_ranking_espacial"] <= r["conexiones_hora_saneado_total"]


def test_referencia_eps_json_acota_por_viviendas(mundo, tmp_path):
    ref = tmp_path / "ref.json"
    ref.write_text(json.dumps({"eps": {EPS: {"viviendas": 1000, "n_distritos": 1, "hogares": 900}}}))
    out = StringIO()
    call_command("sanear_impacto_interrupciones", "--ahora", AHORA.isoformat(), "--referencia-eps", str(ref),
                 "--json", stdout=out)
    assert fila(7).calidad_conexiones == "ok"  # 600 <= 1,10 x 1000
    crear(10, sector=mundo, conexiones=1_200, dur_h=2)
    call_command("sanear_impacto_interrupciones", "--ahora", AHORA.isoformat(), "--referencia-eps", str(ref),
                 stdout=StringIO())
    assert fila(10).calidad_conexiones == "atipica_alta"  # 1 200 > 1,10 x 1 000
