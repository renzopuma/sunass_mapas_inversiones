"""Reglas puras de limpieza/derivación de interrupciones SUNASS (sin BD ni red)."""

from datetime import datetime, timedelta, timezone

import pytest

from apps.catalog.interrupciones import (
    build_event,
    compute_duration,
    eps_key,
    normalize_categoria,
    normalize_eps,
    normalize_servicio,
    normalize_tipo,
    parse_epoch_ms,
    sector_key,
)

UTC = timezone.utc
NOW = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)


def ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


# --- EPS ---------------------------------------------------------------
@pytest.mark.parametrize(
    "raw,canonical",
    [
        ("SEDAPAR  S.A.", "SEDAPAR S.A."),
        ("SEDAPAR S.A.", "SEDAPAR S.A."),
        ("EMAPA PASCO  S.A.", "EMAPA PASCO S.A."),
        ("EMAPA PASCO S.A.", "EMAPA PASCO S.A."),
        ("EMAPA SAN MARTÍN S. A.", "EMAPA SAN MARTÍN S.A."),
        ("EMAPA SAN MARTÍN S.A.", "EMAPA SAN MARTÍN S.A."),
        ("SEDACUSCO", "EPS SEDACUSCO S.A."),
        ("EPS SEDACUSCO S.A.", "EPS SEDACUSCO S.A."),
        ("EMUSAP S.A", "EMUSAP S.A."),
        ("EMUSAP S.A.", "EMUSAP S.A."),
        ("EPS EMUSAP S.A.", "EMUSAP S.A."),
        ("EMAPAB S.A._", "EMAPAB S.A."),
        ("EPS EMAPAT S.A._", "EPS EMAPAT S.A."),
        ("EMAPA CAÑETE", "EPS EMAPA CAÑETE S.A."),
        ("EPS EMAPA CAÑETE S.A", "EPS EMAPA CAÑETE S.A."),
        ("EPS EMPSSAPAL  S.A.", "EPS EMPSSAPAL S.A."),
        ("  sedapal ", "SEDAPAL"),
    ],
)
def test_normalize_eps_unifica_variantes(raw, canonical):
    value, flags = normalize_eps(raw)
    assert value == canonical
    assert flags == []


def test_emusap_abancay_no_se_mezcla_con_emusap_amazonas():
    assert normalize_eps("EPS EMUSAP ABANCAY S.A.C.")[0] == "EPS EMUSAP ABANCAY S.A.C."
    assert normalize_eps("EMUSAP S.A.")[0] != normalize_eps("EPS EMUSAP ABANCAY S.A.C.")[0]


@pytest.mark.parametrize("raw", ["IMPREVISTA", "PROGRAMADA", "OTRO PRESTADOR", "", None, "EPS INVENTADA S.A."])
def test_normalize_eps_invalida_queda_nula_con_flag(raw):
    value, flags = normalize_eps(raw)
    assert value is None
    assert flags == ["eps_invalida"]


def test_eps_key_ignora_espacios_puntos_guion_bajo_y_acentos():
    assert eps_key("EMAPA SAN MARTÍN S. A.") == eps_key("emapa san martin s.a.")
    assert eps_key("EMAPAB S.A._") == eps_key("EMAPAB S.A.")


# --- tipo / servicio / categoría ----------------------------------------
def test_normalize_tipo():
    assert normalize_tipo("IMPREVISTA") == ("IMPREVISTA", [])
    assert normalize_tipo(" programada ") == ("PROGRAMADA", [])
    assert normalize_tipo("AGUA POTABLE") == (None, ["tipo_invalido"])
    assert normalize_tipo(None) == (None, ["tipo_invalido"])


def test_normalize_servicio():
    assert normalize_servicio("AGUA POTABLE") == ("AGUA_POTABLE", [])
    assert normalize_servicio("AGUA POABLE") == ("AGUA_POTABLE", [])
    assert normalize_servicio("ALCANTARILLADO") == ("ALCANTARILLADO", [])
    assert normalize_servicio("ROTURA DE TUBERÍAS") == (None, ["servicio_invalido"])


