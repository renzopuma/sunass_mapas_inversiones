from django.contrib.gis.db import models as gis_models
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("core", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="centropoblado",
            name="coverage",
            field=gis_models.MultiPolygonField(blank=True, null=True, srid=4326),
        ),
        migrations.AddField(
            model_name="centropoblado",
            name="geometry_method",
            field=models.CharField(
                choices=[
                    ("point_only", "Solo punto"),
                    ("manzana_union", "Unión de manzanas censales"),
                    ("voronoi_proxy", "Proxy Voronoi"),
                ],
                db_index=True,
                default="point_only",
                max_length=30,
            ),
        ),
        migrations.AddField(
            model_name="centropoblado",
            name="geometry_source",
            field=models.URLField(blank=True, max_length=500),
        ),
        migrations.AddField(
            model_name="centropobladocenso2017",
            name="nbi_poblacion_manzanas",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="centropobladocenso2017",
            name="nbi_manzanas_count",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="ManzanaNBI2017",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("codigo_manzana", models.CharField(max_length=100, unique=True)),
                ("ubigeo", models.CharField(db_index=True, max_length=10)),
                ("codigo_ccpp", models.CharField(db_index=True, max_length=50)),
                ("poblacion_nbi", models.PositiveIntegerField(blank=True, null=True)),
                ("geometry", gis_models.GeometryField(srid=4326)),
                ("fuente", models.URLField(blank=True, max_length=500)),
                ("fecha_carga", models.DateTimeField(auto_now=True)),
            ],
            options={
                "indexes": [models.Index(fields=["ubigeo", "codigo_ccpp"], name="ingestion_manzana_ubigeo_ccpp_idx")],
            },
        ),
    ]
