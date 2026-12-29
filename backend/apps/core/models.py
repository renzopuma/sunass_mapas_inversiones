"""Modelos territoriales, sociales y de inversiones.

Los códigos se almacenan como texto: UBIGEO y los códigos censales pueden
contener ceros a la izquierda y no deben convertirse en números.
"""

from __future__ import annotations

from django.contrib.gis.db import models
from django.db.models import Q


class AdministrativeUnit(models.Model):
    LEVELS = (
        ("DEPARTMENT", "Departamento"),
        ("PROVINCE", "Provincia"),
        ("DISTRICT", "Distrito"),
    )

    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=180)
    level = models.CharField(max_length=20, choices=LEVELS, db_index=True)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    geometry = models.MultiPolygonField(srid=4326, null=True, blank=True)

    class Meta:
        ordering = ("level", "name")
        indexes = [models.Index(fields=("level", "name"))]

    def __str__(self) -> str:
        return f"{self.name} ({self.level})"


class Cuenca(models.Model):
    codigo_hydrosheds = models.CharField(max_length=100, unique=True, db_index=True)
    nombre = models.CharField(max_length=255, blank=True)
    nivel = models.PositiveSmallIntegerField(null=True, blank=True)
    demanda_futura = models.FloatField(null=True, blank=True)
    oferta_futura = models.FloatField(null=True, blank=True)
    demand_cls = models.PositiveSmallIntegerField(null=True, blank=True)
    supply_cls = models.PositiveSmallIntegerField(null=True, blank=True)
    bivar_cls = models.PositiveSmallIntegerField(null=True, blank=True, db_index=True)
    geometry = models.MultiPolygonField(srid=4326, null=True, blank=True)

    def __str__(self) -> str:
        return self.nombre or self.codigo_hydrosheds


class CentroPoblado(models.Model):
    TYPES = (("URBANO", "Urbano"), ("RURAL", "Rural"))

    codigo_inei = models.CharField(max_length=50, unique=True, db_index=True)
    nombre = models.CharField(max_length=200)
    tipo = models.CharField(max_length=10, choices=TYPES, null=True, blank=True)
    departamento = models.ForeignKey(
        AdministrativeUnit,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="centros_departamento",
        limit_choices_to={"level": "DEPARTMENT"},
    )
    provincia = models.ForeignKey(
        AdministrativeUnit,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="centros_provincia",
        limit_choices_to={"level": "PROVINCE"},
    )
    distrito = models.ForeignKey(
        AdministrativeUnit,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="centros_distrito",
        limit_choices_to={"level": "DISTRICT"},
    )
    ubigeo = models.CharField(max_length=10, blank=True, db_index=True)
    cuenca = models.ForeignKey(
        Cuenca,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="centros_poblados",
    )
    geometry = models.PointField(srid=4326, geography=True, null=True, blank=True)
    # Geometría de representación territorial. El punto original se conserva
    # siempre; esta geometría puede ser una unión de manzanas o un proxy.
    coverage = models.MultiPolygonField(srid=4326, null=True, blank=True)
    GEOMETRY_METHODS = (
        ("point_only", "Solo punto"),
        ("manzana_union", "Unión de manzanas censales"),
        ("voronoi_proxy", "Proxy Voronoi"),
    )
    geometry_method = models.CharField(
        max_length=30, choices=GEOMETRY_METHODS, default="point_only", db_index=True
    )
    geometry_source = models.URLField(max_length=500, blank=True)
    poblacion = models.PositiveIntegerField(null=True, blank=True)
    viviendas = models.PositiveIntegerField(null=True, blank=True)
    altitud_msnm = models.FloatField(null=True, blank=True)
    fuente = models.CharField(max_length=180, default="INEI", blank=True)
    anio_referencia = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("nombre", "codigo_inei")
        indexes = [
            models.Index(fields=("ubigeo", "nombre")),
            models.Index(fields=("departamento", "provincia", "distrito")),
        ]

    def __str__(self) -> str:
        return f"{self.nombre} ({self.codigo_inei})"