@pytest.mark.parametrize(
    "motivo,clasificacion,esperado",
    [
        ("ROTURA DE TUBERÍA DE AGUA POTABLE", "ROTURA DE TUBERÍAS", "ROTURA_TUBERIA"),
        ("FUGA EN CONEXIÓN", "FUGAS EN LA RED DE AGUA POTABLE", "FUGA"),
        ("LIMPIEZA Y DESINFECCIÓN DE RESERVORIO/CISTERNA", "MANTENIMIENTO DE RESERVORIOS", "MANTENIMIENTO_RESERVORIO"),
        ("MANTENIMIENTO DE PTAP", None, "MANTENIMIENTO_PTAP"),
        ("CORTE DE SERVICIO DE ELECTRICIDAD", "CORTE DE ENERGÍA ELÉCTRICA", "CORTE_ENERGIA"),
        ("ROTURA DE TUBERÍA POR TERCERO", "AFECTACIONES POR TERCEROS", "TERCEROS"),
        ("EJECUCIÓN DE EMPALME", "EJECUCIÓN DE OBRAS", "OBRAS"),
        ("PROBLEMAS EN COLECTORES", "PROBLEMAS EN COLECTORES", "ALCANTARILLADO"),
        ("ALTA TURBIDEZ DEL AGUA", None, "CALIDAD_AGUA"),
        ("BAJO CAUDAL EN PTAP", None, "PRODUCCION_CAUDAL"),
        ("OTROS", "OTROS", "OTROS"),
        (None, None, "SIN_CLASIFICAR"),
        ("algo desconocido", None, "OTROS"),
    ],
)
def test_normalize_categoria(motivo, clasificacion, esperado):
    assert normalize_categoria(motivo, clasificacion) == esperado


# --- fechas ------------------------------------------------------------
def test_parse_epoch_ms_utc():
    assert parse_epoch_ms(1712926800000) == datetime(2024, 4, 12, 13, 0, tzinfo=UTC)
    assert parse_epoch_ms(None) is None
    assert parse_epoch_ms("") is None
    assert parse_epoch_ms(0) == datetime(1970, 1, 1, tzinfo=UTC)
    assert parse_epoch_ms("1712926800000") == datetime(2024, 4, 12, 13, 0, tzinfo=UTC)


def test_parse_epoch_ms_invalido():
    assert parse_epoch_ms("no-fecha") is None
    assert parse_epoch_ms(float("nan")) is None


# --- duración e impacto -------------------------------------------------
def test_duracion_restablecido_usa_fin_menos_inicio():
    ini = datetime(2026, 1, 1, 8, tzinfo=UTC)
    fin = ini + timedelta(hours=5)
    r = compute_duration(ini, fin, abierta=False, horas_reportadas=5, conexiones=100, now=NOW)
    assert r["duracion_horas"] == 5.0
    assert r["duracion_abierta"] is False
    assert r["impacto_conexiones_hora"] == 500.0
    assert r["flags"] == []


def test_duracion_restablecido_discrepante_con_horas_reportadas_se_marca():
    ini = datetime(2026, 1, 1, 8, tzinfo=UTC)
    r = compute_duration(ini, ini + timedelta(hours=36), abierta=False, horas_reportadas=10, conexiones=1, now=NOW)
    assert r["duracion_horas"] == 36.0
    assert "horas_discrepantes" in r["flags"]


def test_duracion_negativa_no_se_imputa_pero_usa_horas_reportadas_si_son_validas():
    ini = datetime(2026, 1, 1, 8, tzinfo=UTC)
    r = compute_duration(ini, ini - timedelta(hours=7), abierta=False, horas_reportadas=-7, conexiones=10, now=NOW)
    assert r["duracion_horas"] is None
    assert r["impacto_conexiones_hora"] is None
    assert "duracion_negativa" in r["flags"]

    r = compute_duration(ini, ini - timedelta(hours=672), abierta=False, horas_reportadas=72, conexiones=10, now=NOW)
    assert r["duracion_horas"] == 72.0
    assert r["impacto_conexiones_hora"] == 720.0
    assert set(r["flags"]) >= {"duracion_negativa", "duracion_desde_horas_reportadas"}


