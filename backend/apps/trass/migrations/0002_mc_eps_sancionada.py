# Generated for GsfMedidaCorrectiva.ide_eps / eps_sancionada (solo PostgreSQL local)

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("trass", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="gsfmedidacorrectiva",
            name="ide_eps",
            field=models.BigIntegerField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="gsfmedidacorrectiva",
            name="eps_sancionada",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="medidas_correctivas_sancionadas",
                to="trass.trasseps",
            ),
        ),
        migrations.AddIndex(
            model_name="gsfmedidacorrectiva",
            index=models.Index(fields=["ide_eps", "estado"], name="trass_gsfme_ide_eps_4c4407_idx"),
        ),
    ]