class CentroPobladoCenso2017(models.Model):
    """Perfil agregado del Censo 2017 con denominadores auditables."""

    centro_poblado = models.OneToOneField(
        CentroPoblado, on_delete=models.CASCADE, related_name="censo_2017"
    )
    anio_censo = models.PositiveSmallIntegerField(default=2017)
    nivel_geografico = models.CharField(max_length=40)
    viviendas_ocupantes_presentes = models.PositiveIntegerField(null=True, blank=True)
    hogares_particulares_ocupantes_presentes = models.PositiveIntegerField(null=True, blank=True)
    poblacion_censada = models.PositiveIntegerField(null=True, blank=True)
    viviendas_agua_respuesta = models.PositiveIntegerField(null=True, blank=True)
    viviendas_continuidad_respuesta = models.PositiveIntegerField(null=True, blank=True)
    viviendas_saneamiento_respuesta = models.PositiveIntegerField(null=True, blank=True)
    hogares_nbi_evaluables = models.PositiveIntegerField(null=True, blank=True)
    personas_25mas_educacion_respuesta = models.PositiveIntegerField(null=True, blank=True)

    agua_red_publica_pct = models.FloatField(null=True, blank=True)
    agua_red_publica_dentro_pct = models.FloatField(null=True, blank=True)
    agua_red_publica_fuera_pct = models.FloatField(null=True, blank=True)
    agua_pilon_pct = models.FloatField(null=True, blank=True)
    agua_fuera_red_pct = models.FloatField(null=True, blank=True)
    agua_servicio_diario_pct = models.FloatField(null=True, blank=True)
    desague_red_publica_pct = models.FloatField(null=True, blank=True)
    saneamiento_alternativo_pct = models.FloatField(null=True, blank=True)
    sin_disposicion_sanitaria_pct = models.FloatField(null=True, blank=True)

    nbi_poblacion_al_menos_una_pct = models.FloatField(null=True, blank=True)
    # Conteo bruto de la capa NBI de manzanas; no es un porcentaje.
    # La suma nacional de manzanas puede superar 2.1 mil millones; se conserva
    # como entero grande para evitar desbordamientos durante la agregación.
    nbi_poblacion_manzanas = models.PositiveBigIntegerField(null=True, blank=True)
    nbi_manzanas_count = models.PositiveIntegerField(null=True, blank=True)
    nbi_poblacion_dos_o_mas_pct = models.FloatField(null=True, blank=True)
    nbi_hogares_vivienda_inadecuada_pct = models.FloatField(null=True, blank=True)
    nbi_hogares_hacinamiento_pct = models.FloatField(null=True, blank=True)
    nbi_hogares_saneamiento_pct = models.FloatField(null=True, blank=True)
    nbi_hogares_inasistencia_escolar_pct = models.FloatField(null=True, blank=True)
    nbi_hogares_dependencia_economica_pct = models.FloatField(null=True, blank=True)
    educacion_promedio_anios_25mas = models.FloatField(null=True, blank=True)
    educacion_baja_25mas_pct = models.FloatField(null=True, blank=True)

    distribucion_agua = models.JSONField(default=dict, blank=True)
    distribucion_servicio_higienico = models.JSONField(default=dict, blank=True)
    raw_variables = models.JSONField(default=dict, blank=True)
    fuente = models.URLField(max_length=500, blank=True)
    fecha_carga = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Perfil Censo 2017"
        verbose_name_plural = "Perfiles Censo 2017"
        constraints = [
            models.CheckConstraint(
                condition=Q(anio_censo=2017), name="censo_profile_year_2017"
            )
        ]


class ManzanaNBI2017(models.Model):
    """Manzana censal 2017 publicada por el INEI para reconstruir CCPP urbanos."""

    codigo_manzana = models.CharField(max_length=100, unique=True)
    ubigeo = models.CharField(max_length=10, db_index=True)
    codigo_ccpp = models.CharField(max_length=50, db_index=True)
    poblacion_nbi = models.PositiveIntegerField(null=True, blank=True)
    geometry = models.GeometryField(srid=4326)
    fuente = models.URLField(max_length=500, blank=True)
    fecha_carga = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=("ubigeo", "codigo_ccpp"))]


