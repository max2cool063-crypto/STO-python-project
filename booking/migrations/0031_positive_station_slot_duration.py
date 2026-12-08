from django.core.validators import MinValueValidator
from django.db import migrations, models


def check_station_intervals(apps, schema_editor):
    station = apps.get_model("booking", "Station")
    invalid_ids = list(
        station.objects.using(schema_editor.connection.alias)
        .filter(slot_duration__lt=1).order_by("pk").values_list("pk", flat=True)
    )
    if invalid_ids:
        raise RuntimeError(
            f"Станции с нулевой длительностью слота (ID): {', '.join(map(str, invalid_ids))}. "
            "Укажите фактическую длительность в минутах в настройках этих станций "
            "и повторите миграцию."
        )


class Migration(migrations.Migration):
    dependencies = [("booking", "0030_russian_admin_labels")]

    operations = [
        migrations.RunPython(check_station_intervals, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="station",
            name="slot_duration",
            field=models.PositiveIntegerField(
                "Длительность базового слота (мин)", default=30, validators=[MinValueValidator(1)]
            ),
        ),
        migrations.AddConstraint(
            model_name="station",
            constraint=models.CheckConstraint(
                condition=models.Q(slot_duration__gte=1), name="station_slot_duration_gte_1",
            ),
        ),
    ]
