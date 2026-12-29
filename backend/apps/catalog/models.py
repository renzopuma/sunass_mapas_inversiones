from django.contrib.gis.db import models
from django.contrib.postgres.indexes import GistIndex

from apps.core.models import CentroPoblado


class SourceAsset(models.Model):
    STATUSES = (("RAW", "Raw"), ("PROCESSED", "Procesado"), ("FAILED", "Fallido"))

    source = models.CharField(max_length=100, db_index=True)
    product = models.CharField(max_length=180)
    version = models.CharField(max_length=100, blank=True)
    acquisition_date = models.DateField(null=True, blank=True)
    loaded_at = models.DateTimeField(auto_now_add=True)
    coverage = models.MultiPolygonField(srid=4326, null=True, blank=True)
    crs = models.CharField(max_length=80, blank=True)
    resolution = models.CharField(max_length=80, blank=True)
    size_bytes = models.BigIntegerField(null=True, blank=True)
    checksum = models.CharField(max_length=128, blank=True, db_index=True)
    license = models.CharField(max_length=300, blank=True)
    storage_uri = models.CharField(max_length=500)
    status = models.CharField(max_length=20, choices=STATUSES, default="RAW")
    process_version = models.CharField(max_length=100, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("source", "product", "version", "storage_uri"),
                name="unique_source_asset",
            )
        ]


