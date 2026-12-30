"""Modelos PostGIS para las 6 propuestas analíticas SUNASS (TRASS, GSF, SUP_POS, MEF).

Los códigos territoriales (UBIGEO, departamento_meta) y códigos de suministro
se almacenan como texto para preservar ceros a la izquierda.
"""

from __future__ import annotations

from django.contrib.gis.db import models


class TrassSyncRun(models.Model):
    MODULE_CHOICES = (
        ("trass", "Oracle TRASS"),
        ("gsf", "Oracle GSF"),
        ("sup_pos", "Oracle Supervisión Positiva"),
        ("poi", "Oracle POI Histórico"),
        ("mef_gasto", "MEF Gasto Saneamiento"),
        ("precompute", "Pre-cálculo Analítico"),
        ("demo", "Seed Demo"),
    )
    STATUS_CHOICES = (
        ("RUNNING", "En ejecución"),
        ("OK", "Completado"),
        ("ERROR", "Error"),
        ("SKIPPED", "Omitido"),
    )

    module = models.CharField(max_length=30, choices=MODULE_CHOICES, db_index=True)
    started_at = models.DateTimeField(auto_now_add=True, db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="RUNNING", db_index=True)
    rows_fetched = models.BigIntegerField(default=0)
    rows_upserted = models.BigIntegerField(default=0)
    params = models.JSONField(default=dict, blank=True)
    summary = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ("-started_at",)


# ---------------------------------------------------------------------------
# Catálogos maestros Oracle TRASS
# ---------------------------------------------------------------------------


class TrassUbigeo(models.Model):
    ide_ubi = models.BigIntegerField(primary_key=True)
    cod_ubi = models.CharField(max_length=6, db_index=True)
    des_dpt = models.CharField(max_length=80, blank=True)
    des_prv = models.CharField(max_length=80, blank=True)
    des_dst = models.CharField(max_length=80, blank=True)

    class Meta:
        indexes = [models.Index(fields=("des_dpt", "des_prv", "des_dst"))]


class TrassEps(models.Model):
    ide_prc = models.BigIntegerField(primary_key=True)
    num_doc_ide = models.CharField(max_length=30, blank=True)
    des_nom_rzn = models.CharField(max_length=255, db_index=True)
    des_dir_not = models.CharField(max_length=300, blank=True)
    ind_eps = models.CharField(max_length=5, blank=True)
    es_no_eps = models.BooleanField(default=False, db_index=True)
    grupo_matriz = models.CharField(max_length=120, db_index=True)
    ide_ubi = models.BigIntegerField(null=True, blank=True)

    class Meta:
        ordering = ("des_nom_rzn",)


class TrassTipoAsunto(models.Model):
    ide_tip_asu = models.IntegerField(primary_key=True)
    des_tip_asu = models.CharField(max_length=120)

    class Meta:
        ordering = ("ide_tip_asu",)


class TrassMateriaReclamo(models.Model):
    CATEGORIA_CHOICES = (
        ("OPERACIONAL", "Operacional / Infraestructura"),
        ("COMERCIAL", "Comercial / Facturación"),
        ("OTROS", "Otros"),
    )

    ide_mat_rec = models.CharField(max_length=10, primary_key=True)
    des_mat_rec = models.CharField(max_length=160)
    categoria_prop6 = models.CharField(
        max_length=20, choices=CATEGORIA_CHOICES, default="OTROS", db_index=True
    )

    class Meta:
        ordering = ("des_mat_rec",)


class TrassFallo(models.Model):
    ide_fal = models.IntegerField(primary_key=True)
    des_fal = models.CharField(max_length=100)
    es_reversion = models.BooleanField(default=False)
    es_nulidad = models.BooleanField(default=False)
    es_fundado = models.BooleanField(default=False)


class TrassMotivoFallo(models.Model):
    ide_mot_fal = models.IntegerField(primary_key=True)
    fallo = models.ForeignKey(
        TrassFallo, null=True, blank=True, on_delete=models.SET_NULL, related_name="motivos"
    )
    des_mot_fal = models.CharField(max_length=255)


class TrassUnidad(models.Model):
    ide_uni = models.IntegerField(primary_key=True)
    des_uni_crt = models.CharField(max_length=60)
    des_uni = models.CharField(max_length=200, blank=True)


# ---------------------------------------------------------------------------
# Núcleo operativo TRASS (Propuestas 1, 2, 3, 4 y 6)
# ---------------------------------------------------------------------------


