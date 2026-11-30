from django.db import migrations, models


OLD_NAME = 'Загрузка бентонита'
NEW_NAME = 'Загрузка бентонита в песочный миксер'
OLD_DESCRIPTION = 'Списание бентонита со склада при загрузке финишного фильтра.'
NEW_DESCRIPTION = 'Списать бентонит со склада на выбранный песочный миксер.'
MIXER_TARGETS = ['chemical_acid', 'chemical_bentonite', 'bentonite_mixer']


def update_module(apps, schema_editor, old_name, new_name, old_description, new_description):
    modules = apps.get_model('api', 'Module').objects.using(schema_editor.connection.alias).filter(code='bentonite-loading')
    modules.filter(name=old_name).update(name=new_name)
    modules.filter(description=old_description).update(description=new_description)


def use_sand_mixer(apps, schema_editor):
    update_module(apps, schema_editor, OLD_NAME, NEW_NAME, OLD_DESCRIPTION, NEW_DESCRIPTION)


def restore_filter(apps, schema_editor):
    documents = apps.get_model('api', 'WarehouseDocument').objects.using(schema_editor.connection.alias)
    if documents.filter(production_target='bentonite_mixer').exists():
        raise RuntimeError('Cannot roll back while sand-mixer bentonite documents exist.')
    update_module(apps, schema_editor, NEW_NAME, OLD_NAME, NEW_DESCRIPTION, OLD_DESCRIPTION)


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0060_chemical_mixer_discharges'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='warehousedocument',
            name='chemical_reagent_loading_records_mixer',
        ),
        migrations.AlterField(
            model_name='warehousedocument',
            name='production_target',
            field=models.CharField(blank=True, choices=[
                ('canisters', 'Производство канистр'),
                ('caps', 'Производство крышек'),
                ('oil_concentrate', 'Приготовление концентрата'),
                ('bentonite_filter', OLD_NAME),
                ('bentonite_mixer', NEW_NAME),
                ('chemical_acid', 'Загрузка кислоты в химический миксер'),
                ('chemical_bentonite', 'Загрузка бентонита в химический миксер'),
            ], default='', max_length=20),
        ),
        migrations.AddConstraint(
            model_name='warehousedocument',
            constraint=models.CheckConstraint(
                condition=(models.Q(production_target__in=MIXER_TARGETS, production_mixer__isnull=False)
                           | (~models.Q(production_target__in=MIXER_TARGETS) & models.Q(production_mixer__isnull=True))),
                name='production_loading_records_mixer',
            ),
        ),
        migrations.RunPython(use_sand_mixer, restore_filter),
    ]
