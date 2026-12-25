from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0028_deal_management"),
    ]

    operations = [
        migrations.AddField(
            model_name="dealitem",
            name="unit",
            field=models.CharField(
                choices=[("kg", "kg"), ("g", "g"), ("each", "Each")],
                default="each",
                max_length=4,
            ),
        ),
    ]
