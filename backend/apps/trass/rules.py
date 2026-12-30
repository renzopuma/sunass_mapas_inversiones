"""Reglas puras de dominio para las 6 propuestas analíticas SUNASS (sin I/O de BD)."""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable, Sequence

NO_EPS_IDE_PRC = 548021
DUPLICADO_TIP_ASU = 249
RECLAMO_TIP_ASU_VALIDOS = (1, 2, 3, 4, 5, 249)
PLAZO_LEGAL_EPS_DIAS = 30.0
POST_FUNDADO_VENTANA_DIAS = 180
ACUMULABLE_VENTANA_DIAS = 30

# Fuente oficial de población distrital usada en Propuesta 6 (per cápita y tasas por 10k hab.).
# Se documenta aquí y en las respuestas JSON del API para mostrar la nota al usuario en frontend.
FUENTE_POBLACION_CENSO_2017 = {
    "nombre": "INEI - Censo Nacional 2017 (CPV 2017)",
    "anio_referencia": 2017,
    "nota_usuario": (
        "Los indicadores per cápita y tasas por cada 10,000 habitantes utilizan "
        "la población oficial del Censo Nacional INEI 2017 (CPV 2017)."
    ),
}


def _strip_accents_upper(value: str | None) -> str:
    if not value:
        return ""
    norm = unicodedata.normalize("NFKD", value.strip().upper())
    return "".join(ch for ch in norm if not unicodedata.combining(ch))


def normalize_grupo_matriz(des_nom_rzn: str | None) -> str:
    """Consolida 'EQUIPO COMERCIAL *' y variantes de SEDAPAL bajo 'SEDAPAL'."""
    norm = _strip_accents_upper(des_nom_rzn)
    if not norm:
        return "SIN IDENTIFICAR"
    if norm.startswith("EQUIPO COMERCIAL") or "SEDAPAL" in norm:
        return "SEDAPAL"
    return norm


def classify_fallo(des_fal: str | None) -> tuple[bool, bool, bool]:
    """Devuelve (es_reversion, es_nulidad, es_fundado) desde el texto de fallo TRASS."""
    norm = _strip_accents_upper(des_fal)
    if not norm:
        return (False, False, False)
    es_nulidad = "NUL" in norm
    es_fundado = "FUNDADO" in norm and "INFUNDADO" not in norm
    es_reversion = es_fundado or es_nulidad
    return (es_reversion, es_nulidad, es_fundado)


_OPERACIONAL_KEYWORDS = (
    "FALTA DE AGUA",
    "PRESION",
    "CALIDAD",
    "ALCANTARILLADO",
    "DESAGUE",
    "CORTE",
    "INTERRUPC",
    "FUGA",
    "ROTURA",
    "DESABASTEC",
    "ATORO",
    "REBALSE",
    "OPERACION",
    "OPERATIVO",
    "CONTINUIDAD",
    "INFRAESTRUCT",
)
_COMERCIAL_KEYWORDS = (
    "CONSUMO",
    "FACTUR",
    "MEDIDOR",
    "LECTURA",
    "RECIBO",
    "TARIFA",
    "COBRO",
    "CORTE INDEBIDO",
    "REAPERTURA",
    "CONEXION",
    "COMERCIAL",
    "ATIPICO",
    "CONCEPTOS EMITIDOS",
    "UNIDADES DE USO",
    "PAGO NO PROCESADO",
    "VMA",
    "VALORES MAXIMOS ADMISIBLES",
)


def classify_materia_prop6(des_mat_rec: str | None) -> str:
    """Clasifica una materia en OPERACIONAL, COMERCIAL u OTROS (Propuesta 6)."""
    norm = _strip_accents_upper(des_mat_rec)
    if not norm:
        return "OTROS"
    if "CORTE INDEBIDO" in norm:
        return "COMERCIAL"
    if any(kw in norm for kw in _OPERACIONAL_KEYWORDS):
        return "OPERACIONAL"
    if any(kw in norm for kw in _COMERCIAL_KEYWORDS):
        return "COMERCIAL"
    return "OTROS"