class TrassSuministro(models.Model):
    ide_sum = models.BigIntegerField(primary_key=True)
    cod_sum = models.CharField(max_length=200, db_index=True)
    dir_sum = models.CharField(max_length=300, blank=True)
    ubigeo = models.ForeignKey(
        TrassUbigeo, null=True, blank=True, on_delete=models.SET_NULL, related_name="suministros"
    )
    cod_ubi = models.CharField(max_length=6, blank=True, db_index=True)
    geom = models.PointField(srid=4326, null=True, blank=True)
    geocode_status = models.CharField(max_length=30, default="pending", db_index=True)
    geocode_source = models.CharField(max_length=60, blank=True)

    class Meta:
        indexes = [models.Index(fields=("cod_ubi", "geocode_status"))]


class TrassExpediente(models.Model):
    ide_exp = models.BigIntegerField(primary_key=True)
    num_exp = models.CharField(max_length=40, db_index=True)
    fec_ing = models.DateTimeField(db_index=True)
    ind_ent_sal = models.CharField(max_length=1, default="1")
    tipo_asunto = models.ForeignKey(
        TrassTipoAsunto, null=True, blank=True, on_delete=models.SET_NULL, related_name="expedientes"
    )
    es_duplicado = models.BooleanField(default=False, db_index=True)
    suministro = models.ForeignKey(
        TrassSuministro, null=True, blank=True, on_delete=models.SET_NULL, related_name="expedientes"
    )
    cod_sum = models.CharField(max_length=200, blank=True, db_index=True)
    eps = models.ForeignKey(
        TrassEps, null=True, blank=True, on_delete=models.SET_NULL, related_name="expedientes"
    )
    ide_prc_acc = models.BigIntegerField(null=True, blank=True)
    acc_num_doc = models.CharField(max_length=30, blank=True)
    acc_nombre = models.CharField(max_length=255, blank=True)
    cod_ubi = models.CharField(max_length=6, blank=True, db_index=True)
    materia = models.ForeignKey(
        TrassMateriaReclamo,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="expedientes",
    )
    # Fechas de 1ra instancia EPS y reconsideración (TRM_REC)
    fec_ini_rec_eps = models.DateField(null=True, blank=True)
    fec_res_eps = models.DateField(null=True, blank=True)
    fec_not_eps = models.DateField(null=True, blank=True)
    fec_apelacion = models.DateField(null=True, blank=True)
    fec_ini_rec = models.DateField(null=True, blank=True)
    fec_res_rec = models.DateField(null=True, blank=True)
    fec_not_rec = models.DateField(null=True, blank=True)
    # Campos derivados para filtros rápidos
    anio_ing = models.SmallIntegerField(db_index=True)
    mes_ing = models.SmallIntegerField()
    semana_iso = models.CharField(max_length=8, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=("anio_ing", "cod_ubi")),
            models.Index(fields=("eps", "fec_ing")),
            models.Index(fields=("cod_sum", "fec_ing")),
            models.Index(fields=("cod_ubi", "semana_iso")),
        ]


class TrassMesReclamado(models.Model):
    ide_rec = models.BigIntegerField()
    expediente = models.ForeignKey(
        TrassExpediente, on_delete=models.CASCADE, related_name="meses_reclamados"
    )
    ide_prd = models.CharField(max_length=20, db_index=True)
    fec_ven_rec = models.DateField(null=True, blank=True)
    val_var_num = models.FloatField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("expediente", "ide_rec", "ide_prd"),
                name="unique_trass_mes_reclamado",
            )
        ]


