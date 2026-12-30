"""Cliente Oracle SISTRAM/TRASS (oracledb thin mode) con guardia estricta solo lectura."""

from __future__ import annotations

import re
from typing import Any, Iterator

from django.conf import settings

_FORBIDDEN_SQL_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|BEGIN|DECLARE|EXECUTE|EXEC|CALL)\b",
    re.IGNORECASE,
)


def _strip_sql_comments(sql: str) -> str:
    no_block = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    no_line = re.sub(r"--[^\n]*", " ", no_block)
    return no_line.strip()


def assert_read_only_sql(sql: str) -> str:
    """Garantiza que una consulta sea únicamente SELECT o WITH (una sola sentencia)."""
    cleaned = _strip_sql_comments(sql)
    if not cleaned:
        raise ValueError("Consulta SQL vacía.")
    if ";" in cleaned.rstrip(";"):
        raise ValueError("No se permiten múltiples sentencias SQL.")
    cleaned = cleaned.rstrip(";").strip()
    upper_head = cleaned.split(None, 1)[0].upper()
    if upper_head not in {"SELECT", "WITH"}:
        raise ValueError(f"Solo se permiten consultas SELECT/WITH (recibido: {upper_head}).")
    match = _FORBIDDEN_SQL_RE.search(cleaned)
    if match:
        raise ValueError(f"Palabra clave prohibida en cliente solo lectura: {match.group(1).upper()}")
    return cleaned


class OracleConfigError(RuntimeError):
    """Configuración Oracle incompleta."""


class OracleReadOnlyClient:
    """Wrapper mínimo sobre oracledb thin mode (no requiere Oracle Instant Client)."""

    def __init__(
        self,
        *,
        host: str | None = None,
        port: int | None = None,
        service: str | None = None,
        user: str | None = None,
        password: str | None = None,
        arraysize: int | None = None,
    ) -> None:
        self.host = host or settings.ORACLE_HOST
        self.port = int(port or settings.ORACLE_PORT)
        self.service = service if service is not None else settings.ORACLE_SERVICE
        self.user = user if user is not None else settings.ORACLE_USER
        self.password = password if password is not None else settings.ORACLE_PASSWORD
        self.arraysize = int(arraysize or settings.ORACLE_FETCH_ARRAYSIZE)
        self._conn = None

    def _validate(self) -> None:
        missing = [
            name
            for name, val in (
                ("ORACLE_HOST", self.host),
                ("ORACLE_SERVICE", self.service),
                ("ORACLE_USER", self.user),
                ("ORACLE_PASSWORD", self.password),
            )
            if not val
        ]
        if missing:
            raise OracleConfigError(f"Faltan variables Oracle en .env: {', '.join(missing)}")

    def connect(self):
        if self._conn is not None:
            return self._conn
        self._validate()
        import os
        from pathlib import Path
        import oracledb

        lib_dir = os.getenv("ORACLE_CLIENT_LIB_DIR", "/opt/oracle/instantclient")
        if lib_dir and Path(lib_dir).exists() and oracledb.is_thin_mode():
            oracledb.init_oracle_client(lib_dir=lib_dir)

        dsn = f"{self.host}:{self.port}/{self.service}"
        self._conn = oracledb.connect(user=self.user, password=self.password, dsn=dsn)
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    def __enter__(self) -> "OracleReadOnlyClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def query_batches(
        self,
        sql: str,
        binds: dict[str, Any] | None = None,
        *,
        arraysize: int | None = None,
    ) -> Iterator[tuple[list[str], list[tuple[Any, ...]]]]:
        safe_sql = assert_read_only_sql(sql)
        conn = self.connect()
        batch_size = int(arraysize or self.arraysize)
        with conn.cursor() as cursor:
            cursor.arraysize = batch_size
            cursor.execute(safe_sql, binds or {})
            columns = [desc[0].lower() for desc in (cursor.description or [])]
            while True:
                rows = cursor.fetchmany(batch_size)
                if not rows:
                    break
                yield columns, rows

    def detect_mot_fal_join_column(self) -> tuple[str, str] | None:
        """Introspecciona ALL_TAB_COLUMNS (solo lectura) para detectar el enlace hacia TRM_MOT_FAL.

        Verifica primero la ruta real validada en Oracle TRASS:
        ``TRM_RES.IDE_PLT -> TRM_PLT.IDE_MOT_FAL -> TRM_MOT_FAL.IDE_MOT_FAL``.
        """
        sql_plt = """
            SELECT COUNT(*)
            FROM ALL_TAB_COLUMNS
            WHERE OWNER = 'TRASS'
              AND (
                    (TABLE_NAME = 'TRM_RES' AND COLUMN_NAME = 'IDE_PLT')
                 OR (TABLE_NAME = 'TRM_PLT' AND COLUMN_NAME IN ('IDE_PLT', 'IDE_MOT_FAL'))
              )
        """
        for _cols, rows in self.query_batches(sql_plt, arraysize=10):
            if rows and int(rows[0][0] or 0) >= 3:
                return ("TRM_PLT", "IDE_MOT_FAL")

        sql = """
            SELECT TABLE_NAME, COLUMN_NAME
            FROM ALL_TAB_COLUMNS
            WHERE OWNER = 'TRASS'
              AND TABLE_NAME IN ('TRM_RES', 'TRM_RES_FAL', 'TRM_EXP_RES_X_AJ_MV')
              AND COLUMN_NAME LIKE '%MOT%FAL%'
            ORDER BY TABLE_NAME, COLUMN_NAME
        """
        for _cols, rows in self.query_batches(sql, arraysize=100):
            if rows:
                return (str(rows[0][0]), str(rows[0][1]))
        return None