def test_duracion_abierta_con_fin_pasado_se_acota_al_fin_estimado():
    ini = datetime(2024, 4, 12, 8, tzinfo=UTC)
    fin = ini + timedelta(hours=10)
    r = compute_duration(ini, fin, abierta=True, horas_reportadas=10, conexiones=20, now=NOW)
    assert r["duracion_abierta"] is True
    assert r["duracion_horas"] == 10.0  # min(ahora, fin) - inicio
    assert r["impacto_conexiones_hora"] == 200.0


def test_duracion_abierta_con_fin_futuro_usa_ahora():
    ini = NOW - timedelta(hours=3)
    r = compute_duration(ini, NOW + timedelta(hours=20), abierta=True, horas_reportadas=23, conexiones=2, now=NOW)
    assert r["duracion_horas"] == 3.0
    assert r["duracion_abierta"] is True


def test_duracion_abierta_sin_fin_estimado_queda_nula():
    ini = NOW - timedelta(hours=3)
    r = compute_duration(ini, None, abierta=True, horas_reportadas=None, conexiones=2, now=NOW)
    assert r["duracion_horas"] is None
    assert "abierta_sin_fin_estimado" in r["flags"]


def test_duracion_inicio_futuro_queda_nula():
    r = compute_duration(NOW + timedelta(days=5), NOW + timedelta(days=5, hours=2), abierta=True,
                         horas_reportadas=2, conexiones=2, now=NOW)
    assert r["duracion_horas"] is None
    assert "inicio_futuro" in r["flags"]


def test_conexiones_nulas_no_se_imputan():
    ini = datetime(2026, 1, 1, 8, tzinfo=UTC)
    r = compute_duration(ini, ini + timedelta(hours=4), abierta=False, horas_reportadas=4, conexiones=None, now=NOW)
    assert r["duracion_horas"] == 4.0
    assert r["impacto_conexiones_hora"] is None
    assert "conexiones_nulas" in r["flags"]


def test_conexiones_cero_da_impacto_cero_sin_flag():
    ini = datetime(2026, 1, 1, 8, tzinfo=UTC)
    r = compute_duration(ini, ini + timedelta(hours=4), abierta=False, horas_reportadas=4, conexiones=0, now=NOW)
    assert r["impacto_conexiones_hora"] == 0.0
    assert "conexiones_nulas" not in r["flags"]


def test_duracion_extrema_se_marca_pero_se_conserva():
    ini = datetime(2025, 1, 1, tzinfo=UTC)
    r = compute_duration(ini, ini + timedelta(days=90), abierta=False, horas_reportadas=2160, conexiones=1, now=NOW)
    assert r["duracion_horas"] == 2160.0
    assert "duracion_extrema" in r["flags"]


# --- sector ------------------------------------------------------------
def test_sector_key_prefiere_cod_sector_y_cae_a_nombre_normalizado():
    assert sector_key("03017SEC01", "Sector 01") == ("03017SEC01", "COD:03017SEC01")
    assert sector_key(None, "  Sector  Pozo Bancarios ") == (None, "NOM:SECTOR POZO BANCARIOS")
    assert sector_key("", "SECTOR POZO BANCARIOS")[1] == sector_key(None, "sector pozo bancarios")[1]
    assert sector_key(None, None) == (None, None)


# --- evento completo ---------------------------------------------------
def _attrs(**over):
    base = {
        "objectid": 2,
        "globalid": "{7B006067-3626-4223-B90A-DC36DCD95E67}",
        "c_digo": "X1",
        "ods": None,
        "departamento": "AREQUIPA",
        "provincia": "AREQUIPA",
        "distrito": "JLBYR",
        "localidad": "JOSE LUIS BUSTAMANTE Y RIVERO",
        "eps": "SEDAPAR  S.A.",
        "cod_sector": "03017SEC01",
        "sector": "Sector 01",
        "n_de_conexiones_afectadas": 11,
        "tipo_de_interrupci_n": "IMPREVISTA",
        "servicio_afectado": "AGUA POTABLE",
        "motivo_de_interrupci_n": "ROTURA DE TUBERÍA",
        "detalle_de_motivo": "detalle",
        "clasificacion": "ROTURA DE TUBERÍAS",
        "fecha_de_inicio": 1712926800000,
        "fecha_estimada_de_restablecimie": 1712944800000,
        "fecha_de_registro": 1712938380000,
        "tiempo_de_interrupci_n": 5,
        "situacion": "SERVICIO RESTABLECIDO",
        "estado": None,
        "fuente": "SISTEMA DE INTERRUPCIONES",
        "verificado": "SI",
        "created_date": 1783611571711,
        "last_edited_date": 1783611571711,
    }
    base.update(over)
    return base


