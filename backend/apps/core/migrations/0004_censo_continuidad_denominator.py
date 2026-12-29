from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0003_alter_centropobladocenso2017_nbi_poblacion_manzanas")]

    operations = [
        migrations.AddField(
            model_name="centropobladocenso2017",
            name="viviendas_continuidad_respuesta",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
    ]