# ---------------------------------------------------------------------------
# Consultas parametrizadas validadas (esquema TRASS, solo lectura)
# ---------------------------------------------------------------------------

SQL_TRM_UBI = """
    SELECT IDE_UBI, COD_UBI, DES_DPT, DES_PRV, DES_DST
    FROM TRASS.TRM_UBI
"""

SQL_TRM_PRC = """
    SELECT IDE_PRC, NUM_DOC_IDE, DES_NOM_RZN, DES_DIR_NOT, IND_EPS, IDE_UBI
    FROM TRASS.TRM_PRC
    WHERE IND_EPS = '1' OR IDE_PRC = 548021
    UNION
    SELECT p.IDE_PRC, p.NUM_DOC_IDE, p.DES_NOM_RZN, p.DES_DIR_NOT, p.IND_EPS, p.IDE_UBI
    FROM TRASS.TRM_PRC p
    JOIN (
        SELECT DISTINCT IDE_PRC
        FROM TRASS.TRM_EXP
        WHERE FEC_ING >= TO_DATE(:from_year || '-01-01', 'YYYY-MM-DD')
          AND IDE_PRC IS NOT NULL
    ) e ON e.IDE_PRC = p.IDE_PRC
"""

SQL_TRM_TIP_ASU = """
    SELECT IDE_TIP_ASU, DES_TIP_ASU
    FROM TRASS.TRM_TIP_ASU
"""

SQL_TRM_MAT_REC = """
    SELECT IDE_MAT_REC, DES_MAT_REC
    FROM TRASS.TRM_MAT_REC
"""

SQL_TRM_FAL = """
    SELECT IDE_FAL, DES_FAL
    FROM TRASS.TRM_FAL
"""

SQL_TRM_MOT_FAL = """
    SELECT IDE_MOT_FAL, IDE_FAL, DES_MOT_FAL
    FROM TRASS.TRM_MOT_FAL
"""

SQL_TRM_UNI = """
    SELECT IDE_UNI, DES_UNI_CRT, DES_UNI_CMP
    FROM TRASS.TRM_UNI
"""

