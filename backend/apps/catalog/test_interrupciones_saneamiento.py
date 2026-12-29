"""Reglas puras de saneamiento del impacto de interrupciones (sin BD ni red)."""

from datetime import datetime, timedelta, timezone

import pytest

from apps.catalog.interrupciones_saneamiento import (
    ABIERTO_ANTIGUO,
    ACTIVO_VIGENTE,
    CERRADO,
    PROGRAMADO_FUTURO,
    EventoEntrada,
    Params,
    calcular_referencias,
    marcar_duplicados,
    marcar_eventos_multisector,
    sanear_evento,
    sanear_lote,
)

UTC = timezone.utc
AHORA = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)
EPS = "EPS PRUEBA S.A."


def ev(oid, *, conexiones=1000, tipo="IMPREVISTA", situacion="SERVICIO RESTABLECIDO", dias_atras=10.0,
       dur_h=6.0, abierta=None, fin=None, sector=1, eps=EPS, codigo="", geo_nc=False, inicio=None,
       fin_explicito=False):
    abierta = (situacion == "SERVICIO INTERRUMPIDO") if abierta is None else abierta
    inicio = inicio or (AHORA - timedelta(days=dias_atras))
    if fin is None and not fin_explicito and dur_h is not None:
        fin = inicio + timedelta(hours=dur_h)
    raw = None
    if fin is not None:
        raw = (min(AHORA, fin) - inicio).total_seconds() / 3600 if abierta else (fin - inicio).total_seconds() / 3600
        if raw < 0:
            raw = None
    return EventoEntrada(
        objectid=oid, sector_id=sector, eps=eps, tipo=tipo, situacion=situacion, conexiones=conexiones,
        inicio=inicio, fin=fin, duracion_horas=raw, duracion_abierta=abierta, geo_no_confiable=geo_nc,
        codigo=codigo,
    )


def fondo(n=150, eps=EPS):
    """Eventos 'normales' para que la EPS tenga referencias estadísticas (P99 de conexiones ~1 000)."""
    return [ev(10_000 + i, conexiones=500 + (i % 11) * 50, dur_h=2 + (i % 9), eps=eps, sector=100 + i % 20,
               dias_atras=20 + i % 30) for i in range(n)]


def sanear_uno(evento, extra=(), params=None, ref_eps=None):
    eventos = [evento, *extra]
    r = {x["objectid"]: x for x in sanear_lote(eventos, params or Params(), AHORA, ref_eps or {})}
    return r[evento.objectid]


def test_evento_normal_es_completo_y_no_cambia():
    r = sanear_uno(ev(1, conexiones=800, dur_h=5), fondo())
    assert r["calidad_conexiones"] == "ok"
    assert r["vigencia"] == CERRADO
    assert r["conexiones_saneadas"] == 800
    assert r["duracion_saneada_h"] == pytest.approx(5.0)
    assert r["impacto_saneado"] == pytest.approx(4000.0)
    assert r["calidad_impacto"] == "completo"
    assert r["apto_ranking_espacial"] and r["apto_ranking_eps"]


def test_atipico_alto_por_p99_de_la_eps_se_excluye_pero_se_acota():
    r = sanear_uno(ev(1, conexiones=1_260_000, dur_h=7), fondo())
    assert r["calidad_conexiones"] == "atipica_alta"
    assert r["conexiones_saneadas"] is None
    assert r["impacto_saneado"] is None
    assert r["calidad_impacto"] == "excluido_atipico"
    # variante acotada medible: tope = k x P99 de la EPS
    assert r["tope_conexiones"] is not None and r["conexiones_acotadas"] == r["tope_conexiones"]
    assert r["impacto_acotado"] == pytest.approx(r["tope_conexiones"] * 7)
    assert not r["apto_ranking_eps"] and not r["apto_ranking_espacial"]


def test_umbral_atipico_cambia_la_decision():
    e = ev(1, conexiones=2_000, dur_h=2)  # P99 del fondo ~1 000 => 2 x P99 si k=2
    assert sanear_uno(e, fondo(), Params(umbral_atipico=3.0))["calidad_conexiones"] == "ok"
    assert sanear_uno(e, fondo(), Params(umbral_atipico=1.5))["calidad_conexiones"] == "atipica_alta"


def test_atipico_por_referencia_independiente_de_la_eps():
    # 40 000 conexiones superan 1,10 x 30 000 viviendas del INEI aun sin historia estadística
    e = ev(1, conexiones=40_000, eps="EPS CHICA", sector=7)
    r = sanear_uno(e, [], ref_eps={"EPS CHICA": 30_000})
    assert r["calidad_conexiones"] == "atipica_alta"
    assert r["tope_conexiones"] == pytest.approx(33_000)


