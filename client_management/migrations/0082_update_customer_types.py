from django.db import migrations
from django.db.models import Max


def update_and_seed_customer_types(apps, schema_editor):
    CustomerType = apps.get_model('client_management', 'CustomerType')

    def next_auto_id():
        max_val = CustomerType.objects.all().aggregate(Max('auto_id'))['auto_id__max']
        return (max_val or 0) + 1

    # 1. Individual -> Individual - B2C
    indiv = CustomerType.objects.filter(name__iexact='Individual').first() or CustomerType.objects.filter(
        name__iexact='Individual - B2C'
    ).first()
    if indiv:
        indiv.name = 'Individual - B2C'
        indiv.is_deleted = False
        indiv.save(update_fields=['name', 'is_deleted'])
    else:
        CustomerType.objects.create(auto_id=next_auto_id(), name='Individual - B2C', is_deleted=False)

    # 2. Corporate -> Corporate - B2B
    corp = CustomerType.objects.filter(name__iexact='Corporate').first() or CustomerType.objects.filter(
        name__iexact='Corporate - B2B'
    ).first()
    if corp:
        corp.name = 'Corporate - B2B'
        corp.is_deleted = False
        corp.save(update_fields=['name', 'is_deleted'])
    else:
        CustomerType.objects.create(auto_id=next_auto_id(), name='Corporate - B2B', is_deleted=False)

    # 3. Business to Govt - B2G
    b2g = CustomerType.objects.filter(name__iexact='Business to Govt - B2G').first() or CustomerType.objects.filter(
        name__icontains='b2g'
    ).first()
    if b2g:
        b2g.name = 'Business to Govt - B2G'
        b2g.is_deleted = False
        b2g.save(update_fields=['name', 'is_deleted'])
    else:
        CustomerType.objects.create(auto_id=next_auto_id(), name='Business to Govt - B2G', is_deleted=False)


def reverse_customer_types(apps, schema_editor):
    CustomerType = apps.get_model('client_management', 'CustomerType')
    CustomerType.objects.filter(name='Individual - B2C').update(name='Individual')
    CustomerType.objects.filter(name='Corporate - B2B').update(name='Corporate')
    CustomerType.objects.filter(name='Business to Govt - B2G').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('client_management', '0081_todayqueueentry'),
    ]

    operations = [
        migrations.RunPython(update_and_seed_customer_types, reverse_customer_types),
    ]