def compute_z_score(
    current: float,
    history_12w: Sequence[float],
    threshold: float = 2.0,
) -> tuple[float, float, float | None, bool]:
    """Calcula (media, std, z_score, es_alerta) usando hasta 12 semanas previas."""
    if not history_12w:
        return (0.0, 0.0, None, False)
    n = len(history_12w)
    mean = sum(history_12w) / n
    variance = sum((x - mean) ** 2 for x in history_12w) / n
    std = math.sqrt(variance)
    if std <= 1e-9:
        if current > mean and current >= 3:
            return (round(mean, 4), 0.0, None, False)
        return (round(mean, 4), 0.0, 0.0 if current == mean else None, False)
    z = (current - mean) / std
    return (round(mean, 4), round(std, 4), round(z, 4), z >= threshold)


def iso_week_label(dt: date | datetime) -> tuple[str, date]:
    """Devuelve ('YYYY-Www', fecha_lunes_semana)."""
    d = dt.date() if isinstance(dt, datetime) else dt
    iso_year, iso_week, iso_weekday = d.isocalendar()
    monday = date.fromordinal(d.toordinal() - (iso_weekday - 1))
    return (f"{iso_year:04d}-W{iso_week:02d}", monday)


def classify_reincidencia(n_exp: int, ventana_meses: int) -> str | None:
    """Clasifica nivel de reincidencia según la ventana (Propuesta 2)."""
    if ventana_meses == 12:
        if n_exp >= 3:
            return "CRONICO"
        if n_exp >= 2:
            return "LEVE"
        return None
    if n_exp >= 4:
        return "CRONICO"
    if n_exp >= 2:
        return "LEVE"
    return None


@dataclass(frozen=True)
class ExpedienteReincidenciaInput:
    ide_exp: int
    fec_ing: datetime
    materia_key: str
    es_duplicado: bool
    es_fundado_resuelto: bool
    fec_res: date | None
    periodos_prd: frozenset[str]


def analyze_suministro_reincidencia(
    expedientes: Sequence[ExpedienteReincidenciaInput],
) -> dict[str, object]:
    """Evalúa post-fallo fundado, duplicados, acumulables y días medios entre reclamos."""
    ordered = sorted(expedientes, key=lambda item: (item.fec_ing, item.ide_exp))
    n = len(ordered)
    if n == 0:
        return {
            "n_expedientes": 0,
            "tiene_duplicados": False,
            "posible_acumulable": False,
            "reincidencia_post_fundado": False,
            "n_fundados_previos": 0,
            "dias_promedio_entre_reclamos": None,
        }

    tiene_duplicados = any(item.es_duplicado for item in ordered)
    n_fundados_previos = sum(1 for item in ordered if item.es_fundado_resuelto)

    deltas: list[float] = []
    posible_acumulable = False
    reincidencia_post_fundado = False

    for i in range(1, n):
        prev = ordered[i - 1]
        curr = ordered[i]
        delta_days = (curr.fec_ing - prev.fec_ing).total_seconds() / 86400.0
        deltas.append(max(0.0, delta_days))

    # Posible acumulable: misma materia en <= 30 días o solapamiento de periodos facturados
    for i in range(n):
        a = ordered[i]
        for j in range(i + 1, n):
            b = ordered[j]
            days_apart = (b.fec_ing - a.fec_ing).total_seconds() / 86400.0
            if a.materia_key and a.materia_key == b.materia_key and days_apart <= ACUMULABLE_VENTANA_DIAS:
                posible_acumulable = True
            if a.periodos_prd and b.periodos_prd and (a.periodos_prd & b.periodos_prd):
                posible_acumulable = True
            # Post-fallo fundado: ingreso posterior dentro de 180 días por misma materia
            if (
                a.es_fundado_resuelto
                and a.fec_res is not None
                and a.materia_key
                and a.materia_key == b.materia_key
            ):
                days_after_res = (b.fec_ing.date() - a.fec_res).days
                if 0 <= days_after_res <= POST_FUNDADO_VENTANA_DIAS:
                    reincidencia_post_fundado = True

    dias_prom = round(sum(deltas) / len(deltas), 2) if deltas else None
    return {
        "n_expedientes": n,
        "tiene_duplicados": tiene_duplicados,
        "posible_acumulable": posible_acumulable,
        "reincidencia_post_fundado": reincidencia_post_fundado,
        "n_fundados_previos": n_fundados_previos,
        "dias_promedio_entre_reclamos": dias_prom,
    }


