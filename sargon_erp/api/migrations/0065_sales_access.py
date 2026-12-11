from django.db import migrations


def seed_sales_access(apps, schema_editor):
    alias = schema_editor.connection.alias
    permission = apps.get_model('api', 'Permission').objects.using(alias)
    modules = apps.get_model('api', 'Module').objects.using(alias)
    groups = apps.get_model('api', 'AccessGroup').objects.using(alias)
    memberships = apps.get_model('api', 'GroupModuleAccess').objects.using(alias)
    module, _ = modules.get_or_create(code='sales', defaults={
        'name': 'Продажи',
        'description': 'Канбан сделок, клиентская база, каталог, фасовка, отгрузки и оплаты.',
        'default_path': '/sales',
    })
    manager_group, _ = groups.get_or_create(name='Менеджеры продаж', defaults={'start_module': module})
    manager_link, created = memberships.get_or_create(group=manager_group, module=module)
    if created:
        manager_link.permissions.add(*permission.filter(code__in=['view', 'create', 'update']))


class Migration(migrations.Migration):
    dependencies = [('api', '0064_sales')]
    operations = [migrations.RunPython(seed_sales_access, migrations.RunPython.noop)]