class TrassResolucion(models.Model):
    num_exp = models.CharField(max_length=40, unique=True)
    expediente = models.ForeignKey(
        TrassExpediente, null=True, blank=True, on_delete=models.SET_NULL, related_name="resoluciones"
    )
    anio = models.SmallIntegerField(db_index=True)
    mes = models.SmallIntegerField()
    trimestre = models.SmallIntegerField()
    fec_res = models.DateField(null=True, blank=True, db_index=True)
    eps = models.ForeignKey(
        TrassEps, null=True, blank=True, on_delete=models.SET_NULL, related_name="resoluciones"
    )
    des_nom_rzn = models.CharField(max_length=255, blank=True)
    des_mat_rec = models.CharField(max_length=160, blank=True)
    materia = models.ForeignKey(
        TrassMateriaReclamo,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="resoluciones",
    )
    des_fal = models.CharField(max_length=100, db_index=True)
    es_reversion = models.BooleanField(default=False, db_index=True)
    es_nulidad = models.BooleanField(default=False)
    es_fundado = models.BooleanField(default=False)
    motivo_fallo = models.ForeignKey(
        TrassMotivoFallo, null=True, blank=True, on_delete=models.SET_NULL, related_name="resoluciones"
    )
    des_mot_fal = models.CharField(max_length=255, blank=True)
    departamento = models.CharField(max_length=80, blank=True, db_index=True)
    sala = models.CharField(max_length=80, blank=True, db_index=True)
    dias_tramite = models.FloatField(null=True, blank=True)
    dias_res_eps = models.FloatField(null=True, blank=True)
    dias_not_eps = models.FloatField(null=True, blank=True)
    cumple_plazo_eps = models.BooleanField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=("anio", "eps")),
            models.Index(fields=("fec_res", "eps")),
            models.Index(fields=("departamento", "anio")),
        ]


# ---------------------------------------------------------------------------
# Módulos GSF, Medidas Correctivas, Supervisión Positiva y POI (P4 y P5)
# ---------------------------------------------------------------------------


class GsfExpedienteSupervision(models.Model):
    source_id = models.CharField(max_length=80, unique=True)
    ano = models.SmallIntegerField(db_index=True)
    ide_eps = models.BigIntegerField(db_index=True)
    eps = models.ForeignKey(
        TrassEps, null=True, blank=True, on_delete=models.SET_NULL, related_name="supervisiones"
    )
    es_no_eps = models.BooleanField(default=False, db_index=True)
    fec_expediente = models.DateField(null=True, blank=True, db_index=True)
    fec_denuncia = models.DateField(null=True, blank=True)
    inf_sup_fec_ini = models.DateField(null=True, blank=True)
    inf_sup_fec_fin = models.DateField(null=True, blank=True)
    inf_sup_fec_plazo = models.DateField(null=True, blank=True)
    fin_sup_fec_ini = models.DateField(null=True, blank=True)
    fin_sup_fec_fin = models.DateField(null=True, blank=True)
    fin_sup_fec_plazo = models.DateField(null=True, blank=True)
    cumple_plazo_informe = models.BooleanField(null=True, blank=True)
    estado = models.CharField(max_length=80, blank=True, db_index=True)

    class Meta:
        indexes = [models.Index(fields=("ano", "ide_eps"))]


class GsfExpedienteFiscalizacion(models.Model):
    source_id = models.CharField(max_length=80, unique=True)
    ano = models.SmallIntegerField(db_index=True)
    ide_eps = models.BigIntegerField(db_index=True)
    eps = models.ForeignKey(
        TrassEps, null=True, blank=True, on_delete=models.SET_NULL, related_name="fiscalizaciones"
    )
    es_no_eps = models.BooleanField(default=False, db_index=True)
    fec_inicio = models.DateField(null=True, blank=True, db_index=True)
    fec_plazo = models.DateField(null=True, blank=True)
    fec_evaluacion = models.DateField(null=True, blank=True)
    estado = models.CharField(max_length=80, blank=True, db_index=True)
    numero_mc_impuesto = models.IntegerField(default=0)
    estado_eval_mc = models.CharField(max_length=80, blank=True)
    ano_pas = models.SmallIntegerField(null=True, blank=True)
    fec_venc_mas_prox = models.DateField(null=True, blank=True)
    fecha_alerta_90 = models.DateField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=("ano", "ide_eps"))]