DESDE = datetime(2024, 1, 1, tzinfo=UTC)


def test_build_event_feliz():
    ev, discard = build_event(_attrs(), now=NOW, desde=DESDE, hasta=None)
    assert discard is None
    assert ev["objectid"] == 2
    assert ev["eps_raw"] == "SEDAPAR  S.A."
    assert ev["eps_normalizada"] == "SEDAPAR S.A."
    assert ev["tipo"] == "IMPREVISTA" and ev["servicio"] == "AGUA_POTABLE"
    assert ev["verificado"] is True
    assert ev["duracion_horas"] == 5.0 and ev["impacto_conexiones_hora"] == 55.0
    assert ev["horas_reportadas"] == 5.0
    assert ev["fecha_inicio"] == datetime(2024, 4, 12, 13, 0, tzinfo=UTC)
    assert ev["sector_clave"] == "COD:03017SEC01"
    assert ev["calidad_flags"] == []


def test_build_event_descarta_antes_de_desde_y_despues_de_hasta():
    ev, discard = build_event(_attrs(fecha_de_inicio=1022929200000), now=NOW, desde=DESDE, hasta=None)
    assert ev is None and discard == "inicio_antes_de_desde"
    ev, discard = build_event(_attrs(), now=NOW, desde=DESDE, hasta=datetime(2024, 4, 1, tzinfo=UTC))
    assert ev is None and discard == "inicio_despues_de_hasta"
    ev, discard = build_event(_attrs(fecha_de_inicio=None), now=NOW, desde=DESDE, hasta=None)
    assert ev is None and discard == "sin_fecha_inicio"


def test_build_event_eps_invalida_se_marca_no_se_descarta():
    ev, discard = build_event(_attrs(eps="OTRO PRESTADOR"), now=NOW, desde=DESDE, hasta=None)
    assert discard is None
    assert ev["eps_normalizada"] is None
    assert "eps_invalida" in ev["calidad_flags"]
    assert ev["sector_clave"] is None  # sin EPS no hay sector


def test_build_event_abierto_y_sin_cod_sector():
    ev, _ = build_event(
        _attrs(situacion="SERVICIO INTERRUMPIDO", cod_sector=None, n_de_conexiones_afectadas=None),
        now=NOW, desde=DESDE, hasta=None,
    )
    assert ev["duracion_abierta"] is True
    assert ev["duracion_horas"] == 5.0
    assert ev["impacto_conexiones_hora"] is None
    assert {"conexiones_nulas", "sin_cod_sector"} <= set(ev["calidad_flags"])
    assert ev["sector_clave"] == "NOM:SECTOR 01"


def test_build_event_imprevista_futura_es_fecha_fuera_de_rango():
    futuro = ms(NOW + timedelta(days=3))
    ev, _ = build_event(
        _attrs(fecha_de_inicio=futuro, fecha_estimada_de_restablecimie=futuro + 3_600_000,
               situacion="SERVICIO INTERRUMPIDO"),
        now=NOW, desde=DESDE, hasta=None,
    )
    assert "fecha_fuera_de_rango" in ev["calidad_flags"]
    # una programada futura es legítima
    ev, _ = build_event(
        _attrs(fecha_de_inicio=futuro, fecha_estimada_de_restablecimie=futuro + 3_600_000,
               situacion="SERVICIO INTERRUMPIDO", tipo_de_interrupci_n="PROGRAMADA"),
        now=NOW, desde=DESDE, hasta=None,
    )
    assert "fecha_fuera_de_rango" not in ev["calidad_flags"]
    assert "inicio_futuro" in ev["calidad_flags"]