def compute_scorecard_compuesto(
    tasa_reversion_pct: float,
    tasa_nulidad_pct: float,
    cumplimiento_plazo_pct: float,
) -> float:
    """Índice compuesto EPS (0-100): 50% baja reversión, 25% baja nulidad, 25% plazos."""
    score = (
        0.50 * (100.0 - max(0.0, min(100.0, tasa_reversion_pct)))
        + 0.25 * (100.0 - max(0.0, min(100.0, tasa_nulidad_pct)))
        + 0.25 * max(0.0, min(100.0, cumplimiento_plazo_pct))
    )
    return round(max(0.0, min(100.0, score)), 2)


def percentile_rank(values: Sequence[float], value: float) -> float:
    """Percentil simple (0-100) con manejo de empates por rango medio."""
    if not values:
        return 0.0
    below = sum(1 for v in values if v < value)
    equal = sum(1 for v in values if v == value)
    return round(((below + 0.5 * equal) / len(values)) * 100.0, 2)


def compute_irt_and_brecha(items: Iterable[dict[str, float]]) -> list[dict[str, float]]:
    """Calcula IRT (0-100) y Brecha Regulatoria (percentil IRT - percentil GSF)."""
    rows = [dict(it) for it in items]
    if not rows:
        return []
    max_vol = max((r.get("volumen", 0.0) for r in rows), default=0.0) or 1.0
    for r in rows:
        vol_norm = (r.get("volumen", 0.0) / max_vol) * 100.0
        rev = max(0.0, min(100.0, r.get("tasa_reversion_pct", 0.0)))
        reinc = max(0.0, min(100.0, r.get("tasa_reincidencia_pct", 0.0)))
        r["irt"] = round(0.40 * vol_norm + 0.40 * rev + 0.20 * reinc, 2)
        miles = max(r.get("volumen", 0.0) / 1000.0, 0.001)
        r["ratio_cobertura_gsf"] = round(r.get("acciones_gsf", 0.0) / miles, 2)

    irt_vals = [r["irt"] for r in rows]
    gsf_vals = [r["ratio_cobertura_gsf"] for r in rows]
    for r in rows:
        p_irt = percentile_rank(irt_vals, r["irt"])
        p_gsf = percentile_rank(gsf_vals, r["ratio_cobertura_gsf"])
        r["percentil_irt"] = p_irt
        r["percentil_gsf"] = p_gsf
        r["brecha_regulatoria"] = round(p_irt - p_gsf, 2)
        r["es_punto_ciego"] = 1.0 if (p_irt >= 60.0 and p_gsf <= 40.0) else 0.0
    return rows


def quartile_thresholds(values: Sequence[float]) -> tuple[float, float, float]:
    """Calcula (Q25, Q50, Q75) por interpolación lineal."""
    if not values:
        return (0.0, 0.0, 0.0)
    s = sorted(values)
    n = len(s)

    def _pct(p: float) -> float:
        if n == 1:
            return float(s[0])
        pos = p * (n - 1)
        lo = int(math.floor(pos))
        hi = min(lo + 1, n - 1)
        frac = pos - lo
        return float(s[lo] + frac * (s[hi] - s[lo]))

    return (round(_pct(0.25), 4), round(_pct(0.50), 4), round(_pct(0.75), 4))


def classify_mef_quadrant(
    devengado_per_capita: float,
    tasa_reclamos_10k: float,
    q75_reclamos: float,
    q25_dev: float,
    q75_dev: float,
) -> str:
    """Clasifica un distrito en los 4 cuadrantes de Propuesta 6."""
    alto_reclamo = tasa_reclamos_10k >= q75_reclamos and tasa_reclamos_10k > 0
    if alto_reclamo and devengado_per_capita <= q25_dev:
        return "ZONA_DESATENDIDA"
    if alto_reclamo and devengado_per_capita >= q75_dev:
        return "INVERSION_INEFICAZ"
    if not alto_reclamo and devengado_per_capita >= q75_dev:
        return "ATENDIDA_ESTABLE"
    return "BAJA_PRIORIDAD"