class InvestmentSyncRun(models.Model):
    class Status(models.TextChoices):
        RUNNING = "RUNNING", "En ejecución"
        SUCCESS = "SUCCESS", "Correcta"
        FAILED = "FAILED", "Fallida"
        PARTIAL_FAILURE = "PARTIAL_FAILURE", "Fallo parcial"

    STATUS = Status.choices

    resource_id = models.CharField(max_length=100)
    scope_key = models.CharField(max_length=64, db_index=True)
    filters = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default="RUNNING")
    api_total = models.PositiveIntegerField(null=True, blank=True)
    records_received = models.PositiveIntegerField(default=0)
    records_synced = models.PositiveIntegerField(default=0)
    records_without_cui = models.PositiveIntegerField(default=0)
    duplicates_removed = models.PositiveIntegerField(default=0)
    inserted = models.PositiveIntegerField(default=0)
    updated = models.PositiveIntegerField(default=0)
    reactivated = models.PositiveIntegerField(default=0)
    unchanged = models.PositiveIntegerField(default=0)
    deactivated = models.PositiveIntegerField(default=0)
    error_message = models.TextField(blank=True)

    @property
    def notes(self) -> str:
        return self.error_message

    @notes.setter
    def notes(self, value: str) -> None:
        self.error_message = value

    class Meta:
        ordering = ("-started_at",)


class InvestmentProject(models.Model):
    scope_key = models.CharField(max_length=64, db_index=True)
    codigo_inversion = models.CharField(max_length=100, db_index=True)
    codigo_snip = models.CharField(max_length=100, blank=True)
    nombre = models.CharField(max_length=500, blank=True)
    descripcion = models.TextField(blank=True)
    nivel = models.CharField(max_length=20, blank=True, db_index=True)
    entidad = models.CharField(max_length=300, blank=True)
    funcion = models.CharField(max_length=180, blank=True, db_index=True)
    sector = models.CharField(max_length=100, blank=True)
    subsector = models.CharField(max_length=100, blank=True)
    tipo_intervencion = models.CharField(max_length=150, blank=True)
    estado = models.CharField(max_length=150, blank=True, db_index=True)
    departamento = models.CharField(max_length=120, blank=True, db_index=True)
    provincia = models.CharField(max_length=120, blank=True, db_index=True)
    distrito = models.CharField(max_length=120, blank=True, db_index=True)
    ubigeo = models.CharField(max_length=10, blank=True, db_index=True)
    latitud = models.FloatField(null=True, blank=True)
    longitud = models.FloatField(null=True, blank=True)
    geometry = models.GeometryField(srid=4326, null=True, blank=True)
    presupuesto_planificado = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    presupuesto_ejecutado = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    costo_actualizado = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    avance_ejecucion = models.FloatField(null=True, blank=True)
    fecha_inicio = models.DateField(null=True, blank=True)
    fecha_fin = models.DateField(null=True, blank=True)
    active = models.BooleanField(default=True, db_index=True)
    payload_hash = models.CharField(max_length=64)
    raw_payload = models.JSONField(default=dict)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_run = models.ForeignKey(
        InvestmentSyncRun, null=True, blank=True, on_delete=models.SET_NULL, related_name="projects"
    )
    centros_poblados = models.ManyToManyField(
        CentroPoblado, through="ProjectCentroPoblado", related_name="proyectos"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("scope_key", "codigo_inversion"), name="unique_investment_scope_cui"
            )
        ]
        indexes = [
            models.Index(fields=("scope_key", "active")),
            models.Index(fields=("departamento", "provincia", "distrito")),
            models.Index(fields=("active", "departamento")),
            models.Index(fields=("active", "latitud", "longitud")),
        ]
        ordering = ("codigo_inversion",)

    def __str__(self) -> str:
        return f"{self.codigo_inversion} · {self.nombre}"


