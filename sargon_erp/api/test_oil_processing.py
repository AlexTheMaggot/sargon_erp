import json
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import close_old_connections, IntegrityError, transaction
from django.test import Client, TestCase, TransactionTestCase

from .auth import create_access_token
from .models import AccessGroup, GroupModuleAccess, MaterialMovement, Module, Permission, ProductionContainer, UserProfile


class OilProcessingFixture:
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('oil-test-admin')
        self.token = create_access_token(self.admin)
        self.containers = {}
        for kind in (
            'raw_diesel_tank', 'raw_spindle_tank', 'chemical_mixer', 'finishing_mixer',
            'finishing_filter', 'finished_diesel_tank', 'finished_spindle_tank',
        ):
            self.containers[kind] = ProductionContainer.objects.create(
                kind=kind, number=99, system_code=f'oil-test-{kind}', capacity_liters=None if kind == 'finishing_filter' else 1000,
                current_volume_liters=500 if kind.startswith('raw_') else 0,
            )

    def post(self, step, source, destination, volume='100', key=None, token=None, **options):
        data = {'destination_id': self.containers[destination].pk, 'volume_liters': volume, 'idempotency_key': key or str(uuid4())}
        data.update(options)
        if source is not None:
            data['source_id'] = self.containers[source].pk
        return Client().post(
            f'/api/processing/oil-movements/{step}/',
            data=json.dumps(data),
            content_type='application/json', HTTP_AUTHORIZATION=f'Bearer {token or self.token}',
        )

    def compensate(self, movement_id):
        return self.client.post(f'/api/processing/movements/{movement_id}/compensate/',
                                data=json.dumps({'reason': 'Тест отмены'}), content_type='application/json',
                                HTTP_AUTHORIZATION=f'Bearer {self.token}')

    def load_sand_mixer(self, product, volume='100'):
        result = []
        for step, source, destination in (
            ('chemical-mixer-loading', f'raw_{product}_tank', 'chemical_mixer'),
            ('finishing-mixer-loading', 'chemical_mixer', 'finishing_mixer'),
        ):
            response = self.post(step, source, destination, volume)
            self.assertEqual(response.status_code, 201, response.content)
            result.append(response.json())
        return result

    def chain(self, product, volume='100'):
        result = self.load_sand_mixer(product, volume)
        response = self.post('finished-product-loading', 'finishing_mixer', f'finished_{product}_tank', volume)
        self.assertEqual(response.status_code, 201, response.content)
        return [*result, response.json()]