class GsfMedidaCorrectiva(models.Model):
    """Medida Correctiva (espejo local de GSF_MC_DETALLE).

    Nota de llaves:
      - ``ide_prc`` / ``eps``: unidad SUNASS (ODS / Subdirección) que impone o monitorea la MC.
      - ``ide_eps`` / ``eps_sancionada``: EPS sancionada resuelta mediante cruce 1:1 con
        ``GSF_EXPEDIENTE_FISCALIZACION.IDE_EPS`` durante el ETL de solo lectura.
    """

    source_id = models.CharField(max_length=100, unique=True)
    ano = models.SmallIntegerField(db_index=True)
    numero = models.CharField(max_length=40, blank=True)
    proceso = models.CharField(max_length=80, blank=True)
    ide_prc = models.BigIntegerField(db_index=True)
    eps = models.ForeignKey(
        TrassEps, null=True, blank=True, on_delete=models.SET_NULL, related_name="medidas_correctivas"
    )
    ide_eps = models.BigIntegerField(null=True, blank=True, db_index=True)
    eps_sancionada = models.ForeignKey(
        TrassEps,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="medidas_correctivas_sancionadas",
    )
    tipo_concepto = models.CharField(max_length=120, blank=True)
    codigo_concepto = models.CharField(max_length=60, blank=True)
    obs_inicial = models.TextField(blank=True)
    estado = models.CharField(max_length=80, db_index=True)
    plazo = models.IntegerField(null=True, blank=True)
    tipo_dia = models.CharField(max_length=20, blank=True)
    fecha_vencimiento = models.DateField(null=True, blank=True, db_index=True)
    plazo_amplia = models.IntegerField(null=True, blank=True)
    fecha_max_emision_res = models.DateField(null=True, blank=True)
    ind_alerta = models.BooleanField(default=False, db_index=True)
    ind_alerta_90 = models.BooleanField(default=False, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=("ano", "estado")),
            models.Index(fields=("ide_prc", "estado")),
            models.Index(fields=("ide_eps", "estado")),
        ]


class SupPosCiclo(models.Model):
    ide_reg = models.BigIntegerField(primary_key=True)
    ide_per = models.IntegerField()
    des_per = models.CharField(max_length=40, db_index=True)
    unidad = models.ForeignKey(
        TrassUnidad, null=True, blank=True, on_delete=models.SET_NULL, related_name="sup_pos_ciclos"
    )
    des_uni_crt = models.CharField(max_length=60, blank=True)
    fec_pro = models.DateField(null=True, blank=True)
    tot_exp = models.IntegerField(default=0)
    sel_exp = models.IntegerField(default=0)


class SupPosDetalleEps(models.Model):
    ciclo = models.ForeignKey(SupPosCiclo, on_delete=models.CASCADE, related_name="detalles_eps")
    des_eps = models.CharField(max_length=200)
    eps = models.ForeignKey(
        TrassEps, null=True, blank=True, on_delete=models.SET_NULL, related_name="sup_pos_detalles"
    )
    total_det = models.IntegerField(default=0)
    seleccionados_det = models.IntegerField(default=0)
    procesados_det = models.IntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("ciclo", "des_eps"), name="unique_sup_pos_ciclo_eps")
        ]


class GsfPoiActividadHistorico(models.Model):
    ano = models.SmallIntegerField(db_index=True)
    mes = models.SmallIntegerField()
    unidad = models.ForeignKey(
        TrassUnidad, null=True, blank=True, on_delete=models.SET_NULL, related_name="poi_historico"
    )
    des_uni_crt = models.CharField(max_length=60, blank=True)
    eps = models.ForeignKey(
        TrassEps, null=True, blank=True, on_delete=models.SET_NULL, related_name="poi_historico"
    )
    num_ejecuta = models.IntegerField(default=0)
    num_poblaciona = models.BigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("ano", "mes", "des_uni_crt", "eps"),
                name="unique_gsf_poi_historico",
            )
        ]


# ---------------------------------------------------------------------------
# MEF Gasto Saneamiento (Propuesta 6 — esquema real 63 columnas)
# ---------------------------------------------------------------------------


class MefSaneamientoMensual(models.Model):
    ano_eje = models.SmallIntegerField(db_index=True)
    mes_eje = models.SmallIntegerField(db_index=True)  # 0 = marco PIA/PIM, 1..12 = devengado/girado
    cod_ubi = models.CharField(max_length=6, db_index=True)
    departamento_meta = models.CharField(max_length=2, db_index=True)
    departamento_meta_nombre = models.CharField(max_length=80, blank=True)
    departamento_ejecutora_nombre = models.CharField(max_length=80, blank=True)
    provincia_ejecutora_nombre = models.CharField(max_length=80, blank=True)
    distrito_ejecutora_nombre = models.CharField(max_length=80, blank=True)
    nivel_gobierno = models.CharField(max_length=2, db_index=True)  # E, R, M
    tipo_act_proy = models.CharField(max_length=2, db_index=True)  # 2=PROYECTO, 3=ACTIVIDAD
    pia = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    pim = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    certificado = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    devengado = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    girado = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    num_proyectos = models.IntegerField(default=0)
    archivo_fuente = models.CharField(max_length=120, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=(
                    "ano_eje",
                    "mes_eje",
                    "cod_ubi",
                    "departamento_meta",
                    "nivel_gobierno",
                    "tipo_act_proy",
                ),
                name="unique_mef_saneamiento_mensual",
            )
        ]
        indexes = [
            models.Index(fields=("ano_eje", "cod_ubi")),
            models.Index(fields=("ano_eje", "departamento_meta", "nivel_gobierno")),
        ]