class ProjectCentroPoblado(models.Model):
    RELATION_TYPES = (
        ("BENEFICIARIO_EXPLICITO", "Beneficiario explícito"),
        ("GEOMETRIA", "Geometría"),
        ("PROXIMIDAD", "Proximidad"),
        ("AREA_INFLUENCIA", "Área de influencia estimada"),
    )

    project = models.ForeignKey(InvestmentProject, on_delete=models.CASCADE)
    centro_poblado = models.ForeignKey(CentroPoblado, on_delete=models.CASCADE)
    relation_type = models.CharField(max_length=30, choices=RELATION_TYPES)
    distance_m = models.FloatField(null=True, blank=True)
    confidence = models.FloatField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("project", "centro_poblado", "relation_type"),
                name="unique_project_cp_relation",
            )
        ]


class InvestmentChange(models.Model):
    CHANGE_TYPES = (
        ("inserted", "Insertada"),
        ("updated", "Actualizada"),
        ("reactivated", "Reactivada"),
        ("deactivated", "Desactivada"),
    )

    run = models.ForeignKey(InvestmentSyncRun, on_delete=models.CASCADE, related_name="changes")
    project = models.ForeignKey(InvestmentProject, on_delete=models.CASCADE, related_name="changes")
    change_type = models.CharField(max_length=20, choices=CHANGE_TYPES)
    previous_hash = models.CharField(max_length=64, null=True, blank=True)
    new_hash = models.CharField(max_length=64, null=True, blank=True)
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-changed_at",)


class TerritorialIndicator(models.Model):
    """Métricas hidro-ambientales y socio-demográficas precalculadas por unidad geográfica."""
    admin_unit = models.OneToOneField(
        AdministrativeUnit, on_delete=models.CASCADE, primary_key=True, related_name="indicators"
    )
    code = models.CharField(max_length=20, db_index=True)
    name = models.CharField(max_length=180)
    level = models.CharField(max_length=20, db_index=True)
    ndwi = models.FloatField(null=True, blank=True)
    ndvi = models.FloatField(null=True, blank=True)
    precipitation_monthly_mm = models.FloatField(null=True, blank=True)
    wri_cls = models.PositiveSmallIntegerField(null=True, blank=True)
    wri_label = models.CharField(max_length=120, blank=True)
    cuenca_nombre = models.CharField(max_length=255, blank=True)
    poblacion = models.PositiveIntegerField(default=0)
    total_ccpp = models.PositiveIntegerField(default=0)
    deficit_agua_promedio = models.FloatField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("level", "name")
        indexes = [
            models.Index(fields=("level", "code")),
            models.Index(fields=("level", "name")),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.level}): NDWI={self.ndwi}, NDVI={self.ndvi}, WRI={self.wri_cls}"


class ProjectLinkV3(models.Model):
    """Vínculo CUI-CCPP generado por la cascada de Oleada 3 (reglas + LLM + verificador JEV)."""

    NIVEL_CHOICES = (
        ("A", "Nivel A"),
        ("B", "Nivel B"),
        ("C", "Nivel C"),
        ("D", "Nivel D"),
    )

    cui = models.CharField(max_length=20, db_index=True)
    ccpp_codigo = models.CharField(max_length=20, db_index=True)
    nivel = models.CharField(max_length=5, choices=NIVEL_CHOICES, db_index=True)
    metodo = models.CharField(max_length=50)
    modelo = models.CharField(max_length=100, blank=True)
    prompt_version = models.CharField(max_length=50, blank=True)
    evidencia = models.TextField(blank=True)
    jev_prob = models.FloatField(null=True, blank=True)
    revisar = models.BooleanField(default=False, db_index=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "core_projectlink_v3"
        ordering = ("cui", "ccpp_codigo")
        indexes = [
            models.Index(fields=["cui", "ccpp_codigo"]),
            models.Index(fields=["nivel"]),
            models.Index(fields=["revisar"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["cui", "ccpp_codigo"],
                name="unique_projectlink_v3_cui_ccpp",
            )
        ]

    def __str__(self) -> str:
        return f"CUI {self.cui} -> CCPP {self.ccpp_codigo} ({self.nivel}, rev={self.revisar})"