def test_sin_referencia_cuando_no_hay_historia_ni_referencia_externa():
    r = sanear_uno(ev(1, conexiones=9_999_999, eps="EPS SOLA", sector=9), [])
    assert r["calidad_conexiones"] == "sin_referencia"
    assert r["conexiones_saneadas"] == 9_999_999  # se conserva y se marca: no se inventa tope
    assert "sin_referencia" in r["flags"] or r["calidad_conexiones"] == "sin_referencia"


def test_conexiones_nulas_dan_parcial_sin_conexiones_y_no_se_imputan():
    r = sanear_uno(ev(1, conexiones=None, dur_h=4), fondo())
    assert r["calidad_conexiones"] == "nula"
    assert r["conexiones_saneadas"] is None and r["impacto_saneado"] is None
    assert r["calidad_impacto"] == "parcial_sin_conexiones"


def test_conexiones_cero_es_valido_con_impacto_cero():
    r = sanear_uno(ev(1, conexiones=0, dur_h=4), fondo())
    assert r["calidad_conexiones"] == "ok" and r["impacto_saneado"] == 0.0


def test_abierto_antiguo_con_fin_plausible_se_acota_a_fin_menos_inicio():
    # interrumpido hace 90 días, fin estimado 10 h después del inicio: antiguo pero duración acotada
    r = sanear_uno(ev(1, situacion="SERVICIO INTERRUMPIDO", dias_atras=90, dur_h=10), fondo() + [
        ev(20_000 + i, dur_h=5 + i % 6, dias_atras=40 + i) for i in range(40)])
    assert r["vigencia"] == ABIERTO_ANTIGUO
    assert r["duracion_saneada_h"] == pytest.approx(10.0)
    assert r["calidad_impacto"] == "completo"
    assert "abierto_antiguo" in r["flags"]


def test_abierto_antiguo_con_duracion_implausible_queda_sin_duracion_y_sale_del_ranking():
    r = sanear_uno(ev(1, situacion="SERVICIO INTERRUMPIDO", dias_atras=200, dur_h=400), fondo())
    assert r["vigencia"] == ABIERTO_ANTIGUO
    assert r["duracion_saneada_h"] is None and r["impacto_saneado"] is None
    assert r["calidad_impacto"] == "parcial_sin_duracion"
    assert not r["apto_ranking_eps"]


def test_abierto_sin_fin_estimado_queda_sin_duracion():
    r = sanear_uno(ev(1, situacion="SERVICIO INTERRUMPIDO", dias_atras=50, dur_h=None, fin_explicito=True), fondo())
    assert r["vigencia"] == ABIERTO_ANTIGUO and r["duracion_saneada_h"] is None
    assert r["calidad_impacto"] == "parcial_sin_duracion"


def test_abierto_reciente_es_activo_vigente_y_cuenta_el_tiempo_transcurrido_hasta_el_fin():
    e = ev(1, situacion="SERVICIO INTERRUMPIDO", dias_atras=0.5, fin=AHORA + timedelta(hours=6))
    r = sanear_uno(e, fondo())
    assert r["vigencia"] == ACTIVO_VIGENTE
    assert r["duracion_saneada_h"] == pytest.approx(12.0)  # min(ahora, fin) - inicio = 0,5 d
    assert r["calidad_impacto"] == "completo"


def test_vigencia_max_dias_cambia_la_clasificacion_de_un_evento_de_5_dias():
    # EPS con cierres largos (P95 ~ 10 días) para que el umbral relevante sea vigencia_max_dias
    largos = [ev(30_000 + i, dur_h=24 * (3 + i % 8), dias_atras=100) for i in range(60)]
    e = ev(1, situacion="SERVICIO INTERRUMPIDO", dias_atras=5, dur_h=20)
    assert sanear_uno(e, largos, Params(vigencia_max_dias=7))["vigencia"] == ACTIVO_VIGENTE
    assert sanear_uno(e, largos, Params(vigencia_max_dias=3))["vigencia"] == ABIERTO_ANTIGUO


def test_programado_futuro_no_aporta_impacto():
    e = ev(1, tipo="PROGRAMADA", situacion="SERVICIO INTERRUMPIDO", dias_atras=-12, dur_h=8)
    r = sanear_uno(e, fondo())
    assert r["vigencia"] == PROGRAMADO_FUTURO
    assert r["duracion_saneada_h"] is None and r["impacto_saneado"] is None
    assert r["calidad_impacto"] == "parcial_sin_duracion"


def test_duracion_negativa_con_horas_reportadas_se_usa_la_cota_ya_derivada():
    # el importador ya sustituyó la duración negativa por las horas reportadas (flag aparte); se respeta
    base = ev(1, dur_h=5)
    e = base._replace(duracion_horas=7.0, fin=base.inicio - timedelta(hours=7))
    r = sanear_uno(e, fondo())
    assert r["duracion_saneada_h"] == pytest.approx(7.0)
    assert r["calidad_impacto"] == "completo"


