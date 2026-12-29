from django.contrib.gis.db import models as gis_models
from django.contrib.postgres.indexes import GistIndex
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0002_t2_geometry_and_rainfall"),
    ]

    operations = [
        migrations.CreateModel(
            name="T2Version",
            fields=[
                ("id", models.CharField(max_length=100, primary_key=True, serialize=False)),
                ("zip_sha256", models.CharField(db_index=True, max_length=64)),
                ("creado_en", models.DateTimeField(auto_now_add=True)),
                ("umbrales", models.JSONField(default=dict)),
                ("notas", models.TextField(blank=True)),
            ],
            options={"db_table": "t2_version"},
        ),
        migrations.CreateModel(
            name="T2Node",
            fields=[
                ("version", models.ForeignKey(db_column="version_id", on_delete=django.db.models.deletion.CASCADE, to="catalog.t2version")),
                ("id", models.CharField(max_length=160)),
                ("nivel", models.CharField(choices=[("macro", "Macro"), ("region", "Región"), ("n1", "N1"), ("n1_5", "N1.5"), ("n2", "N2")], max_length=10)),
                ("padre_id", models.CharField(blank=True, max_length=160, null=True)),
                ("prof_origen", models.PositiveSmallIntegerField()),
                ("es_terminal_promovido", models.BooleanField(default=False)),
                ("geom_original", gis_models.MultiPolygonField(srid=4326)),
                ("geom", gis_models.MultiPolygonField(srid=4326)),
                ("propiedades", models.JSONField(default=dict)),
                ("pk", models.CompositePrimaryKey("version_id", "nivel", "id")),
            ],
            options={
                "db_table": "t2_nodo",
                "indexes": [
                    models.Index(fields=["version", "nivel", "padre_id"], name="t2nodo_parent_idx"),
                    GistIndex(fields=["geom_original"], name="t2nodo_orig_gix"),
                    GistIndex(fields=["geom"], name="t2nodo_geom_gix"),
                ],
                "constraints": [
                    models.CheckConstraint(condition=models.Q(nivel__in=["macro", "region", "n1", "n1_5", "n2"]), name="t2_nodo_nivel_allowed"),
                    models.CheckConstraint(condition=~models.Q(id=""), name="t2_nodo_id_nonempty"),
                ],
            },
        ),
        migrations.CreateModel(
            name="T2Leaf",
            fields=[
                ("version", models.ForeignKey(db_column="version_id", on_delete=django.db.models.deletion.CASCADE, to="catalog.t2version")),
                ("id_hoja", models.CharField(max_length=160)),
                ("n2_id", models.CharField(blank=True, max_length=160, null=True)),
                ("geom", gis_models.MultiPolygonField(srid=4326)),
                ("pk", models.CompositePrimaryKey("version_id", "id_hoja")),
            ],
            options={
                "db_table": "t2_hoja",
                "indexes": [
                    models.Index(fields=["version", "n2_id"], name="t2hoja_n2_idx"),
                    GistIndex(fields=["geom"], name="t2hoja_geom_gix"),
                ],
            },
        ),
        migrations.CreateModel(
            name="T2CcppAssignment",
            fields=[
                ("version", models.ForeignKey(db_column="version_id", on_delete=django.db.models.deletion.CASCADE, to="catalog.t2version")),
                ("ccpp_id", models.CharField(max_length=160)),
                ("poblacion", models.BigIntegerField()),
                ("categoria", models.CharField(max_length=32)),
                ("hoja_id", models.CharField(blank=True, max_length=160, null=True)),
                ("n2_id", models.CharField(max_length=160)),
                ("n1_5_id", models.CharField(max_length=160)),
                ("n1_id", models.CharField(max_length=160)),
                ("metodo", models.CharField(choices=[("contiene", "Contiene"), ("vecindad", "Vecindad")], max_length=12)),
                ("distancia_m", models.FloatField(blank=True, null=True)),
                ("pk", models.CompositePrimaryKey("version_id", "ccpp_id")),
            ],
            options={
                "db_table": "t2_ccpp_asignacion",
                "indexes": [
                    models.Index(fields=["version", "n2_id"], name="t2ccpp_n2_idx"),
                    models.Index(fields=["version", "n1_5_id"], name="t2ccpp_n15_idx"),
                    models.Index(fields=["version", "n1_id"], name="t2ccpp_n1_idx"),
                ],
                "constraints": [
                    models.CheckConstraint(condition=models.Q(metodo__in=["contiene", "vecindad"]), name="t2ccpp_method_allowed"),
                    models.CheckConstraint(condition=models.Q(distancia_m__isnull=True) | models.Q(distancia_m__gte=0), name="t2ccpp_distance_nonnegative"),
                ],
            },
        ),
    ]