SQL_TRM_EXPEDIENTES = """
    SELECT
        e.IDE_EXP,
        e.NUM_EXP,
        e.FEC_ING,
        e.IND_ENT_SAL,
        e.IDE_TIP_ASU,
        e.IDE_SUM,
        s.COD_SUM,
        s.DIR_SUM,
        s.IDE_UBI,
        u.COD_UBI,
        e.IDE_PRC,
        e.IDE_PRC_ACC,
        acc.NUM_DOC_IDE AS ACC_NUM_DOC,
        acc.DES_NOM_RZN AS ACC_NOMBRE,
        r.IDE_MAT_REC,
        r.FEC_INI_REC_EPS,
        r.FEC_RES_EPS,
        r.FEC_NOT_EPS,
        r.FEC_APELACION,
        r.FEC_INI_REC,
        r.FEC_RES_REC,
        r.FEC_NOT_REC
    FROM TRASS.TRM_EXP e
    LEFT JOIN TRASS.TRM_SUM s ON s.IDE_SUM = e.IDE_SUM
    LEFT JOIN TRASS.TRM_UBI u ON u.IDE_UBI = s.IDE_UBI
    LEFT JOIN TRASS.TRM_PRC acc ON acc.IDE_PRC = e.IDE_PRC_ACC
    LEFT JOIN TRASS.TRM_REC r ON r.IDE_EXP = e.IDE_EXP
    WHERE e.IND_ENT_SAL = '1'
      AND e.IDE_TIP_ASU IN (1, 2, 3, 4, 5, 249)
      AND e.FEC_ING >= TO_DATE(:from_year || '-01-01', 'YYYY-MM-DD')
"""

SQL_TRM_MES_REC = """
    SELECT mr.IDE_REC, r.IDE_EXP, mr.IDE_PRD, mr.FEC_VEN_REC, mr.VAL_VAR_NUM
    FROM TRASS.TRM_MES_REC mr
    JOIN TRASS.TRM_REC r ON r.IDE_REC = mr.IDE_REC
    JOIN TRASS.TRM_EXP e ON e.IDE_EXP = r.IDE_EXP
    WHERE e.IND_ENT_SAL = '1'
      AND e.IDE_TIP_ASU IN (1, 2, 3, 4, 5, 249)
      AND e.FEC_ING >= TO_DATE(:from_year || '-01-01', 'YYYY-MM-DD')
"""

SQL_TRM_RESOLUCIONES = """
    SELECT
        mv.NUM_EXP,
        mv.ANIO,
        mv.MES,
        mv.FEC_RES,
        mv.IDE_PRC,
        mv.DES_NOM_RZN,
        mv.DES_MAT_REC,
        mv.DES_FAL,
        mv.DEPARTAMENTO,
        mv.SALA,
        mv.DIAS
    FROM TRASS.TRM_EXP_RES_X_AJ_MV mv
    WHERE mv.ANIO >= :from_year
"""

SQL_TRM_RESOLUCIONES_WITH_MOT_FAL = """
    WITH last_res AS (
        SELECT
            e.NUM_EXP,
            plt.IDE_MOT_FAL,
            mf.DES_MOT_FAL,
            ROW_NUMBER() OVER (PARTITION BY e.NUM_EXP ORDER BY r.IDE_RES DESC) AS rn
        FROM TRASS.TRM_RES r
        JOIN TRASS.TRM_EXP e ON e.IDE_EXP = r.IDE_EXP
        JOIN TRASS.TRM_PLT plt ON plt.IDE_PLT = r.IDE_PLT
        LEFT JOIN TRASS.TRM_MOT_FAL mf ON mf.IDE_MOT_FAL = plt.IDE_MOT_FAL
        WHERE e.FEC_ING >= TO_DATE((:from_year - 2) || '-01-01', 'YYYY-MM-DD')
          AND plt.IDE_MOT_FAL IS NOT NULL
    )
    SELECT
        mv.NUM_EXP,
        mv.ANIO,
        mv.MES,
        mv.FEC_RES,
        mv.IDE_PRC,
        mv.DES_NOM_RZN,
        mv.DES_MAT_REC,
        mv.DES_FAL,
        mv.DEPARTAMENTO,
        mv.SALA,
        mv.DIAS,
        lr.IDE_MOT_FAL,
        lr.DES_MOT_FAL
    FROM TRASS.TRM_EXP_RES_X_AJ_MV mv
    LEFT JOIN last_res lr ON lr.NUM_EXP = mv.NUM_EXP AND lr.rn = 1
    WHERE mv.ANIO >= :from_year
"""