class MefSaneamientoDistritalAnual(models.Model):
    ano_eje = models.SmallIntegerField(db_index=True)
    cod_ubi = models.CharField(max_length=6, db_index=True)
    departamento_meta = models.CharField(max_length=2, db_index=True)
    departamento_meta_nombre = models.CharField(max_length=80, blank=True)
    departamento_ejecutora_nombre = models.CharField(max_length=80, blank=True)
    provincia_ejecutora_nombre = models.CharField(max_length=80, blank=True)
    distrito_ejecutora_nombre = models.CharField(max_length=80, blank=True)
    nivel_gobierno = models.CharField(max_length=2, db_index=True)
    tipo_act_proy = models.CharField(max_length=2, db_index=True)
    pia = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    pim = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    certificado = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    devengado = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    girado = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    ultimo_mes_cargado = models.SmallIntegerField(default=0)
    num_proyectos = models.IntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=(
                    "ano_eje",
                    "cod_ubi",
                    "departamento_meta",
                    "nivel_gobierno",
                    "tipo_act_proy",
                ),
                name="unique_mef_saneamiento_anual",
            )
        ]
        indexes = [
            models.Index(fields=("ano_eje", "cod_ubi")),
            models.Index(fields=("ano_eje", "departamento_meta", "tipo_act_proy")),
        ]


# ---------------------------------------------------------------------------
# Tablas analíticas precalculadas (respuestas Rust < 50 ms)
# ---------------------------------------------------------------------------


class TrassFocoSemanalDistrito(models.Model):
    cod_ubi = models.CharField(max_length=6, db_index=True)
    semana_iso = models.CharField(max_length=8, db_index=True)
    fecha_inicio_semana = models.DateField(db_index=True)
    expedientes = models.IntegerField(default=0)
    suministros_unicos = models.IntegerField(default=0)
    media_12sem = models.FloatField(default=0.0)
    std_12sem = models.FloatField(default=0.0)
    z_score = models.FloatField(null=True, blank=True)
    es_alerta = models.BooleanField(default=False, db_index=True)
    materia_dominante = models.CharField(max_length=160, blank=True)
    eps_principal = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("cod_ubi", "semana_iso"),
                name="unique_trass_foco_semanal",
            )
        ]
        indexes = [
            models.Index(fields=("semana_iso", "es_alerta")),
            models.Index(fields=("fecha_inicio_semana", "cod_ubi")),
        ]


class TrassReincidenciaSuministro(models.Model):
    ventana_meses = models.SmallIntegerField(db_index=True)  # 12, 24 o 0 (histórico completo)
    eps = models.ForeignKey(
        TrassEps, on_delete=models.CASCADE, related_name="reincidencias"
    )
    cod_sum = models.CharField(max_length=200, db_index=True)
    dir_sum = models.CharField(max_length=300, blank=True)
    cod_ubi = models.CharField(max_length=6, blank=True, db_index=True)
    distrito = models.CharField(max_length=80, blank=True)
    n_expedientes = models.IntegerField(db_index=True)
    nivel_reincidencia = models.CharField(max_length=20, db_index=True)  # LEVE | CRONICO
    reincidencia_post_fundado = models.BooleanField(default=False, db_index=True)
    n_fundados_previos = models.IntegerField(default=0)
    tiene_duplicados = models.BooleanField(default=False, db_index=True)
    posible_acumulable = models.BooleanField(default=False, db_index=True)
    dias_promedio_entre_reclamos = models.FloatField(null=True, blank=True)
    materia_predominante = models.CharField(max_length=160, blank=True)
    ultimo_ingreso = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("ventana_meses", "eps", "cod_sum"),
                name="unique_trass_reincidencia_suministro",
            )
        ]
        indexes = [
            models.Index(fields=("ventana_meses", "nivel_reincidencia")),
            models.Index(fields=("ventana_meses", "reincidencia_post_fundado")),
        ]
