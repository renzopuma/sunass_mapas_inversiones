"""Reglas puras de limpieza y derivación para interrupciones de servicio SUNASS.

Sin BD ni red: todo es testeable con ``test_interrupciones_rules.py``.

Decisiones (ver ``docs/qa/informe_interrupciones_sunass.md``):

* La EPS se normaliza con un diccionario explícito de alias.  Lo no reconocido
  queda en ``None`` con el flag ``eps_invalida``; nunca se inventa un nombre.
* Las conexiones nulas no se imputan.  El impacto es **conexiones-hora**
  (``conexiones * duracion_horas``); no es uso-hora ni usuarios-hora.
* Duración (horas):
    - restablecido: ``fecha_fin_estimada - fecha_inicio``; si es negativa o falta,
      se usa ``horas_reportadas`` solo si es >= 0 (flag ``duracion_desde_horas_reportadas``);
      si tampoco sirve queda ``None``.
    - abierto (SERVICIO INTERRUMPIDO): ``min(ahora, fin_estimado) - inicio`` con
      ``duracion_abierta=True``; sin fin estimado queda ``None`` (no se extrapola
      hasta hoy para no inventar duraciones de años).
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any

UTC = timezone.utc
DATA_START = datetime(2024, 1, 1, tzinfo=UTC)
DURACION_EXTREMA_HORAS = 24 * 30  # >30 días: se conserva y se marca
DISCREPANCIA_HORAS = 1.0

# ---------------------------------------------------------------------------
# EPS
# ---------------------------------------------------------------------------
# canónico -> variantes vistas en la capa (la clave ya absorbe espacios, puntos,
# acentos, mayúsculas y "_" final, así que solo se listan variantes de fondo).
EPS_CANONICAL_ALIASES: dict[str, tuple[str, ...]] = {
    "EMAPA - HVCA S.A.": (),
    "EPS EMAPA CAÑETE S.A.": ("EMAPA CAÑETE", "EPS EMAPA CAÑETE S.A"),
    "EMAPA HUARAL S.A.": (),
    "EMAPA PASCO S.A.": (),
    "EMAPA SAN MARTÍN S.A.": (),
    "EMAPAB S.A.": (),
    "EMAPACOP S.A.": (),
    "EMAPAVIGS S.A.": (),
    "EMAPISCO S.A.": (),
    "EMSAPA YAULI LA OROYA S.R.L.": (),
    "EMSAPUNO S.A.": (),
    "EMUSAP S.A.": ("EPS EMUSAP S.A.",),
    "EPS AGUAS DE LIMA NORTE S.A.": (),
    "EPS BARRANCA S.A.": (),
    "EPS CHAVIN S.A.": (),
    "EPS EMAPAT S.A.": (),
    "EPS EMAPICA S.A.": (),
    "EPS EMAQ S.R.L.": (),
    "EPS EMPSSAPAL S.A.": (),
    "EPS EMSAP CHANKA S.A.": (),
    "EPS EMSAPA CALCA S.A.": (),
    "EPS EMUSAP ABANCAY S.A.C.": (),
    "EPS GRAU S.A.": (),
    "EPS ILO S.A.": (),
    "EPS MARAÑON S.A.": (),
    "EPS MOQUEGUA S.A.": (),
    "EPS MOYOBAMBA S.A.": (),
    "EPS MUNICIPAL MANTARO S.A.": (),
    "EPS NOR PUNO S.A.": (),
    "EPS RIOJA S.A.": (),
    "EPS SEDA HUANCAYO S.A.": (),
    "EPS SEDA HUANUCO S.A.": (),
    "EPS SEDACAJ S.A.": (),
    "EPS SEDACUSCO S.A.": ("SEDACUSCO",),
    "EPS SEDAJULIACA S.A.": (),
    "EPS SEDALORETO S.A.": (),
    "EPS SEDAM HUANCAYO S.A.": (),
    "EPS SEMAPACH S.A.": ("EPS SEMAPACH S.A",),
    "EPS SIERRA CENTRAL S.R.L.": (),
    "EPS TACNA S.A.": (),
    "EPSEL S.A.": (),
    "EPSSMU S.A.": (),
    "EPSSSC S.A.": (),
    "SEDA AYACUCHO S.A.": (),
    "SEDACHIMBOTE S.A.": (),
    "SEDALIB S.A.": (),
    "SEDAPAL": (),
    "SEDAPAR S.A.": (),
    "UE AGUA TUMBES": (),
}


def eps_key(raw: Any) -> str:
    """Clave de comparación: sin acentos, mayúsculas, sin espacios/puntos/guiones bajos."""
    text = unicodedata.normalize("NFKD", str(raw or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[\s._]+", "", text.upper())


def _build_alias_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for canonical, variants in EPS_CANONICAL_ALIASES.items():
        for name in (canonical, *variants):
            key = eps_key(name)
            if index.setdefault(key, canonical) != canonical:  # pragma: no cover
                raise ValueError(f"alias ambiguo para EPS: {name!r}")
    return index


EPS_ALIAS_INDEX = _build_alias_index()
EPS_CANONICAL_NAMES = frozenset(EPS_CANONICAL_ALIASES)


def normalize_eps(raw: Any) -> tuple[str | None, list[str]]:
    canonical = EPS_ALIAS_INDEX.get(eps_key(raw))
    if canonical is None:
        return None, ["eps_invalida"]
    return canonical, []


# ---------------------------------------------------------------------------
# Tipo, servicio, categoría
# ---------------------------------------------------------------------------
def _upper(raw: Any) -> str:
    return re.sub(r"\s+", " ", str(raw or "")).strip().upper()


def normalize_tipo(raw: Any) -> tuple[str | None, list[str]]:
    value = _upper(raw)
    if value in {"IMPREVISTA", "PROGRAMADA"}:
        return value, []
    return None, ["tipo_invalido"]


_SERVICIOS = {
    "AGUA POTABLE": "AGUA_POTABLE",
    "AGUA POABLE": "AGUA_POTABLE",  # errata observada en la fuente
    "ALCANTARILLADO": "ALCANTARILLADO",
}


def normalize_servicio(raw: Any) -> tuple[str | None, list[str]]:
    value = _SERVICIOS.get(_upper(raw))
    if value is None:
        return None, ["servicio_invalido"]
    return value, []


# Orden importa: la primera regla que coincide gana.  Se evalúa primero la
# clasificación y luego el motivo.
_CATEGORIA_REGLAS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("TERCEROS", ("TERCERO",)),
    ("CORTE_ENERGIA", ("ENERGIA", "ELECTRIC")),
    ("MANTENIMIENTO_RESERVORIO", ("RESERVORIO", "CISTERNA")),
    ("CALIDAD_AGUA", ("TURBIDEZ", "CALIDAD")),
    ("PRODUCCION_CAUDAL", ("BAJO CAUDAL", "BAJA PRODUCCION", "BAJA PRESION")),
    ("MANTENIMIENTO_PTAP", ("PTAP", "DECANTOR", "PLANTA DE TRATAMIENTO")),
    ("ALCANTARILLADO", ("COLECTOR", "ALCANTARILLADO", "BUZON")),
    ("LINEA_CONDUCCION", ("LINEA DE CONDUCCION", "LINEA DE IMPULSION")),
    ("EQUIPOS_BOMBEO", ("BOMBEO", "POZO")),
    ("FUGA", ("FUGA",)),
    ("ROTURA_TUBERIA", ("ROTURA", "TUBERIA")),
    ("OBRAS", ("OBRA", "EMPALME", "SUSTITUCION", "CAMBIO DE", "MEJORAMIENTO", "REHABILITACION", "MANTENIMIENTO")),
)


def _plain(raw: Any) -> str:
    text = unicodedata.normalize("NFKD", _upper(raw))
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def normalize_categoria(motivo: Any, clasificacion: Any) -> str:
    """Categoría gruesa a partir del texto libre (clasificación primero, luego motivo)."""
    textos = [_plain(clasificacion), _plain(motivo)]
    if not any(textos):
        return "SIN_CLASIFICAR"
    for texto in textos:
        if not texto or texto == "OTROS":
            continue
        for categoria, claves in _CATEGORIA_REGLAS:
            if any(clave in texto for clave in claves):
                return categoria
    return "OTROS"


# ---------------------------------------------------------------------------
# Fechas y sector
# ---------------------------------------------------------------------------
def parse_epoch_ms(value: Any) -> datetime | None:
    """Epoch en milisegundos UTC (formato ArcGIS) -> datetime aware, o None."""
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    try:
        return datetime.fromtimestamp(number / 1000, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def sector_key(cod_sector: Any, nombre: Any) -> tuple[str | None, str | None]:
    """(cod_sector limpio, clave estable). 53 % de los eventos no trae cod_sector,
    por eso se cae al nombre normalizado del sector."""
    cod = re.sub(r"\s+", "", str(cod_sector or "")).upper() or None
    if cod:
        return cod, f"COD:{cod}"
    nom = _upper(nombre)
    if nom:
        return None, f"NOM:{nom}"
    return None, None


# ---------------------------------------------------------------------------
# Duración e impacto
# ---------------------------------------------------------------------------
def compute_duration(
    inicio: datetime | None,
    fin_estimado: datetime | None,
    *,
    abierta: bool,
    horas_reportadas: float | None,
    conexiones: int | None,
    now: datetime,
) -> dict[str, Any]:
    flags: list[str] = []
    duracion: float | None = None

    if conexiones is None:
        flags.append("conexiones_nulas")

    if inicio is not None:
        if abierta:
            if inicio > now:
                flags.append("inicio_futuro")
            elif fin_estimado is None:
                flags.append("abierta_sin_fin_estimado")
            else:
                horas = (min(now, fin_estimado) - inicio).total_seconds() / 3600
                if horas < 0:
                    flags.append("duracion_negativa")
                else:
                    duracion = horas
        else:
            horas = None
            if fin_estimado is not None:
                horas = (fin_estimado - inicio).total_seconds() / 3600
            if horas is not None and horas >= 0:
                duracion = horas
                if horas_reportadas is not None and abs(horas - horas_reportadas) > DISCREPANCIA_HORAS:
                    flags.append("horas_discrepantes")
            else:
                if horas is not None:
                    flags.append("duracion_negativa")
                if horas_reportadas is not None and horas_reportadas >= 0:
                    duracion = float(horas_reportadas)
                    flags.append("duracion_desde_horas_reportadas")
                elif horas is None:
                    flags.append("sin_fin_estimado")

    if duracion is not None and duracion > DURACION_EXTREMA_HORAS:
        flags.append("duracion_extrema")

    impacto = None
    if duracion is not None and conexiones is not None:
        impacto = float(conexiones) * duracion
    return {
        "duracion_horas": duracion,
        "duracion_abierta": bool(abierta),
        "impacto_conexiones_hora": impacto,
        "flags": flags,
    }


# ---------------------------------------------------------------------------
# Evento completo
# ---------------------------------------------------------------------------
def _clean(raw: Any) -> str:
    return re.sub(r"\s+", " ", str(raw)).strip() if raw not in (None,) else ""


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def build_event(
    attrs: dict[str, Any],
    *,
    now: datetime,
    desde: datetime | None,
    hasta: datetime | None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Convierte atributos ArcGIS en campos del modelo.

    Devuelve ``(evento, None)`` o ``(None, motivo_de_descarte)``.
    """
    inicio = parse_epoch_ms(attrs.get("fecha_de_inicio"))
    if inicio is None:
        return None, "sin_fecha_inicio"
    if desde is not None and inicio < desde:
        return None, "inicio_antes_de_desde"
    if hasta is not None and inicio > hasta:
        return None, "inicio_despues_de_hasta"

    flags: list[str] = []
    eps_norm, f = normalize_eps(attrs.get("eps"))
    flags += f
    tipo, f = normalize_tipo(attrs.get("tipo_de_interrupci_n"))
    flags += f
    servicio, f = normalize_servicio(attrs.get("servicio_afectado"))
    flags += f

    conexiones = _int_or_none(attrs.get("n_de_conexiones_afectadas"))
    horas_rep = _float_or_none(attrs.get("tiempo_de_interrupci_n"))
    situacion = _upper(attrs.get("situacion"))
    abierta = situacion == "SERVICIO INTERRUMPIDO"
    fin = parse_epoch_ms(attrs.get("fecha_estimada_de_restablecimie"))

    dur = compute_duration(
        inicio, fin, abierta=abierta, horas_reportadas=horas_rep, conexiones=conexiones, now=now
    )
    flags += dur["flags"]

    if inicio > now and tipo != "PROGRAMADA":
        flags.append("fecha_fuera_de_rango")
    if inicio < DATA_START:
        flags.append("fecha_fuera_de_rango")

    cod, clave = sector_key(attrs.get("cod_sector"), attrs.get("sector"))
    if cod is None:
        flags.append("sin_cod_sector")
    if eps_norm is None:
        clave = None  # sin EPS reconocida no se construye sector

    event = {
        "objectid": int(attrs["objectid"]),
        "globalid": _clean(attrs.get("globalid")),
        "codigo": _clean(attrs.get("c_digo")),
        "ods": _clean(attrs.get("ods")),
        "eps_raw": str(attrs.get("eps") or ""),
        "eps_normalizada": eps_norm,
        "departamento": _clean(attrs.get("departamento")),
        "provincia": _clean(attrs.get("provincia")),
        "distrito": _clean(attrs.get("distrito")),
        "localidad": _clean(attrs.get("localidad")),
        "sector_nombre": _clean(attrs.get("sector")),
        "cod_sector": cod or "",
        "sector_clave": clave,
        "conexiones_afectadas": conexiones,
        "tipo": tipo,
        "servicio": servicio,
        "motivo_raw": _clean(attrs.get("motivo_de_interrupci_n")),
        "detalle_motivo": _clean(attrs.get("detalle_de_motivo")),
        "clasificacion_raw": _clean(attrs.get("clasificacion")),
        "categoria_motivo": normalize_categoria(
            attrs.get("motivo_de_interrupci_n"), attrs.get("clasificacion")
        ),
        "fecha_inicio": inicio,
        "fecha_fin_estimada": fin,
        "fecha_registro": parse_epoch_ms(attrs.get("fecha_de_registro")),
        "situacion": situacion,
        "estado": _int_or_none(attrs.get("estado")),
        "fuente": _clean(attrs.get("fuente")),
        "verificado": _upper(attrs.get("verificado")) == "SI",
        "horas_reportadas": horas_rep,
        "duracion_horas": dur["duracion_horas"],
        "duracion_abierta": dur["duracion_abierta"],
        "impacto_conexiones_hora": dur["impacto_conexiones_hora"],
        "calidad_flags": sorted(set(flags)),
        "source_created_at": parse_epoch_ms(attrs.get("created_date")),
        "source_last_edit": parse_epoch_ms(attrs.get("last_edited_date")),
    }
    return event, None