SQL_GSF_SUPERVISION = """
    SELECT
        ROWIDTOCHAR(ROWID) AS SOURCE_ID,
        ANO,
        IDE_EPS,
        FEC_EXPEDIENTE,
        FEC_DENUNCIA,
        INF_SUP_FEC_INI,
        INF_SUP_FEC_FIN,
        INF_SUP_FEC_PLAZO,
        FIN_SUP_FEC_INI,
        FIN_SUP_FEC_FIN,
        FIN_SUP_FEC_PLAZO,
        ESTADO
    FROM TRASS.GSF_EXPEDIENTE_SUPERVISION
    WHERE ANO >= :from_year
"""

SQL_GSF_FISCALIZACION = """
    SELECT
        ROWIDTOCHAR(ROWID) AS SOURCE_ID,
        ANO,
        IDE_EPS,
        FEC_INICIO,
        FEC_PLAZO,
        FEC_EVALUACION,
        ESTADO,
        NUMERO_MC_IMPUESTO,
        ESTADO_EVAL_MC,
        ANO_PAS,
        FEC_VENC_MAS_PROX,
        FECHA_ALERTA_90
    FROM TRASS.GSF_EXPEDIENTE_FISCALIZACION
    WHERE ANO >= :from_year
"""

SQL_GSF_MC_DETALLE = """
    SELECT
        ROWIDTOCHAR(m.ROWID) AS SOURCE_ID,
        m.ANO,
        m.NUMERO,
        m.PROCESO,
        m.IDE_PRC,
        m.TIPO_CONCEPTO,
        m.CODIGO_CONCEPTO,
        m.OBS_INICIAL,
        m.ESTADO,
        m.PLAZO,
        m.TIPO_DIA,
        m.FECHA_VENCIMIENTO,
        m.PLAZO_AMPLIA,
        m.FECHA_MAX_EMISION_RES,
        m.IND_ALERTA,
        m.IND_ALERTA_90,
        f.IDE_EPS AS IDE_EPS_SANCIONADA
    FROM TRASS.GSF_MC_DETALLE m
    LEFT JOIN TRASS.GSF_EXPEDIENTE_FISCALIZACION f
           ON f.ANO = m.ANO
          AND f.NUMERO = m.NUMERO
          AND f.PROCESO = m.PROCESO
          AND f.IDE_PRC = m.IDE_PRC
    WHERE m.ANO >= :from_year
"""

SQL_SUP_POS_CAB = """
    SELECT
        c.IDE_REG,
        c.IDE_PER,
        p.DES_PER,
        c.IDE_UNI,
        u.DES_UNI_CRT,
        c.FEC_PRO,
        c.TOT_EXP,
        c.SEL_EXP
    FROM TRASS.SUP_POS_CAB c
    JOIN TRASS.SUP_POS_PER p ON p.IDE_PER = c.IDE_PER
    LEFT JOIN TRASS.TRM_UNI u ON u.IDE_UNI = c.IDE_UNI
"""

SQL_SUP_POS_DET_AGG = """
    SELECT
        d.IDE_REG,
        NVL(d.DES_EPS, 'SIN EPS') AS DES_EPS,
        COUNT(*) AS TOTAL_DET,
        SUM(CASE WHEN NVL(d.IND_PRO, '0') IN ('1', 'S', 'SI') THEN 1 ELSE 0 END) AS PROCESADOS_DET,
        SUM(CASE WHEN NVL(d.IND_PRO, '0') IN ('1', 'S', 'SI') THEN 1 ELSE 0 END) AS SELECCIONADOS_DET
    FROM TRASS.SUP_POS_DET d
    GROUP BY d.IDE_REG, NVL(d.DES_EPS, 'SIN EPS')
"""

SQL_GSF_POI_HISTORICO = """
    SELECT
        a.ANO,
        a.MES,
        a.IDE_UNI,
        u.DES_UNI_CRT,
        a.IDE_PRC,
        SUM(NVL(a.NUM_EJECUTA, 0)) AS NUM_EJECUTA,
        SUM(NVL(a.NUM_POBLACIONA, 0)) AS NUM_POBLACIONA
    FROM TRASS.GSF_REG_ACTIVIDAD a
    LEFT JOIN TRASS.TRM_UNI u ON u.IDE_UNI = a.IDE_UNI
    WHERE a.ANO >= :from_year AND a.ANO <= 2025
    GROUP BY a.ANO, a.MES, a.IDE_UNI, u.DES_UNI_CRT, a.IDE_PRC
"""