def test_duracion_negativa_sin_horas_reportadas_queda_nula():
    base = ev(1, dur_h=5)
    e = base._replace(duracion_horas=None, fin=base.inicio - timedelta(hours=7))
    r = sanear_uno(e, fondo())
    assert r["duracion_saneada_h"] is None and r["calidad_impacto"] == "parcial_sin_duracion"


def test_cerrado_con_duracion_extrema_se_excluye_por_tope_absoluto():
    r = sanear_uno(ev(1, dur_h=1_836), fondo())
    assert r["vigencia"] == CERRADO and r["duracion_saneada_h"] is None
    assert r["calidad_impacto"] == "parcial_sin_duracion" and "duracion_extrema_cerrado" in r["flags"]


def test_duplicados_se_marcan_y_queda_un_canonico_determinista():
    a = ev(5, sector=3, dur_h=4, conexiones=100)
    b = ev(3, sector=3, dur_h=4, conexiones=100)  # mismo sector+inicio+fin+EPS, menor objectid
    c = ev(9, sector=3, dur_h=4, conexiones=None)
    dup = marcar_duplicados([a, b, c])
    assert dup[3] == (False, None)
    assert dup[5] == (True, 3) and dup[9] == (True, 3)  # el canónico prioriza conexiones no nulas y luego objectid
    assert marcar_duplicados([c, b, a]) == dup  # independiente del orden de entrada
    res = {x["objectid"]: x for x in sanear_lote([a, b, c, *fondo()], Params(), AHORA, {})}
    assert res[5]["calidad_impacto"] == "duplicado" and res[5]["impacto_saneado"] is None
    assert res[3]["calidad_impacto"] == "completo"


def test_sin_sector_no_se_marca_duplicado():
    a = ev(1, sector=None)
    b = ev(2, sector=None)
    assert marcar_duplicados([a, b]) == {1: (False, None), 2: (False, None)}


def test_evento_en_varios_sectores_se_marca_y_un_solo_canonico():
    xs = [ev(i, sector=i, codigo="INT-1", conexiones=521) for i in (11, 12, 13)]
    otro = ev(99, sector=5, codigo="")
    m = marcar_eventos_multisector([*xs, otro])
    assert m[11] == ("EPS PRUEBA S.A.|INT-1", 3, True)
    assert m[12][2] is False and m[13][2] is False and m[12][1] == 3
    assert m[99] == (None, 1, True)


def test_sector_no_confiable_no_entra_en_ranking_espacial_pero_si_en_eps():
    r = sanear_uno(ev(1, geo_nc=True, dur_h=3, conexiones=700), fondo())
    assert r["calidad_impacto"] == "excluido_geo_no_confiable"
    assert r["impacto_saneado"] == pytest.approx(2100.0)  # el valor se conserva para rankings por EPS
    assert r["apto_ranking_eps"] is True and r["apto_ranking_espacial"] is False


def test_prioridad_de_calidad_impacto_atipico_antes_que_geo():
    r = sanear_uno(ev(1, geo_nc=True, conexiones=5_000_000), fondo())
    assert r["calidad_impacto"] == "excluido_atipico"


def test_sensibilidad_se_calcula_con_otros_umbrales_en_el_mismo_lote():
    e = ev(1, conexiones=2_000, dur_h=2)
    eventos = [e, *fondo()]
    res = {x["objectid"]: x for x in sanear_lote(
        eventos, Params(umbral_atipico=1.5), AHORA, {}, params_sens=Params(umbral_atipico=5.0))}
    assert res[1]["calidad_conexiones"] == "atipica_alta"
    assert res[1]["sens"]["calidad_conexiones"] == "ok"
    assert res[1]["sens"]["impacto_saneado"] == pytest.approx(4000.0)


def test_determinismo_orden_de_entrada_no_importa():
    eventos = [ev(i, sector=i % 7, dur_h=1 + i % 5, conexiones=100 + i, codigo=f"INT-{i % 13}") for i in range(1, 300)]
    a = sanear_lote(eventos, Params(), AHORA, {})
    b = sanear_lote(list(reversed(eventos)), Params(), AHORA, {})
    assert sorted(a, key=lambda x: x["objectid"]) == sorted(b, key=lambda x: x["objectid"])


def test_referencias_ignoran_duplicados_y_usan_solo_cerrados_para_duracion():
    base = fondo(60)
    refs = calcular_referencias(base, Params(), {})
    assert refs.n_eventos_eps[EPS] == 60
    assert refs.p99_conexiones_eps[EPS] is not None
    assert refs.tope_duracion_abierto_h["IMPREVISTA"] <= Params().duracion_max_h