class OilProcessingTests(OilProcessingFixture, TestCase):
    def test_missing_chemical_loading_can_be_recorded_without_mixing(self):
        step = 'finishing-mixer-loading'
        key = 'missing-chemical-loading'
        missing = self.post(step, 'chemical_mixer', 'finishing_mixer', key=key, confirm_balance_warnings=True)
        self.assertEqual(missing.status_code, 400)
        self.assertTrue(missing.json()['product_required'])
        warning = self.post(step, 'chemical_mixer', 'finishing_mixer', key=key, oil_product='diesel')
        self.assertEqual(warning.status_code, 400)
        self.assertEqual(warning.json()['balance_warnings'], ['insufficient_source'])
        self.assertFalse(MaterialMovement.objects.exists())
        result = self.post(step, 'chemical_mixer', 'finishing_mixer', key=key, oil_product='diesel', confirm_balance_warnings=True)
        self.assertEqual(result.status_code, 201, result.content)
        self.assertEqual(result.json()['balance_warnings'], ['insufficient_source'])
        chemical = self.containers['chemical_mixer']
        sand = self.containers['finishing_mixer']
        chemical.refresh_from_db()
        sand.refresh_from_db()
        self.assertEqual((chemical.current_volume_liters, chemical.oil_product), (-100, 'diesel'))
        self.assertEqual((sand.current_volume_liters, sand.oil_product), (100, 'diesel'))
        replay = self.post(step, 'chemical_mixer', 'finishing_mixer', key=key, oil_product='diesel', confirm_balance_warnings=True)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json(), result.json())
        self.assertEqual(self.post(step, 'chemical_mixer', 'finishing_mixer', key=key, oil_product='spindle',
                                   confirm_balance_warnings=True).status_code, 409)
        self.assertEqual(self.post(step, 'chemical_mixer', 'finishing_mixer', oil_product='spindle',
                                   confirm_balance_warnings=True).status_code, 400)
        self.assertEqual(self.post('chemical-mixer-loading', 'raw_spindle_tank', 'chemical_mixer',
                                   confirm_balance_warnings=True).status_code, 400)
        headers = {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}
        journal = self.client.get('/api/processing/journal/', {'balance_warnings': '1'}, **headers).json()
        self.assertEqual(journal['items'], [result.json()])
        self.assertEqual(journal['warning_summary'], [{'user': self.admin.username, 'count': 1}])
        overview = self.client.get('/api/dashboard/overview/', **headers).json()['oil_finishing']
        self.assertTrue(overview['chemical_mixer']['has_balance_discrepancy'])
        self.assertEqual(self.post('finished-product-loading', 'finishing_mixer', 'finished_diesel_tank').status_code, 201)
        self.assertEqual(self.post('chemical-mixer-loading', 'raw_spindle_tank', 'chemical_mixer',
                                   confirm_balance_warnings=True).status_code, 400)
        self.assertEqual(self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer').status_code, 201)
        chemical.refresh_from_db()
        self.assertEqual((chemical.current_volume_liters, chemical.oil_product), (0, ''))
        self.chain('spindle')

    def test_missing_sand_loading_and_overcapacity_have_explicit_confirmation(self):
        tank = self.containers['finished_spindle_tank']
        tank.capacity_liters = 40
        tank.save(update_fields=['capacity_liters'])
        step = 'finished-product-loading'
        self.assertEqual(self.post(step, 'finishing_mixer', 'finished_spindle_tank', oil_product='diesel',
                                   confirm_balance_warnings=True).status_code, 400)
        result = self.post(step, 'finishing_mixer', 'finished_spindle_tank', oil_product='spindle', confirm_balance_warnings=True)
        self.assertEqual(result.status_code, 201, result.content)
        self.assertEqual(result.json()['balance_warnings'], ['insufficient_source', 'destination_overflow'])
        sand = self.containers['finishing_mixer']
        sand.refresh_from_db()
        tank.refresh_from_db()
        self.assertEqual((sand.current_volume_liters, sand.oil_product), (0, ''))
        self.assertEqual(tank.current_volume_liters, 100)

    def test_removed_endpoints_and_modules_are_unavailable(self):
        headers = {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}
        for path in (
            '/api/processing/oil-containers/sorption-systems/',
            '/api/processing/oil-movements/sorption-loading/',
            '/api/processing/oil-movements/finishing-filter-loading/',
            '/api/processing/sorbent-cycle/',
            '/api/warehouse/production-loadings/sorption/',
            '/api/warehouse/production-loadings/sorption/reference-data/',
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path, **headers).status_code, 404)
                self.assertEqual(self.client.post(path, data='{}', content_type='application/json', **headers).status_code,
                                 405 if path.endswith('reference-data/') else 404)
        self.assertFalse(Module.objects.filter(code__in=('sorbent-loading', 'sorbent-cycle', 'sorption-loading')).exists())
        data = self.client.get('/api/dashboard/overview/', **headers).json()
        self.assertNotIn('sorbent_cycle', data)
        self.assertNotIn('sorption_system', data['oil_finishing'])

    def test_full_chain_tracks_products_and_releases_line_only_after_drain(self):
        self.chain('diesel')
        self.chain('spindle', '125.500')
        for product, expected in [('diesel', Decimal('100')), ('spindle', Decimal('125.500'))]:
            tank = self.containers[f'finished_{product}_tank']
            tank.refresh_from_db()
            self.assertEqual(tank.current_volume_liters, expected)
        for kind in ProductionContainer.SHARED_OIL_KINDS:
            container = self.containers[kind]
            container.refresh_from_db()
            self.assertEqual(container.current_volume_liters, 0)
            self.assertEqual(container.oil_product, '')
        self.assertEqual(MaterialMovement.objects.count(), 6)
        self.assertEqual(MaterialMovement.objects.filter(via_filter=self.containers['finishing_filter']).count(), 2)

    def test_mixing_is_blocked_while_product_is_anywhere_on_shared_line(self):
        self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer')
        self.post('finishing-mixer-loading', 'chemical_mixer', 'finishing_mixer')
        response = self.post('chemical-mixer-loading', 'raw_spindle_tank', 'chemical_mixer')
        self.assertEqual(response.status_code, 400)
        self.assertIn('линия', response.json()['detail'])
        self.assertEqual(MaterialMovement.objects.count(), 2)
        self.containers['raw_spindle_tank'].refresh_from_db()
        self.assertEqual(self.containers['raw_spindle_tank'].current_volume_liters, 500)

    def test_invalid_volume_source_overflow_and_wrong_stage_do_not_mutate(self):
        for amount in ('0', '-1', '1.0001', 'NaN', 'Infinity', '1e99999', '501', [], None):
            with self.subTest(amount=amount):
                self.assertEqual(self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer', amount).status_code, 400)
        self.assertEqual(self.post('finished-product-loading', 'finishing_filter', 'finished_diesel_tank').status_code, 400)
        self.containers['chemical_mixer'].capacity_liters = 10
        self.containers['chemical_mixer'].save()
        self.assertEqual(self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer', '11').status_code, 400)
        self.assertEqual(MaterialMovement.objects.count(), 0)

    def test_idempotency_matches_payload_and_operation(self):
        first = self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer', key='oil-duplicate')
        second = self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer', key='oil-duplicate')
        changed = self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer', volume='101', key='oil-duplicate')
        different = self.post('finished-product-loading', 'finishing_mixer', 'finished_diesel_tank', key='oil-duplicate')
        self.assertEqual([first.status_code, second.status_code, changed.status_code, different.status_code], [201, 200, 409, 409])
        self.assertEqual(first.json()['id'], second.json()['id'])
        self.assertEqual(MaterialMovement.objects.count(), 1)

    def test_finished_tank_kind_cannot_be_swapped(self):
        self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer')
        self.post('finishing-mixer-loading', 'chemical_mixer', 'finishing_mixer')
        response = self.post('finished-product-loading', 'finishing_mixer', 'finished_spindle_tank')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(MaterialMovement.objects.count(), 2)

    def test_expander_drain_works_with_both_products_and_after_mixer_empties(self):
        self.load_sand_mixer('spindle', '190')
        filtration = self.containers['finishing_filter']
        filtration.is_active = False
        filtration.save(update_fields=['is_active'])
        key = 'expander-before-filtration'
        direct = self.post('sand-mixer-diesel-drain', None, 'finished_diesel_tank', '80', key=key)
        self.assertEqual(direct.status_code, 201, direct.content)
        movement = MaterialMovement.objects.get(pk=direct.json()['id'])
        self.assertEqual(movement.movement_type, MaterialMovement.TYPE_VACUUM_EXPANDER_DIESEL_DRAIN)
        self.assertEqual(movement.oil_product, 'diesel')
        self.assertEqual(movement.source_snapshot, 'Вакуумный расширитель')
        self.assertEqual(movement.created_by, self.admin)
        for field in ('source_container_id', 'source_volume_before', 'source_volume_after', 'via_filter_id'):
            self.assertIsNone(getattr(movement, field))
        headers = {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}
        journal = self.client.get('/api/processing/journal/', {'movement_type': movement.movement_type}, **headers).json()
        self.assertEqual(journal['items'], [direct.json()])
        overview = self.client.get('/api/dashboard/overview/', **headers).json()['oil_finishing']
        self.assertEqual(overview['finished_diesel_tank']['items'][0]['last_loading_at'], direct.json()['moved_at'])
        self.assertEqual(overview['finishing_mixer']['items'][0]['current_volume_liters'], '190.000')
        self.assertEqual(overview['finishing_mixer']['items'][0]['oil_product'], 'spindle')
        filtration.is_active = True
        filtration.save(update_fields=['is_active'])
        filtered = self.post('finished-product-loading', 'finishing_mixer', 'finished_spindle_tank', '120')
        self.assertEqual(filtered.status_code, 201, filtered.content)
        self.assertEqual(filtered.json()['via_filter'], filtration.display_name)
        self.assertEqual(filtered.json()['source_volume_before'], '190.000')
        self.assertEqual(filtered.json()['source_volume_after'], '0.000')
        self.load_sand_mixer('diesel')
        self.assertEqual(self.post('sand-mixer-diesel-drain', None, 'finished_diesel_tank', '110').status_code, 201)
        mixer = self.containers['finishing_mixer']
        mixer.refresh_from_db()
        self.assertEqual((mixer.current_volume_liters, mixer.oil_product), (100, 'diesel'))
        self.assertEqual(self.post('finished-product-loading', 'finishing_mixer', 'finished_diesel_tank', '60').status_code, 201)
        self.assertEqual(self.post('sand-mixer-diesel-drain', None, 'finished_diesel_tank', '55').status_code, 201)
        for kind, expected in (('finishing_mixer', 0), ('finished_diesel_tank', 305), ('finished_spindle_tank', 120)):
            self.containers[kind].refresh_from_db()
            self.assertEqual(self.containers[kind].current_volume_liters, expected)
        self.assertEqual(mixer.oil_product, '')
        replay = self.post('sand-mixer-diesel-drain', None, 'finished_diesel_tank', '80', key=key)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json(), direct.json())

    def test_expander_drain_rejects_mixer_selection_invalid_quantity_and_wrong_tank(self):
        for source, destination, volume in (
            (None, 'finished_spindle_tank', '10'),
            (None, 'finished_diesel_tank', '1000.001'),
            (None, 'finished_diesel_tank', '12.0001'),
            (None, 'finished_diesel_tank', '0'),
            ('finishing_mixer', 'finished_diesel_tank', '10'),
        ):
            with self.subTest(source=source, destination=destination, volume=volume):
                self.assertEqual(self.post('sand-mixer-diesel-drain', source, destination, volume).status_code, 400)
        tank = self.containers['finished_diesel_tank']
        tank.is_active = False
        tank.save(update_fields=['is_active'])
        self.assertEqual(self.post('sand-mixer-diesel-drain', None, 'finished_diesel_tank').status_code, 400)
        tank.refresh_from_db()
        self.assertEqual(tank.current_volume_liters, 0)
        self.assertFalse(MaterialMovement.objects.exists())

    def test_partial_filter_output_compensation_restores_entire_previous_balance(self):
        loading = self.load_sand_mixer('spindle', '190')[-1]
        filtered = self.post('finished-product-loading', 'finishing_mixer', 'finished_spindle_tank', '120').json()
        direct = self.post('sand-mixer-diesel-drain', None, 'finished_diesel_tank', '20').json()
        restored = self.compensate(filtered['id'])
        self.assertEqual(restored.status_code, 201, restored.content)
        self.assertEqual(restored.json()['destination_volume_after'], '190.000')
        reversed_direct = self.compensate(direct['id'])
        self.assertEqual(reversed_direct.status_code, 201)
        self.assertEqual(reversed_direct.json()['destination'], 'Вакуумный расширитель')
        self.assertEqual(reversed_direct.json()['destination_volume_after'], '')
        for kind, expected in (('finishing_mixer', 190), ('finished_diesel_tank', 0), ('finished_spindle_tank', 0)):
            self.containers[kind].refresh_from_db()
            self.assertEqual(self.containers[kind].current_volume_liters, expected)
        self.assertEqual(self.containers['finishing_mixer'].oil_product, 'spindle')
        self.assertEqual(self.compensate(loading['id']).status_code, 201)

    def test_legacy_direct_drain_keeps_original_source_and_compensation(self):
        mixer = self.containers['finishing_mixer']
        tank = self.containers['finished_diesel_tank']
        loading = self.load_sand_mixer('spindle')[-1]
        ProductionContainer.objects.filter(pk=tank.pk).update(current_volume_liters=30)
        history = MaterialMovement.objects.create(
            movement_number='LEGACY-DIRECT-DRAIN', movement_type=MaterialMovement.TYPE_SAND_MIXER_DIRECT_DIESEL,
            source_container=mixer, destination_container=tank, source_snapshot=mixer.display_name,
            destination_snapshot=tank.display_name, oil_product='diesel', volume_liters=30,
            source_volume_before=100, source_volume_after=100, destination_volume_before=0, destination_volume_after=30,
            created_by=self.admin, idempotency_key='legacy-expander-key',
        )
        headers = {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}
        overview = self.client.get('/api/dashboard/overview/', **headers).json()['oil_finishing']
        self.assertEqual(overview['finished_diesel_tank']['items'][0]['last_loading_at'], history.moved_at.isoformat())
        self.assertEqual(self.post('sand-mixer-diesel-drain', None, 'finished_diesel_tank', '30', key=history.idempotency_key).status_code, 409)
        current = self.post('sand-mixer-diesel-drain', None, 'finished_diesel_tank', '10').json()
        items = self.client.get('/api/processing/oil-movements/sand-mixer-diesel-drain/', **headers).json()['items']
        self.assertEqual([item['id'] for item in items], [current['id'], history.pk])
        self.assertEqual(items[1]['source'], mixer.display_name)
        self.assertEqual(self.compensate(loading['id']).status_code, 400)
        reversed_history = self.compensate(history.pk)
        self.assertEqual(reversed_history.status_code, 201)
        self.assertEqual(reversed_history.json()['destination_volume_after'], '100.000')
        self.assertEqual(self.compensate(loading['id']).status_code, 201)
        tank.refresh_from_db()
        self.assertEqual(tank.current_volume_liters, 10)

    def test_cannot_restore_older_filtered_discharge_over_later_cycle(self):
        older = self.chain('spindle')[-1]
        self.chain('spindle')
        self.assertEqual(self.compensate(older['id']).status_code, 400)
        self.containers['finished_spindle_tank'].refresh_from_db()
        self.assertEqual(self.containers['finished_spindle_tank'].current_volume_liters, 200)

    def test_legacy_filtered_partial_movement_keeps_its_compensation_delta(self):
        self.load_sand_mixer('spindle', '50')
        mixer = self.containers['finishing_mixer']
        tank = self.containers['finished_spindle_tank']
        ProductionContainer.objects.filter(pk=tank.pk).update(current_volume_liters=75)
        historical = MaterialMovement.objects.create(
            movement_number='LEGACY-PARTIAL-FILTRATION', movement_type=MaterialMovement.TYPE_MIXER_TO_FINISHED_TANK,
            source_container=mixer, destination_container=tank, via_filter=self.containers['finishing_filter'],
            oil_product='spindle', volume_liters=75, source_volume_before=125, source_volume_after=50,
            destination_volume_before=0, destination_volume_after=75,
        )
        self.assertEqual(self.compensate(historical.pk).status_code, 201)
        mixer.refresh_from_db()
        tank.refresh_from_db()
        self.assertEqual((mixer.current_volume_liters, tank.current_volume_liters), (125, 0))

    def test_expander_permission_does_not_grant_mixer_access_or_filtered_outlet(self):
        operator = get_user_model().objects.create_user('oil-direct-only')
        group = AccessGroup.objects.create(name='Oil direct only')
        UserProfile.objects.filter(user=operator).update(group=group)
        access = GroupModuleAccess.objects.create(group=group, module=Module.objects.get(code='sand-mixer-diesel-drain'))
        access.permissions.add(Permission.objects.get(code='view'))
        token = create_access_token(operator)
        headers = {'HTTP_AUTHORIZATION': f'Bearer {token}'}
        self.assertEqual(self.client.get('/api/processing/oil-containers/finished-diesel-tanks/', **headers).status_code, 200)
        self.assertEqual(self.client.get('/api/processing/oil-containers/finishing-mixers/', **headers).status_code, 403)
        self.assertEqual(self.post('sand-mixer-diesel-drain', None, 'finished_diesel_tank', token=token).status_code, 403)
        access.permissions.add(Permission.objects.get(code='create'))
        self.assertEqual(self.post('sand-mixer-diesel-drain', None, 'finished_diesel_tank', token=token).status_code, 201)
        self.assertEqual(self.post('finished-product-loading', 'finishing_mixer', 'finished_spindle_tank', token=token).status_code, 403)

    def test_compensations_reverse_chain_and_preserve_history(self):
        movements = self.chain('diesel')
        self.assertEqual(self.compensate(movements[0]['id']).status_code, 400)
        for movement in reversed(movements):
            response = self.compensate(movement['id'])
            self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.compensate(movements[-1]['id']).status_code, 400)
        self.containers['raw_diesel_tank'].refresh_from_db()
        self.assertEqual(self.containers['raw_diesel_tank'].current_volume_liters, 500)
        self.assertEqual(MaterialMovement.objects.filter(is_compensated=True).count(), 3)
        self.assertEqual(MaterialMovement.objects.count(), 6)

    def test_compensation_cannot_return_other_product_into_busy_line(self):
        movements = self.chain('diesel')
        self.post('chemical-mixer-loading', 'raw_spindle_tank', 'chemical_mixer')
        self.assertEqual(self.compensate(movements[-1]['id']).status_code, 400)
        self.containers['finished_diesel_tank'].refresh_from_db()
        self.assertEqual(self.containers['finished_diesel_tank'].current_volume_liters, 100)

    def test_read_only_and_single_form_permissions(self):
        operator = get_user_model().objects.create_user('oil-test-operator')
        group = AccessGroup.objects.create(name='Oil test group')
        module = Module.objects.get(code='chemical-mixer-loading')
        access = GroupModuleAccess.objects.create(group=group, module=module)
        access.permissions.add(Permission.objects.get(code='view'))
        UserProfile.objects.filter(user=operator).update(group=group)
        token = create_access_token(operator)
        headers = {'HTTP_AUTHORIZATION': f'Bearer {token}'}
        for path in ('/api/processing/raw-diesel-tanks/', '/api/processing/raw-spindle-tanks/',
                     '/api/processing/chemical-mixers/', '/api/processing/oil-movements/chemical-mixer-loading/'):
            self.assertEqual(self.client.get(path, **headers).status_code, 200)
        self.assertEqual(self.client.get('/api/processing/oil-containers/finishing-filters/', **headers).status_code, 403)
        self.assertEqual(self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer', token=token).status_code, 403)
        access.permissions.add(Permission.objects.get(code='create'))
        self.assertEqual(self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer', token=token).status_code, 201)
        self.assertEqual(self.post('finished-product-loading', 'finishing_mixer', 'finished_diesel_tank', token=token).status_code, 403)
        self.assertEqual(self.client.post('/api/processing/chemical-mixers/', data='{}', content_type='application/json', **headers).status_code, 403)
        self.assertEqual(self.client.get('/api/processing/journal/', **headers).status_code, 403)

    def test_container_admin_crud_and_database_product_constraint(self):
        headers = {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}
        created = self.client.post('/api/processing/oil-containers/finishing-mixers/',
                                   data=json.dumps({'number': 7, 'capacity_liters': 100}), content_type='application/json', **headers)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(self.client.delete(f"/api/processing/containers/{created.json()['id']}/", **headers).status_code, 200)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductionContainer.objects.filter(pk=self.containers['finishing_mixer'].pk).update(current_volume_liters=1)

    def test_inactive_containers_and_malformed_requests_are_rejected(self):
        self.containers['chemical_mixer'].is_active = False
        self.containers['chemical_mixer'].save()
        self.assertEqual(self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer').status_code, 400)
        url = '/api/processing/oil-movements/chemical-mixer-loading/'
        headers = {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}
        for body in ('[]', 'null', '{'):
            self.assertEqual(self.client.post(url, data=body, content_type='application/json', **headers).status_code, 400)
        for field in ('source_id', 'destination_id'):
            for value in (True, 1.5, 'bad', 0, -1, 2 ** 63):
                with self.subTest(field=field, value=value):
                    payload = {'source_id': self.containers['raw_diesel_tank'].pk,
                               'destination_id': self.containers['chemical_mixer'].pk,
                               'volume_liters': '1', 'idempotency_key': str(uuid4()), field: value}
                    self.assertEqual(self.client.post(url, data=json.dumps(payload), content_type='application/json', **headers).status_code, 400)
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.patch(url, **headers).status_code, 405)
        self.assertEqual(MaterialMovement.objects.count(), 0)

    def test_overview_and_paginated_history_are_real(self):
        self.chain('diesel')
        headers = {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}
        data = self.client.get('/api/dashboard/overview/', **headers).json()['oil_finishing']
        self.assertEqual(Decimal(data['finished_diesel_tank']['current_volume_liters']), 100)
        self.assertEqual(data['finished_spindle_tank']['current_volume_liters'], '0.000')
        self.assertEqual(data['finishing_mixer']['items'][0]['oil_product'], '')
        self.assertNotIn('current_volume_liters', data['finishing_filter'])
        self.assertNotIn('capacity_liters', data['finishing_filter'])
        for index in range(11):
            self.assertEqual(self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer', '1', key=f'page-{index}').status_code, 201)
        history = self.client.get('/api/processing/oil-movements/chemical-mixer-loading/?page=2', **headers).json()
        self.assertEqual(history['total'], 12)
        self.assertEqual(len(history['items']), 2)

    def test_filter_requires_no_capacity_and_is_not_reconciled(self):
        headers = {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}
        filter_equipment = self.containers['finishing_filter']
        listing = self.client.get('/api/processing/oil-containers/finishing-filters/', **headers).json()
        self.assertIsNone(listing['items'][0]['capacity_liters'])
        self.assertIsNone(listing['items'][0]['current_volume_liters'])
        references = self.client.get('/api/processing/container-reconciliations/', **headers).json()['containers']
        self.assertNotIn(filter_equipment.pk, {item['id'] for item in references})
        duplicate = self.client.post('/api/processing/oil-containers/finishing-filters/',
                                     {'number': 100}, content_type='application/json', **headers)
        self.assertEqual(duplicate.status_code, 409)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductionContainer.objects.filter(pk=filter_equipment.pk).update(capacity_liters=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductionContainer.objects.filter(pk=filter_equipment.pk).update(current_volume_liters=1)

    def test_outlet_requires_active_filter_and_never_rewrites_old_history(self):
        filter_equipment = self.containers['finishing_filter']
        history = MaterialMovement.objects.create(
            movement_number='OLD-FILTER-TRANSFER', movement_type='mixer_to_filter',
            source_container=self.containers['finishing_mixer'], destination_container=filter_equipment, volume_liters=10,
        )
        self.assertEqual(self.compensate(history.pk).status_code, 400)
        self.assertEqual(self.post('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer').status_code, 201)
        self.assertEqual(self.post('finishing-mixer-loading', 'chemical_mixer', 'finishing_mixer').status_code, 201)
        filter_equipment.is_active = False
        filter_equipment.save(update_fields=['is_active'])
        self.assertEqual(self.post('finished-product-loading', 'finishing_mixer', 'finished_diesel_tank').status_code, 400)
        self.containers['finishing_mixer'].refresh_from_db()
        self.assertEqual(self.containers['finishing_mixer'].current_volume_liters, 100)


class ConcurrentOilProcessingTests(OilProcessingFixture, TransactionTestCase):
    def parallel(self, requests):
        barrier = threading.Barrier(len(requests))

        def send(arguments):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                if arguments[0] == 'compensate':
                    return self.compensate(arguments[1]).status_code
                return self.post(*arguments).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=len(requests)) as executor:
            return sorted(executor.map(send, requests))

    def test_simultaneous_different_products_cannot_occupy_line(self):
        self.containers['mixer_other'] = ProductionContainer.objects.create(
            kind='chemical_mixer', number=100, system_code='oil-test-other-mixer', capacity_liters=1000,
        )
        statuses = self.parallel([
            ('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer', '100', 'parallel-diesel'),
            ('chemical-mixer-loading', 'raw_spindle_tank', 'mixer_other', '100', 'parallel-spindle'),
        ])
        self.assertEqual(statuses, [201, 400])
        self.assertEqual(MaterialMovement.objects.count(), 1)

    def test_compensation_and_new_product_cannot_mix_on_different_line_stages(self):
        movements = self.chain('diesel')
        statuses = self.parallel([
            ('compensate', movements[-1]['id']),
            ('chemical-mixer-loading', 'raw_spindle_tank', 'chemical_mixer', '100', 'parallel-after-compensation'),
        ])
        self.assertEqual(statuses, [201, 400])
        products = set(ProductionContainer.objects.filter(
            kind__in=ProductionContainer.SHARED_OIL_KINDS, current_volume_liters__gt=0,
        ).values_list('oil_product', flat=True))
        self.assertEqual(len(products), 1)

    def test_concurrent_duplicate_and_overdraw(self):
        request = ('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer', '400', 'parallel-duplicate')
        self.assertEqual(self.parallel([request, request]), [200, 201])
        self.assertEqual(self.parallel([
            ('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer', '75', 'parallel-first'),
            ('chemical-mixer-loading', 'raw_diesel_tank', 'chemical_mixer', '75', 'parallel-second'),
        ]), [201, 400])
        self.containers['raw_diesel_tank'].refresh_from_db()
        self.assertEqual(self.containers['raw_diesel_tank'].current_volume_liters, 25)

    def test_concurrent_expander_drains_cannot_duplicate_or_overfill(self):
        request = ('sand-mixer-diesel-drain', None, 'finished_diesel_tank', '800', 'expander-duplicate')
        self.assertEqual(self.parallel([request, request]), [200, 201])
        self.assertEqual(self.parallel([
            ('sand-mixer-diesel-drain', None, 'finished_diesel_tank', '200', 'expander-first'),
            ('sand-mixer-diesel-drain', None, 'finished_diesel_tank', '200', 'expander-second'),
        ]), [201, 400])
        tank = self.containers['finished_diesel_tank']
        tank.refresh_from_db()
        self.assertEqual(tank.current_volume_liters, 1000)
        self.assertEqual(MaterialMovement.objects.count(), 2)

    def test_two_final_discharge_requests_cannot_use_the_same_mixer_balance(self):
        self.load_sand_mixer('spindle')
        statuses = self.parallel([
            ('finished-product-loading', 'finishing_mixer', 'finished_spindle_tank', '50', 'parallel-filter-first'),
            ('finished-product-loading', 'finishing_mixer', 'finished_spindle_tank', '50', 'parallel-filter-second'),
        ])
        self.assertEqual(statuses, [201, 400])
        tank = self.containers['finished_spindle_tank']
        tank.refresh_from_db()
        self.assertEqual(tank.current_volume_liters, 50)
