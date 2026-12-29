"""T2Node.geom_original nullable: los N1.5 finales (D16) no tienen geometría original en el ZIP.

Reversa: antes de restaurar NOT NULL se copia `geom` a los `geom_original` NULL (solo N1.5 finales) para que la
operación no falle; esa copia no es el WKB del runner y debe leerse como "sin original".
"""

from django.contrib.gis.db import models as gis_models
from django.db import migrations


def _noop(apps, schema_editor):
    return None


def _fill_null_original(apps, schema_editor):
    schema_editor.execute("UPDATE t2_nodo SET geom_original = geom WHERE geom_original IS NULL")


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0003_t2_original_contract"),
    ]

    operations = [
        migrations.AlterField(
            model_name="t2node",
            name="geom_original",
            field=gis_models.MultiPolygonField(blank=True, null=True, srid=4326),
        ),
        # En reversa corre primero (orden inverso): rellena los NULL antes de volver a NOT NULL.
        migrations.RunPython(_noop, reverse_code=_fill_null_original),
    ]
