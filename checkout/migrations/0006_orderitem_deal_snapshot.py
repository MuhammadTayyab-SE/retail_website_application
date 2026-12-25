from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("checkout", "0005_hundredth_kg_precision"),
    ]

    operations = [
        migrations.AddField(
            model_name="orderitem",
            name="deal_snapshot",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