class T2Geometry(models.Model):
    """Versioned canonical geometry for a T-v2 territorial node.

    GeoJSON remains an export/cache format.  Once a version is imported, this
    table is the authoritative read model for T2 N1/N1.5 (and optionally N2
    for legacy drill-down compatibility).
    """

    LEVELS = (
        ("t2-n1", "T2 N1"),
        ("t2-n1_5", "T2 N1.5"),
        ("t2-n2", "T2 N2 (compatibilidad)"),
    )

    level = models.CharField(max_length=20, choices=LEVELS, db_index=True)
    node_id = models.CharField(max_length=120, db_index=True)
    parent_node_id = models.CharField(max_length=120, null=True, blank=True, db_index=True)
    source_node_id = models.CharField(max_length=120, null=True, blank=True, db_index=True)
    geometry_version = models.CharField(max_length=100, db_index=True)
    geometry = models.MultiPolygonField(srid=4326)
    properties = models.JSONField(default=dict, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("level", "node_id", "-created_at")
        constraints = [
            models.UniqueConstraint(
                fields=("level", "node_id", "geometry_version"),
                name="unique_t2_geometry_version",
            ),
            models.UniqueConstraint(
                fields=("level", "node_id"),
                condition=models.Q(active=True),
                name="unique_t2_active_geometry",
            ),
            models.CheckConstraint(
                condition=models.Q(level__in=["t2-n1", "t2-n1_5", "t2-n2"]),
                name="t2_geometry_level_allowed",
            ),
            models.CheckConstraint(
                condition=~models.Q(node_id=""),
                name="t2_geometry_node_id_nonempty",
            ),
            models.CheckConstraint(
                condition=~models.Q(geometry_version=""),
                name="t2_geometry_version_nonempty",
            ),
        ]
        indexes = [
            models.Index(fields=("level", "active", "node_id"), name="t2geo_level_active_idx"),
            models.Index(fields=("geometry_version", "level"), name="t2geo_version_level_idx"),
            models.Index(fields=("level", "active", "parent_node_id"), name="t2geo_lvl_act_parent_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.level}:{self.node_id}@{self.geometry_version}"


class T2Version(models.Model):
    """Immutable input version for the original T2 hierarchy."""

    id = models.CharField(max_length=100, primary_key=True)
    zip_sha256 = models.CharField(max_length=64, db_index=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    umbrales = models.JSONField(default=dict)
    notas = models.TextField(blank=True)

    class Meta:
        db_table = "t2_version"


class T2Node(models.Model):
    """Original and strictly-derived geometry for one T2 node."""

    LEVELS = (
        ("macro", "Macro"),
        ("region", "Región"),
        ("n1", "N1"),
        ("n1_5", "N1.5"),
        ("n2", "N2"),
    )

    version = models.ForeignKey(T2Version, on_delete=models.CASCADE, db_column="version_id")
    id = models.CharField(max_length=160)
    nivel = models.CharField(max_length=10, choices=LEVELS)
    padre_id = models.CharField(max_length=160, null=True, blank=True)
    prof_origen = models.PositiveSmallIntegerField()
    es_terminal_promovido = models.BooleanField(default=False)
    # NULL solo en los N1.5 finales (D16): no tienen geometría en el ZIP; el resto conserva el WKB original.
    geom_original = models.MultiPolygonField(srid=4326, null=True, blank=True)
    geom = models.MultiPolygonField(srid=4326)
    propiedades = models.JSONField(default=dict)

    pk = models.CompositePrimaryKey("version_id", "nivel", "id")

    class Meta:
        db_table = "t2_nodo"
        indexes = [
            models.Index(fields=("version", "nivel", "padre_id"), name="t2nodo_parent_idx"),
            GistIndex(fields=("geom_original",), name="t2nodo_orig_gix"),
            GistIndex(fields=("geom",), name="t2nodo_geom_gix"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(nivel__in=["macro", "region", "n1", "n1_5", "n2"]),
                name="t2_nodo_nivel_allowed",
            ),
            models.CheckConstraint(
                condition=~models.Q(id=""),
                name="t2_nodo_id_nonempty",
            ),
        ]


class T2Leaf(models.Model):
    """Optional original Voronoi leaf geometries supplied by the runner."""

    version = models.ForeignKey(T2Version, on_delete=models.CASCADE, db_column="version_id")
    id_hoja = models.CharField(max_length=160)
    n2_id = models.CharField(max_length=160, null=True, blank=True)
    geom = models.MultiPolygonField(srid=4326)

    pk = models.CompositePrimaryKey("version_id", "id_hoja")

    class Meta:
        db_table = "t2_hoja"
        indexes = [
            models.Index(fields=("version", "n2_id"), name="t2hoja_n2_idx"),
            GistIndex(fields=("geom",), name="t2hoja_geom_gix"),
        ]


class T2CcppAssignment(models.Model):
    """One deterministic CCPP-to-N2 assignment for one input version."""

    METHODS = (("contiene", "Contiene"), ("vecindad", "Vecindad"))

    version = models.ForeignKey(T2Version, on_delete=models.CASCADE, db_column="version_id")
    ccpp_id = models.CharField(max_length=160)
    poblacion = models.BigIntegerField()
    categoria = models.CharField(max_length=32)
    hoja_id = models.CharField(max_length=160, null=True, blank=True)
    n2_id = models.CharField(max_length=160)
    n1_5_id = models.CharField(max_length=160)
    n1_id = models.CharField(max_length=160)
    metodo = models.CharField(max_length=12, choices=METHODS)
    distancia_m = models.FloatField(null=True, blank=True)

    pk = models.CompositePrimaryKey("version_id", "ccpp_id")

    class Meta:
        db_table = "t2_ccpp_asignacion"
        indexes = [
            models.Index(fields=("version", "n2_id"), name="t2ccpp_n2_idx"),
            models.Index(fields=("version", "n1_5_id"), name="t2ccpp_n15_idx"),
            models.Index(fields=("version", "n1_id"), name="t2ccpp_n1_idx"),
            models.Index(fields=("n1_5_id",), name="t2ccpp_only_n15_idx"),
            models.Index(fields=("n1_id",), name="t2ccpp_only_n1_idx"),
            models.Index(fields=("n2_id",), name="t2ccpp_only_n2_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(metodo__in=["contiene", "vecindad"]),
                name="t2ccpp_method_allowed",
            ),
            models.CheckConstraint(
                condition=models.Q(distancia_m__isnull=True) | models.Q(distancia_m__gte=0),
                name="t2ccpp_distance_nonnegative",
            ),
        ]


class TerritorialRainfallDaily(models.Model):
    """Daily rainfall aggregates published against a versioned T2 geometry.

    A missing value is represented by ``value_mm=None`` plus
    ``missing_reason``.  Zero is a measured/calculated value and is therefore
    intentionally distinct from missing data.
    """

    # La lluvia también se publica para nacional, macro y región (cálculo zonal directo por nivel).
    LEVELS = (
        ("t2-nacional", "Nivel Nacional T2"),
        ("t2-macro", "T2 macro"),
        ("t2-region", "T2 región"),
    ) + T2Geometry.LEVELS
    LEVEL_CODES = [code for code, _ in LEVELS]

    level = models.CharField(max_length=20, choices=LEVELS, db_index=True)
    node_id = models.CharField(max_length=120, db_index=True)
    parent_node_id = models.CharField(max_length=120, null=True, blank=True, db_index=True)
    observed_date = models.DateField(db_index=True)
    index_code = models.CharField(max_length=80, default="rainfall", db_index=True)
    product = models.CharField(max_length=180)
    product_version = models.CharField(max_length=100)
    source_asset = models.ForeignKey(
        SourceAsset,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="t2_rainfall_daily",
    )
    aggregation_scope = models.CharField(max_length=80, default="T2_GEOMETRY")
    value_mm = models.FloatField(null=True, blank=True)
    baseline = models.FloatField(null=True, blank=True)
    anomaly = models.FloatField(null=True, blank=True)
    # Variación relativa principal; ``anomaly`` queda como diferencia absoluta en mm/día.
    anomaly_pct = models.FloatField(null=True, blank=True)
    ratio = models.FloatField(null=True, blank=True)
    percentile = models.FloatField(null=True, blank=True)
    zscore = models.FloatField(null=True, blank=True)
    classification = models.CharField(max_length=80, blank=True)
    valid_area_pct = models.FloatField(null=True, blank=True)
    n_cells = models.PositiveIntegerField(null=True, blank=True)
    quality = models.CharField(max_length=80, blank=True)
    missing_reason = models.CharField(max_length=160, blank=True)
    data_as_of = models.DateTimeField(null=True, blank=True)
    formula_version = models.CharField(max_length=100)
    geometry_version = models.CharField(max_length=100, db_index=True)
    baseline_start = models.DateField(null=True, blank=True)
    baseline_end = models.DateField(null=True, blank=True)
    baseline_window_days = models.PositiveSmallIntegerField(null=True, blank=True)
    baseline_statistic = models.CharField(max_length=30, blank=True, default="")
    low_baseline_threshold_mm = models.FloatField(null=True, blank=True)
    baseline_product = models.CharField(max_length=180, blank=True, default="")
    mixed_product = models.BooleanField(default=False)
    # Área total del nodo (km², esférica equivalente); es el peso de la agregación
    # padre = media ponderada por área válida de los hijos (``valid_area_pct`` x ``area_km2``).
    area_km2 = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-observed_date", "level", "node_id")
        constraints = [
            models.UniqueConstraint(
                fields=(
                    "level",
                    "node_id",
                    "observed_date",
                    "index_code",
                    "product",
                    "product_version",
                    "aggregation_scope",
                    "geometry_version",
                ),
                name="unique_t2_rainfall_daily",
            ),
            models.CheckConstraint(
                condition=models.Q(level__in=["t2-nacional", "t2-macro", "t2-region", "t2-n1", "t2-n1_5", "t2-n2"]),
                name="t2_rainfall_level_allowed",
            ),
            models.CheckConstraint(
                condition=~models.Q(node_id=""),
                name="t2_rainfall_node_id_nonempty",
            ),
            models.CheckConstraint(
                condition=(models.Q(value_mm__isnull=False) | ~models.Q(missing_reason="")),
                name="t2_rainfall_missing_reason_required",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(valid_area_pct__isnull=True)
                    | models.Q(valid_area_pct__gte=0, valid_area_pct__lte=100)
                ),
                name="t2_rainfall_valid_area_pct_range",
            ),
            models.CheckConstraint(
                condition=models.Q(n_cells__isnull=True) | models.Q(n_cells__gte=0),
                name="t2_rainfall_n_cells_nonnegative",
            ),
        ]
        indexes = [
            models.Index(fields=("level", "observed_date", "index_code"), name="t2rain_level_date_idx"),
            models.Index(fields=("node_id", "observed_date"), name="t2rain_node_date_idx"),
            models.Index(fields=("product", "product_version", "observed_date"), name="t2rain_product_date_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.level}:{self.node_id}:{self.observed_date}:{self.index_code}"


class TerritorialRainfallForecast(models.Model):
    """Forecast rainfall aggregates published against a versioned T2 geometry.

    Strictly separated from ``TerritorialRainfallDaily`` (observed) so observed
    and forecast products never mix in the same table.
    """

    LEVELS = TerritorialRainfallDaily.LEVELS
    LEVEL_CODES = [code for code, _ in LEVELS]
    HORIZONS = (1, 3, 7, 15)
    INDEX_BY_HORIZON = {
        1: "rainfall_fcst01d",
        3: "rainfall_fcst03d",
        7: "rainfall_fcst07d",
        15: "rainfall_fcst15d",
    }

    level = models.CharField(max_length=20, choices=LEVELS, db_index=True)
    node_id = models.CharField(max_length=120, db_index=True)
    parent_node_id = models.CharField(max_length=120, null=True, blank=True, db_index=True)
    issue_date = models.DateField(db_index=True)
    issue_cycle = models.CharField(max_length=10, default="00Z")
    target_date = models.DateField(db_index=True)
    horizon_days = models.PositiveSmallIntegerField(db_index=True)
    index_code = models.CharField(max_length=80, db_index=True)
    model_name = models.CharField(max_length=120, db_index=True)
    model_version = models.CharField(max_length=100, default="open-data-v1")
    source_asset = models.ForeignKey(
        SourceAsset,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="t2_rainfall_forecasts",
    )
    geometry_version = models.CharField(max_length=100, db_index=True)
    value_mm = models.FloatField(null=True, blank=True)
    baseline = models.FloatField(null=True, blank=True)
    anomaly = models.FloatField(null=True, blank=True)
    anomaly_pct = models.FloatField(null=True, blank=True)
    ratio = models.FloatField(null=True, blank=True)
    classification = models.CharField(max_length=80, blank=True, default="")
    baseline_product = models.CharField(max_length=180, blank=True, default="")
    mixed_product = models.BooleanField(default=True)
    valid_area_pct = models.FloatField(null=True, blank=True)
    n_cells = models.PositiveIntegerField(null=True, blank=True)
    area_km2 = models.FloatField(null=True, blank=True)
    data_as_of = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-issue_date", "horizon_days", "level", "node_id")
        constraints = [
            models.UniqueConstraint(
                fields=(
                    "level",
                    "node_id",
                    "issue_date",
                    "issue_cycle",
                    "horizon_days",
                    "model_name",
                    "geometry_version",
                ),
                name="unique_t2_rainfall_forecast",
            ),
            models.CheckConstraint(
                condition=models.Q(level__in=["t2-nacional", "t2-macro", "t2-region", "t2-n1", "t2-n1_5", "t2-n2"]),
                name="t2_rain_fcst_level_allowed",
            ),
            models.CheckConstraint(
                condition=~models.Q(node_id=""),
                name="t2_rain_fcst_node_id_nonempty",
            ),
            models.CheckConstraint(
                condition=models.Q(horizon_days__in=[1, 3, 7, 15]),
                name="t2_rain_fcst_horizon_allowed",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(valid_area_pct__isnull=True)
                    | models.Q(valid_area_pct__gte=0, valid_area_pct__lte=100)
                ),
                name="t2_rain_fcst_valid_area_pct_range",
            ),
            models.CheckConstraint(
                condition=models.Q(n_cells__isnull=True) | models.Q(n_cells__gte=0),
                name="t2_rain_fcst_n_cells_nonnegative",
            ),
        ]
        indexes = [
            models.Index(fields=("level", "issue_date", "horizon_days"), name="t2fcst_level_issue_h_idx"),
            models.Index(fields=("node_id", "issue_date"), name="t2fcst_node_issue_idx"),
            models.Index(fields=("geometry_version", "issue_date", "model_name"), name="t2fcst_ver_issue_model_idx"),
        ]

    def __str__(self) -> str:
        return (
            f"{self.level}:{self.node_id}:{self.issue_date}:{self.issue_cycle}:"
            f"+{self.horizon_days}d:{self.model_name}"
        )


class IndicatorType(models.Model):
    code = models.CharField(max_length=80, unique=True)
    name = models.CharField(max_length=200)
    source = models.CharField(max_length=100)
    unit = models.CharField(max_length=50, blank=True)
    temporal_resolution = models.CharField(max_length=50, blank=True)
    spatial_resolution = models.CharField(max_length=100, blank=True)
    interpretation_scale = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)


class IndicatorValue(models.Model):
    centro_poblado = models.ForeignKey(CentroPoblado, on_delete=models.CASCADE, related_name="indicadores")
    indicator_type = models.ForeignKey(IndicatorType, on_delete=models.PROTECT, related_name="values")
    aggregation_scope = models.CharField(max_length=50, default="CENTRO_POBLADO")
    date = models.DateField(db_index=True)
    mean_value = models.FloatField()
    median_value = models.FloatField(null=True, blank=True)
    std_value = models.FloatField(null=True, blank=True)
    min_value = models.FloatField(null=True, blank=True)
    max_value = models.FloatField(null=True, blank=True)
    sample_count = models.PositiveIntegerField(null=True, blank=True)
    quality_flag = models.CharField(max_length=50, blank=True)
    confidence = models.FloatField(null=True, blank=True)
    source_asset = models.ForeignKey(SourceAsset, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("centro_poblado", "indicator_type", "aggregation_scope", "date"),
                name="unique_indicator_value_period",
            )
        ]
        indexes = [
            models.Index(fields=("indicator_type", "date")),
            models.Index(fields=("aggregation_scope", "date")),
        ]


class InterrupcionCarga(models.Model):
    """Bitácora de cada ejecución de ``import_t2_interrupciones`` (auditoría)."""

    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, default="RUNNING", db_index=True)
    source_url = models.CharField(max_length=500)
    import_version = models.CharField(max_length=40)
    params = models.JSONField(default=dict, blank=True)
    summary = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ("-started_at",)

    def __str__(self) -> str:
        return f"carga {self.pk} {self.status} {self.started_at:%Y-%m-%d %H:%M}"


class InterrupcionSector(models.Model):
    """Sector operacional con su geometría más reciente.

    En la capa fuente cada evento trae su propio polígono (y el polígono de un
    mismo sector cambia de un evento a otro).  Aquí se conserva **una** geometría
    por (EPS normalizada, clave de sector): la del evento con mayor
    ``fecha_inicio`` (desempate: mayor objectid).  Clave: ``COD:<cod_sector>`` o,
    si el evento no trae código (53 %), ``NOM:<nombre normalizado>``.
    """

    eps_normalizada = models.CharField(max_length=120, db_index=True)
    clave_sector = models.CharField(max_length=300)
    cod_sector = models.CharField(max_length=60, blank=True)
    nombre = models.CharField(max_length=255, blank=True)
    departamento = models.CharField(max_length=120, blank=True)
    provincia = models.CharField(max_length=120, blank=True)
    distrito = models.CharField(max_length=120, blank=True)
    geometry = models.MultiPolygonField(srid=4326, null=True, blank=True)
    geometry_objectid = models.BigIntegerField(null=True, blank=True)
    geometry_event_start = models.DateTimeField(null=True, blank=True)
    geometry_simplify_deg = models.FloatField(null=True, blank=True)
    geometry_fetched_at = models.DateTimeField(null=True, blank=True)
    # Verificación geográfica (verificar_geo_sectores_interrupciones); ver SectorGeoRevision.
    GEOMETRIA_ESTADOS = (
        ("no_verificada", "Aún no verificada contra límites de referencia"),
        ("ok", "Polígono vigente consistente con el territorio declarado"),
        ("corregida_por_evento_anterior", "Polígono reemplazado por el de un evento anterior consistente"),
        ("no_confiable", "Ningún polígono es consistente: se excluye de la asignación espacial"),
        ("sin_geometria", "Sector sin polígono"),
    )
    geometria_estado = models.CharField(
        max_length=32, choices=GEOMETRIA_ESTADOS, default="no_verificada", db_index=True
    )
    geometria_metodo = models.CharField(max_length=60, blank=True)
    geometria_referencia = models.CharField(max_length=200, blank=True)
    geometria_verificada_at = models.DateTimeField(null=True, blank=True)
    geometria_ultimo_evento_evaluado = models.BigIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("eps_normalizada", "clave_sector")
        constraints = [
            models.UniqueConstraint(
                fields=("eps_normalizada", "clave_sector"), name="unique_interrupcion_sector"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.eps_normalizada}:{self.clave_sector}"


class InterrupcionServicio(models.Model):
    """Evento de interrupción del servicio de agua/alcantarillado (SUNASS).

    ``impacto_conexiones_hora`` = conexiones afectadas x duración (horas).  La
    fuente solo trae conexiones: no es uso-hora ni usuarios-hora.
    """

    objectid = models.BigIntegerField(unique=True)
    globalid = models.CharField(max_length=60, unique=True)
    codigo = models.CharField(max_length=120, blank=True)
    ods = models.CharField(max_length=120, blank=True)

    eps_raw = models.CharField(max_length=255, blank=True)
    eps_normalizada = models.CharField(max_length=120, null=True, blank=True, db_index=True)
    departamento = models.CharField(max_length=120, blank=True)
    provincia = models.CharField(max_length=120, blank=True)
    distrito = models.CharField(max_length=120, blank=True)
    localidad = models.CharField(max_length=255, blank=True)
    sector_nombre = models.CharField(max_length=255, blank=True)
    cod_sector = models.CharField(max_length=60, blank=True)
    sector = models.ForeignKey(
        InterrupcionSector, null=True, blank=True, on_delete=models.SET_NULL, related_name="eventos"
    )

    conexiones_afectadas = models.BigIntegerField(null=True, blank=True)
    tipo = models.CharField(max_length=12, null=True, blank=True, db_index=True)
    servicio = models.CharField(max_length=20, null=True, blank=True)
    motivo_raw = models.CharField(max_length=300, blank=True)
    detalle_motivo = models.TextField(blank=True)
    clasificacion_raw = models.CharField(max_length=300, blank=True)
    categoria_motivo = models.CharField(max_length=40, db_index=True)

    fecha_inicio = models.DateTimeField(db_index=True)
    fecha_fin_estimada = models.DateTimeField(null=True, blank=True)
    fecha_registro = models.DateTimeField(null=True, blank=True)
    situacion = models.CharField(max_length=40, db_index=True)
    estado = models.SmallIntegerField(null=True, blank=True)
    fuente = models.CharField(max_length=120, blank=True)
    verificado = models.BooleanField(default=False)

    horas_reportadas = models.FloatField(null=True, blank=True)
    duracion_horas = models.FloatField(null=True, blank=True)
    duracion_abierta = models.BooleanField(default=False, db_index=True)
    impacto_conexiones_hora = models.FloatField(null=True, blank=True)
    calidad_flags = models.JSONField(default=list, blank=True)
    derivado_at = models.DateTimeField(null=True, blank=True)

    source_created_at = models.DateTimeField(null=True, blank=True)
    source_last_edit = models.DateTimeField(null=True, blank=True, db_index=True)
    source_url = models.CharField(max_length=500, blank=True)
    downloaded_at = models.DateTimeField(null=True, blank=True)
    import_version = models.CharField(max_length=40, blank=True)
    carga = models.ForeignKey(
        InterrupcionCarga, null=True, blank=True, on_delete=models.SET_NULL, related_name="eventos"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-fecha_inicio", "objectid")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(conexiones_afectadas__isnull=True) | models.Q(conexiones_afectadas__gte=0),
                name="interrupcion_conexiones_nonneg",
            ),
            models.CheckConstraint(
                condition=models.Q(duracion_horas__isnull=True) | models.Q(duracion_horas__gte=0),
                name="interrupcion_duracion_nonneg",
            ),
        ]
        indexes = [
            models.Index(fields=("eps_normalizada", "fecha_inicio"), name="interr_eps_inicio_idx"),
            models.Index(fields=("sector", "fecha_inicio"), name="interr_sector_inicio_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.objectid} {self.eps_normalizada or self.eps_raw} {self.fecha_inicio:%Y-%m-%d}"


class SectorConciliacion(models.Model):
    """Resultado de conciliar un sector de interrupciones con las unidades T2.

    Una fila por sector (con o sin geometría).  Marca, no fuerza: el estado y las
    banderas explican por qué un sector queda sin asignar o con asignación débil.
    Las fracciones se calculan en un CRS métrico de área igual (ver
    ``apps.catalog.conciliacion_interrupciones``).
    """

    ESTADOS = (
        ("asignado", "Asignado por mayor solape"),
        ("sin_solape", "Sin solape con T2 (fuera de territorio)"),
        ("sin_geometria", "Sector sin polígono"),
        ("geometria_degenerada", "Polígono sin área tras reparación"),
        ("geometria_no_confiable", "Polígono descartado por la verificación geográfica"),
    )

    sector = models.OneToOneField(
        InterrupcionSector, on_delete=models.CASCADE, related_name="conciliacion"
    )
    estado = models.CharField(max_length=24, choices=ESTADOS, db_index=True)
    geometry_version = models.CharField(max_length=100, blank=True)
    buffer_m = models.FloatField(default=0)
    umbral_dominante = models.FloatField(default=0.8)
    area_sector_m2 = models.FloatField(null=True, blank=True)
    geometria_corregida = models.BooleanField(default=False)

    n1_node_id = models.CharField(max_length=120, blank=True, db_index=True)
    n1_5_node_id = models.CharField(max_length=120, blank=True, db_index=True)
    region = models.CharField(max_length=80, blank=True, db_index=True)
    fraccion_dominante_n1 = models.FloatField(null=True, blank=True)
    fraccion_dominante_n1_5 = models.FloatField(null=True, blank=True)
    fraccion_cubierta = models.FloatField(null=True, blank=True)
    n_unidades_n1 = models.PositiveSmallIntegerField(default=0)
    n_unidades_n1_5 = models.PositiveSmallIntegerField(default=0)
    n1_padre_del_n1_5 = models.CharField(max_length=120, blank=True)
    n1_coherente = models.BooleanField(null=True, blank=True)
    departamento_discrepa = models.BooleanField(null=True, blank=True)
    flags = models.JSONField(default=list, blank=True)
    calculado_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("sector_id",)

    def __str__(self) -> str:
        return f"{self.sector_id} {self.estado} {self.n1_5_node_id}"


class SectorUnidadT2(models.Model):
    """Tabla puente sector -> unidad T2 (N1 y N1.5) con el solape medido.

    Una fila por (sector, nivel, unidad) cuyo solape supera el umbral mínimo.
    ``es_principal`` marca la unidad de mayor solape (desempate: ``node_id``
    ascendente); el impacto de conexiones se asigna completo a esa unidad.
    Las fracciones son columnas de apoyo (sensibilidad), no reparto de impacto.
    """

    NIVELES = (("t2-n1", "T2 N1"), ("t2-n1_5", "T2 N1.5"))

    sector = models.ForeignKey(InterrupcionSector, on_delete=models.CASCADE, related_name="unidades_t2")
    nivel = models.CharField(max_length=20, choices=NIVELES, db_index=True)
    node_id = models.CharField(max_length=120, db_index=True)
    geometry_version = models.CharField(max_length=100, blank=True)
    buffer_m = models.FloatField(default=0)
    area_solape_m2 = models.FloatField()
    fraccion_del_sector = models.FloatField()
    fraccion_de_la_unidad = models.FloatField()
    rango = models.PositiveSmallIntegerField()
    es_principal = models.BooleanField(default=False)

    class Meta:
        ordering = ("sector_id", "nivel", "rango")
        constraints = [
            models.UniqueConstraint(fields=("sector", "nivel", "node_id"), name="unique_sector_unidad_t2"),
            models.UniqueConstraint(
                fields=("sector", "nivel"),
                condition=models.Q(es_principal=True),
                name="unique_sector_unidad_t2_principal",
            ),
            models.CheckConstraint(
                condition=models.Q(nivel__in=["t2-n1", "t2-n1_5"]), name="sector_unidad_t2_nivel_allowed"
            ),
            models.CheckConstraint(
                condition=models.Q(area_solape_m2__gt=0), name="sector_unidad_t2_area_positiva"
            ),
        ]
        indexes = [
            models.Index(fields=("nivel", "node_id", "es_principal"), name="sut2_nivel_nodo_princ_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.sector_id}->{self.nivel}:{self.node_id} {'*' if self.es_principal else ''}"


class SectorGeoRevision(models.Model):
    """Auditoría de la verificación geográfica de un sector de interrupciones.

    Guarda la geometría original (la que había antes de corregir o de marcar el
    sector como no confiable) para poder revertir.  Aditiva: no toca T2.
    """

    sector = models.ForeignKey(InterrupcionSector, on_delete=models.CASCADE, related_name="geo_revisiones")
    estado_resultante = models.CharField(max_length=32)
    metodo = models.CharField(max_length=60)
    motivo = models.TextField()
    referencia = models.CharField(max_length=200, blank=True)
    umbral = models.FloatField(default=0.5)
    geometria_original = models.MultiPolygonField(srid=4326, null=True, blank=True)
    objectid_original = models.BigIntegerField(null=True, blank=True)
    event_start_original = models.DateTimeField(null=True, blank=True)
    simplify_deg_original = models.FloatField(null=True, blank=True)
    estado_original = models.CharField(max_length=32, blank=True)
    objectid_nuevo = models.BigIntegerField(null=True, blank=True)
    detalle = models.JSONField(default=dict, blank=True)
    creada_at = models.DateTimeField(auto_now_add=True)
    revertida_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("sector_id", "-id")

    def __str__(self) -> str:
        return f"{self.sector_id} {self.estado_resultante}"


class InterrupcionImpactoSaneado(models.Model):
    """Saneamiento (aditivo y reversible) del impacto conexiones x duración de un evento.

    1:1 con ``InterrupcionServicio``: el dato crudo (``conexiones_afectadas``, ``duracion_horas``,
    ``impacto_conexiones_hora``) no se toca; aquí viven las columnas derivadas por
    ``apps.catalog.interrupciones_saneamiento`` (``sanear_impacto_interrupciones``).  Limpiar la tabla
    (``--limpiar``) o revertir la migración 0006 deja el crudo exactamente igual.  Solo hay conexiones:
    nunca se mezclan con unidades de uso.  Las columnas ``*_sens`` guardan la variante con otros umbrales
    (sensibilidad) calculada en la misma corrida.
    """

    VIGENCIAS = (
        ("cerrado", "Servicio restablecido"),
        ("activo_vigente", "Interrumpido con edad plausible"),
        ("abierto_antiguo", "Interrumpido sin cerrar y con edad implausible"),
        ("programado_futuro", "Inicio posterior a la fecha de referencia"),
    )
    CALIDADES_CONEXIONES = (
        ("ok", "Dentro de lo plausible"),
        ("atipica_alta", "Supera el tope plausible"),
        ("nula", "Sin dato"),
        ("sin_referencia", "Sin referencia para evaluar"),
    )
    CALIDADES_IMPACTO = (
        ("completo", "Conexiones y duración saneadas"),
        ("parcial_sin_conexiones", "Falta conexiones"),
        ("parcial_sin_duracion", "Falta duración plausible"),
        ("excluido_atipico", "Conexiones atípicas"),
        ("excluido_geo_no_confiable", "Sector con geometría no confiable (solo ranking por EPS)"),
        ("duplicado", "Duplicado de otro evento canónico"),
    )

    evento = models.OneToOneField(InterrupcionServicio, on_delete=models.CASCADE, related_name="saneado")
    version_reglas = models.CharField(max_length=40, db_index=True)
    params = models.JSONField(default=dict, blank=True)
    ahora_ref = models.DateTimeField()

    vigencia = models.CharField(max_length=20, choices=VIGENCIAS, db_index=True)
    edad_dias = models.FloatField()
    calidad_conexiones = models.CharField(max_length=20, choices=CALIDADES_CONEXIONES, db_index=True)
    conexiones_saneadas = models.BigIntegerField(null=True, blank=True)
    conexiones_acotadas = models.BigIntegerField(null=True, blank=True)
    tope_conexiones = models.FloatField(null=True, blank=True)
    duracion_saneada_h = models.FloatField(null=True, blank=True)
    impacto_saneado_conexiones_hora = models.FloatField(null=True, blank=True)
    impacto_acotado_conexiones_hora = models.FloatField(null=True, blank=True)
    calidad_impacto = models.CharField(max_length=30, choices=CALIDADES_IMPACTO, db_index=True)
    apto_ranking_eps = models.BooleanField(default=False)
    apto_ranking_espacial = models.BooleanField(default=False)

    es_duplicado = models.BooleanField(default=False)
    duplicado_de = models.BigIntegerField(null=True, blank=True, help_text="objectid del evento canónico")
    evento_clave = models.CharField(max_length=200, blank=True, db_index=True)
    n_filas_evento = models.PositiveIntegerField(default=1)
    es_canonico_evento = models.BooleanField(default=True)
    sector_geo_no_confiable = models.BooleanField(default=False)
    flags = models.JSONField(default=list, blank=True)

    # Variante de sensibilidad (otro umbral de atípico y otra vigencia máxima).
    vigencia_sens = models.CharField(max_length=20, blank=True)
    calidad_conexiones_sens = models.CharField(max_length=20, blank=True)
    conexiones_saneadas_sens = models.BigIntegerField(null=True, blank=True)
    duracion_saneada_sens_h = models.FloatField(null=True, blank=True)
    impacto_saneado_sens_conexiones_hora = models.FloatField(null=True, blank=True)
    calidad_impacto_sens = models.CharField(max_length=30, blank=True)

    calculado_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("evento_id",)
        constraints = [
            models.CheckConstraint(
                condition=models.Q(impacto_saneado_conexiones_hora__isnull=True)
                | models.Q(impacto_saneado_conexiones_hora__gte=0),
                name="impacto_saneado_nonneg",
            ),
            models.CheckConstraint(
                condition=models.Q(vigencia__in=["cerrado", "activo_vigente", "abierto_antiguo", "programado_futuro"]),
                name="impacto_saneado_vigencia_allowed",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.evento_id} {self.vigencia} {self.calidad_impacto}"
