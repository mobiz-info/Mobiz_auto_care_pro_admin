from django.db import migrations


def set_apply_tax_mysql_default(apps, schema_editor):
    if schema_editor.connection.vendor == 'mysql':
        schema_editor.execute(
            "ALTER TABLE finance_management_invoiceitem "
            "MODIFY COLUMN apply_tax TINYINT(1) NOT NULL DEFAULT 1;"
        )


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('finance_management', '0033_invoiceitem_apply_tax'),
    ]

    operations = [
        migrations.RunPython(set_apply_tax_mysql_default, migrations.RunPython.noop),
    ]
