from django.db import migrations, models


def seed_diesel_drain_access(apps, schema_editor):
    alias = schema_editor.connection.alias
    modules = apps.get_model('api', 'Module').objects.using(alias)
    groups = apps.get_model('api', 'AccessGroup').objects.using(alias)
    grants = apps.get_model('api', 'GroupModuleAccess').objects.using(alias)
    permissions = apps.get_model('api', 'Permission').objects.using(alias)
    module, _ = modules.get_or_create(code='sand-mixer-diesel-drain', defaults={
        'name': 'Прямой слив солярки из песочного миксера',
        'description': 'Зачислить солярку в готовый бак, минуя фильтр и не меняя остаток миксера.',
        'default_path': '/processing/sand-mixer-diesel-drain',
    })
    group = groups.filter(name='Начальник смены').first()
    if group is not None:
        grant, created = grants.get_or_create(group=group, module=module)
        if created:
            grant.permissions.add(*permissions.filter(code__in=('view', 'create')))


def protect_drain_history(apps, schema_editor):
    movements = apps.get_model('api', 'MaterialMovement').objects.using(schema_editor.connection.alias)
    if movements.filter(
        models.Q(movement_type='sand_mixer_direct_diesel')
        | (models.Q(movement_type='mixer_to_finished_tank', source_volume_after=0, source_volume_before__isnull=False)
           & ~models.Q(source_volume_before=models.F('volume_liters'))),
    ).exists():
        raise RuntimeError('Restore a backup to roll back direct or asymmetric sand mixer drain records.')


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0062_sand_mixer_discharges'),
    ]

    operations = [
        migrations.AlterField(
            model_name='materialmovement',
            name='movement_type',
            field=models.CharField(choices=[('receipt_to_tank', 'Поступление из приёмки'), ('tank_to_boiler', 'Загрузка котла'), ('boiler_to_workshop', 'Загрузка в цех переработки'), ('boiler_to_reactor', 'Загрузка реактора переработки'), ('receiver_to_raw_diesel_tank', 'Слив солярки из ресивера'), ('receiver_to_raw_spindle_tank', 'Слив веретенки из ресивера'), ('reactor_to_nigrol_tank', 'Отгрузка нигрола из реактора'), ('raw_to_chemical_mixer', 'Загрузка химического миксера'), ('chemical_to_finishing_mixer', 'Загрузка песочного миксера'), ('boiler_to_chemical_mixer', 'Загрузка химического миксера (прежний маршрут)'), ('chemical_mixer_to_workshop', 'Загрузка в цех переработки (прежний маршрут)'), ('workshop_to_raw_diesel_tank', 'Загрузка бака сырой солярки'), ('workshop_to_raw_spindle_tank', 'Загрузка бака сырой веретенки'), ('workshop_to_nigrol_tank', 'Отгрузка нигрола'), ('raw_to_finishing_mixer', 'Загрузка песочного миксера (прежний маршрут)'), ('mixer_to_filter', 'Загрузка финишного фильтра'), ('filter_to_finished_tank', 'Загрузка бака готовой продукции'), ('mixer_to_finished_tank', 'Перелив через финишный фильтр'), ('sand_mixer_direct_diesel', 'Прямой слив солярки из песочного миксера'), ('spindle_to_concentrate', 'Загрузка реактора концентрата'), ('spindle_to_blender', 'Загрузка основы в смеситель'), ('concentrate_to_blender', 'Передача концентрата в смеситель'), ('blender_to_oil_tank', 'Перелив товарного масла в бак'), ('oil_filling', 'Розлив товарного масла'), ('compensation', 'Компенсирующее движение')], max_length=32),
        ),
        migrations.AddConstraint(
            model_name='materialmovement',
            constraint=models.CheckConstraint(
                condition=~models.Q(movement_type='sand_mixer_direct_diesel') | models.Q(
                    oil_product='diesel', source_container__isnull=False, destination_container__isnull=False,
                    source_volume_before__isnull=False, source_volume_before__gt=0,
                    source_volume_after__isnull=False, source_volume_after=models.F('source_volume_before'),
                    destination_volume_before__isnull=False, destination_volume_after__isnull=False,
                    destination_volume_after=models.F('destination_volume_before') + models.F('volume_liters'),
                ),
                name='direct_diesel_discharge_snapshot_valid',
            ),
        ),
        migrations.RunPython(seed_diesel_drain_access, protect_drain_history),
    ]
