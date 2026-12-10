from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("booking", "0031_positive_station_slot_duration")]

    operations = [
        migrations.AddField(
            model_name="userprofile",
            name="verified_phone",
            field=models.CharField(
                "Подтверждённый телефон для входа", max_length=12, unique=True,
                null=True, blank=True, editable=False,
            ),
        ),
    ]
