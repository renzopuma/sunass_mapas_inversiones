from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("core", "0002_ccpp_coverage_manzana_nbi")]

    operations = [
        migrations.AlterField(
            model_name="centropobladocenso2017",
            name="nbi_poblacion_manzanas",
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
    ]
