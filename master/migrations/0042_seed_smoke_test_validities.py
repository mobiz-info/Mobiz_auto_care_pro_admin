from django.db import migrations


def seed_default_smoke_test_validities(apps, schema_editor):
    SmokeTestValidity = apps.get_model('master', 'SmokeTestValidity')
    defaults = [
        (3, 'month'),
        (6, 'month'),
        (1, 'year'),
        (2, 'year'),
        (3, 'year'),
    ]

    max_auto = SmokeTestValidity.objects.order_by('-auto_id').values_list('auto_id', flat=True).first() or 0
    existing = set(
        SmokeTestValidity.objects.filter(company__isnull=True, is_deleted=False)
        .values_list('validity_value', 'validity_unit')
    )

    for val, unit in defaults:
        if (val, unit) not in existing:
            max_auto += 1
            SmokeTestValidity.objects.create(
                auto_id=max_auto,
                validity_value=val,
                validity_unit=unit,
                is_active=True,
                is_deleted=False,
            )


def unseed_default_smoke_test_validities(apps, schema_editor):
    SmokeTestValidity = apps.get_model('master', 'SmokeTestValidity')
    SmokeTestValidity.objects.filter(company__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('master', '0041_smoketestvalidity'),
    ]

    operations = [
        migrations.RunPython(
            seed_default_smoke_test_validities,
            reverse_code=unseed_default_smoke_test_validities,
        ),
    ]

