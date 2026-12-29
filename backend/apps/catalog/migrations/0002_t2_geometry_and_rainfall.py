from django.contrib.gis.db import models as gis_models
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0001_initial"),
    ]
    operations = [
        migrations.CreateModel(
            name="T2Geometry",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("level", models.CharField(choices=[("t2-n1", "T2 N1"), ("t2-n1_5", "T2 N1.5"), ("t2-n2", "T2 N2 (compatibilidad)")], db_index=True, max_length=20)),
                ("node_id", models.CharField(db_index=True, max_length=120)),
                ("parent_node_id", models.CharField(blank=True, db_index=True, max_length=120, null=True)),
                ("source_node_id", models.CharField(blank=True, db_index=True, max_length=120, null=True)),
                ("geometry_version", models.CharField(db_index=True, max_length=100)),
                ("geometry", gis_models.MultiPolygonField(srid=4326)),
                ("properties", models.JSONField(blank=True, default=dict)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "ordering": ("level", "node_id", "-created_at"),
                "indexes": [
                    models.Index(fields=["level", "active", "node_id"], name="t2geo_level_active_idx"),
                    models.Index(fields=["geometry_version", "level"], name="t2geo_version_level_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("level", "node_id", "geometry_version"), name="unique_t2_geometry_version"),
                    models.UniqueConstraint(condition=models.Q(active=True), fields=("level", "node_id"), name="unique_t2_active_geometry"),
                    models.CheckConstraint(condition=models.Q(level__in=["t2-n1", "t2-n1_5", "t2-n2"]), name="t2_geometry_level_allowed"),
                    models.CheckConstraint(condition=~models.Q(node_id=""), name="t2_geometry_node_id_nonempty"),
                    models.CheckConstraint(condition=~models.Q(geometry_version=""), name="t2_geometry_version_nonempty"),
                ],
            },
        ),
        migrations.CreateModel(
            name="TerritorialRainfallDaily",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("level", models.CharField(choices=[("t2-n1", "T2 N1"), ("t2-n1_5", "T2 N1.5"), ("t2-n2", "T2 N2 (compatibilidad)")], db_index=True, max_length=20)),
                ("node_id", models.CharField(db_index=True, max_length=120)),
                ("parent_node_id", models.CharField(blank=True, db_index=True, max_length=120, null=True)),
                ("observed_date", models.DateField(db_index=True)),
                ("index_code", models.CharField(db_index=True, default="rainfall", max_length=80)),
                ("product", models.CharField(max_length=180)),
                ("product_version", models.CharField(max_length=100)),
                ("aggregation_scope", models.CharField(default="T2_GEOMETRY", max_length=80)),
                ("value_mm", models.FloatField(blank=True, null=True)),
                ("baseline", models.FloatField(blank=True, null=True)),
                ("anomaly", models.FloatField(blank=True, null=True)),
                ("ratio", models.FloatField(blank=True, null=True)),
                ("percentile", models.FloatField(blank=True, null=True)),
                ("zscore", models.FloatField(blank=True, null=True)),
                ("classification", models.CharField(blank=True, max_length=80)),
                ("valid_area_pct", models.FloatField(blank=True, null=True)),
                ("n_cells", models.PositiveIntegerField(blank=True, null=True)),
                ("quality", models.CharField(blank=True, max_length=80)),
                ("missing_reason", models.CharField(blank=True, max_length=160)),
                ("data_as_of", models.DateTimeField(blank=True, null=True)),
                ("formula_version", models.CharField(max_length=100)),
                ("geometry_version", models.CharField(db_index=True, max_length=100)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("source_asset", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="t2_rainfall_daily", to="catalog.sourceasset")),
            ],
            options={
                "ordering": ("-observed_date", "level", "node_id"),
                "indexes": [
                    models.Index(fields=["level", "observed_date", "index_code"], name="t2rain_level_date_idx"),
                    models.Index(fields=["node_id", "observed_date"], name="t2rain_node_date_idx"),
                    models.Index(fields=["product", "product_version", "observed_date"], name="t2rain_product_date_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("level", "node_id", "observed_date", "index_code", "product", "product_version", "aggregation_scope", "geometry_version"), name="unique_t2_rainfall_daily"),
                    models.CheckConstraint(condition=models.Q(level__in=["t2-n1", "t2-n1_5", "t2-n2"]), name="t2_rainfall_level_allowed"),
                    models.CheckConstraint(condition=~models.Q(node_id=""), name="t2_rainfall_node_id_nonempty"),
                    models.CheckConstraint(condition=models.Q(value_mm__isnull=False) | ~models.Q(missing_reason=""), name="t2_rainfall_missing_reason_required"),
                    models.CheckConstraint(condition=models.Q(valid_area_pct__isnull=True) | models.Q(valid_area_pct__gte=0, valid_area_pct__lte=100), name="t2_rainfall_valid_area_pct_range"),
                    models.CheckConstraint(condition=models.Q(n_cells__isnull=True) | models.Q(n_cells__gte=0), name="t2_rainfall_n_cells_nonnegative"),
                ],
            },
        ),
    ]
