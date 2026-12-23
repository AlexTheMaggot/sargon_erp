from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from importlib import import_module
from threading import Barrier
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.apps import apps
from django.db import close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase

from .auth import create_access_token
from .models import AccessGroup, ContainerMeasurement, GroupModuleAccess, KnowledgeArticle, MaterialMovement, Module, Permission, ProductionContainer, RawMaterialReceipt, ReceiverRun, UserProfile


RECEIVERS = '/api/processing/receiver-runs/'
LOAD = '/api/processing/movements/boiler-to-workshop/'
DIESEL = '/api/processing/movements/workshop-to-raw-diesel-tank/'
SPINDLE = '/api/processing/movements/workshop-to-raw-spindle-tank/'
REJECT = '/api/processing/movements/receiver-to-receiving-tank/'
NIGROL = '/api/processing/movements/workshop-to-nigrol-tank/'
RECONCILIATION = '/api/processing/container-reconciliations/'


class ReactorFixture:
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('receiver-admin')
        self.headers = self.authorization(self.admin)
        self.reactor = self.make_equipment('processing_workshop', 991, 60)
        self.second = self.make_equipment('processing_workshop', 992)
        self.boiler = self.make_equipment('preheating_boiler', 991, 200)
        self.diesel = self.make_equipment('raw_diesel_tank', 991)
        self.spindle = self.make_equipment('raw_spindle_tank', 991)
        self.nigrol = self.make_equipment('nigrol_tank', 991)
        self.receiving = self.make_equipment('receiving_tank', 991, 20)

    def make_equipment(self, kind, number, volume=0):
        return ProductionContainer.objects.create(kind=kind, number=number, system_code=f'test-{kind}-{number}',
                                                 capacity_liters=200, current_volume_liters=volume)

    def authorization(self, user):
        return {'HTTP_AUTHORIZATION': f'Bearer {create_access_token(user)}'}

    def post(self, path, payload, headers=None, client=None):
        return (client or self.client).post(path, {'idempotency_key': str(uuid4()), **payload},
                                            content_type='application/json', **(headers or self.headers))

    def load(self, reactor=None):
        result = self.post(LOAD, {'source_boiler_id': self.boiler.pk,
                                 'destination_workshop_id': (reactor or self.reactor).pk, 'volume_liters': '25'})
        self.assertEqual(result.status_code, 201, result.content)
        return result.json()['id']

    def receiver(self, number, loading_id=None, reactor=None, run_id=None, **extra):
        return self.post(RECEIVERS, {
            'reactor_id': (reactor or self.reactor).pk, 'number': number,
            **({'loading_id': loading_id} if loading_id is not None else {}),
            'action': 'close' if run_id else 'open', 'run_id': run_id, **extra,
        })

    def open_and_close(self, number, loading=None, reactor=None):
        opened = self.receiver(number, loading, reactor)
        self.assertEqual(opened.status_code, 201, opened.content)
        run_id = opened.json()['id']
        closed = self.receiver(number, loading, reactor, run_id=run_id)
        self.assertEqual(closed.status_code, 200, closed.content)
        return run_id

    def drain(self, number, run_id, **extra):
        path, tank = (DIESEL, self.diesel) if number == 1 else (SPINDLE, self.spindle)
        return self.post(path, {'receiver_run_id': run_id, 'destination_tank_id': tank.pk, 'volume_liters': '8.125', **extra})

    def state(self, reactor=None):
        result = self.client.get(RECEIVERS, {'reactor_id': (reactor or self.reactor).pk}, **self.headers)
        self.assertEqual(result.status_code, 200)
        return result.json()['reactor']


class ReactorReceiverTests(ReactorFixture, TestCase):
    def test_confirmed_receiver_overflow_does_not_bypass_receiver_lifecycle(self):
        loading = self.load()
        self.assertEqual(self.receiver(2, loading).status_code, 409)
        opened = self.receiver(1, loading).json()['id']
        self.assertEqual(self.drain(1, opened, volume_liters='250', confirm_balance_warnings=True).status_code, 409)
        self.assertEqual(self.receiver(1, loading, run_id=opened).status_code, 200)
        self.assertEqual(self.drain(1, opened, destination_tank_id=self.spindle.pk,
                                    confirm_balance_warnings=True).status_code, 400)
        result = self.drain(1, opened, volume_liters='250', confirm_balance_warnings=True)
        self.assertEqual(result.status_code, 201, result.content)
        self.assertEqual(result.json()['balance_warnings'], ['destination_overflow'])
        self.assertEqual(self.drain(1, opened, confirm_balance_warnings=True).status_code, 409)
        self.diesel.refresh_from_db()
        self.assertEqual(self.diesel.current_volume_liters, 250)

    def test_sequence_starts_without_loading_and_each_receiver_needs_full_drain(self):
        self.assertEqual(self.state()['next_receivers'], [1])
        self.assertEqual(len(self.state()['receivers']), 4)
        for number in (2, 3, 4):
            self.assertEqual(self.receiver(number).status_code, 409)

        first_run = self.receiver(1, last_run_id=None)
        self.assertEqual(first_run.status_code, 201)
        first_run_id = first_run.json()['id']
        self.assertIsNone(ReceiverRun.objects.get(pk=first_run_id).loading_id)
        self.assertEqual(self.state()['next_receivers'], [])
        self.assertEqual(self.receiver(2).status_code, 409)
        self.assertEqual(self.drain(1, first_run_id).status_code, 409)
        closed = self.receiver(1, run_id=first_run_id)
        self.assertEqual(closed.status_code, 200)
        self.assertLessEqual(closed.json()['opened_at'], closed.json()['closed_at'])
        self.assertEqual(closed.json()['closed_by'], self.admin.username)
        self.assertEqual(self.state()['next_receivers'], [2])
        self.assertEqual(self.receiver(3).status_code, 409)

        second_run = self.receiver(2, last_run_id=first_run_id)
        self.assertEqual(second_run.status_code, 201)
        self.assertEqual(self.drain(1, first_run_id).status_code, 201)
        self.assertEqual(self.receiver(2, run_id=second_run.json()['id']).status_code, 200)
        self.assertEqual(self.state()['next_receivers'], [1, 3])
        self.assertEqual(self.receiver(4).status_code, 409)
        self.open_and_close(3)
        self.assertEqual(self.state()['next_receivers'], [1, 4])
        self.assertEqual(self.receiver(2).status_code, 409)
        self.open_and_close(4)
        self.assertEqual(self.state()['next_receivers'], [1])
        self.assertEqual(self.receiver(2).status_code, 409)
        self.assertEqual(self.drain(2, second_run.json()['id']).status_code, 201)
        self.assertEqual(self.state()['next_receivers'], [1, 2])
        self.assertEqual(self.receiver(3).status_code, 409)
        self.assertEqual(self.receiver(2).status_code, 201)

    def test_loading_does_not_change_sequence_even_during_open_receiver(self):
        self.assertEqual(self.receiver(1, reactor=self.second).status_code, 201)
        first_run = self.receiver(1).json()['id']
        loading = self.load()
        self.assertEqual(self.state()['open_receiver'], 1)
        self.assertEqual(self.state()['next_receivers'], [])
        self.assertEqual(self.receiver(1, run_id=first_run).status_code, 200)
        self.assertEqual(self.state()['next_receivers'], [2])
        self.assertEqual(self.drain(1, first_run).status_code, 201)
        second_run = self.receiver(2).json()['id']
        reloaded = self.load()
        self.assertEqual(self.state()['open_receiver'], 2)
        self.assertEqual(self.state()['next_receivers'], [])
        self.assertEqual(self.receiver(1).status_code, 409)
        self.assertEqual(self.receiver(2, run_id=second_run).status_code, 200)
        self.assertEqual(self.state()['next_receivers'], [1, 3])
        self.load()
        self.assertEqual(self.state()['next_receivers'], [1, 3])
        self.assertEqual(self.receiver(3, last_run_id=first_run).status_code, 409)
        self.assertEqual(self.receiver(3, loading, last_run_id=second_run).status_code, 201)
        for movement_id in (loading, reloaded):
            self.assertEqual(self.post(f'/api/processing/movements/{movement_id}/compensate/', {'reason': 'Проверка'}).status_code, 400)
        self.assertEqual(self.state(self.second)['open_receiver'], 1)

    def test_first_receiver_can_be_selected_after_each_spindle_receiver(self):
        for number in (2, 3, 4):
            with self.subTest(number=number):
                reactor = self.make_equipment('processing_workshop', 993 + number)
                first_run = self.open_and_close(1, reactor=reactor)
                for current in range(2, number + 1):
                    self.open_and_close(current, reactor=reactor)
                next_number = 2 if number == 4 else number + 1
                self.assertNotIn(1, self.state(reactor)['next_receivers'])
                self.assertEqual(self.receiver(1, reactor=reactor).status_code, 409)
                self.assertEqual(self.drain(1, first_run).status_code, 201)
                expected = [1] if number == 4 else [1, next_number]
                self.assertEqual(self.state(reactor)['next_receivers'], expected)
                self.open_and_close(1, reactor=reactor)
                self.assertEqual(self.state(reactor)['next_receivers'], [])
                second_run = self.state(reactor)['receivers'][1]['run']['id']
                self.assertEqual(self.drain(2, second_run).status_code, 201)
                self.assertEqual(self.state(reactor)['next_receivers'], [2])

    def test_discharge_has_one_destination_and_can_be_retried_without_double_credit(self):
        loading = self.load()
        run_id = self.open_and_close(1, loading)
        self.assertEqual(self.drain(2, run_id).status_code, 409)
        self.assertEqual(self.drain(1, run_id, destination_tank_id=self.spindle.pk).status_code, 400)
        self.assertEqual(self.drain(1, run_id, volume_liters='200.001').status_code, 400)
        key = str(uuid4())
        first = self.drain(1, run_id, idempotency_key=key)
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(self.drain(1, run_id, idempotency_key=key).status_code, 200)
        self.assertEqual(self.drain(1, run_id).status_code, 409)
        self.assertEqual(self.drain(1, run_id, idempotency_key=key, volume_liters='1').status_code, 409)
        self.diesel.refresh_from_db()
        self.reactor.refresh_from_db()
        self.assertEqual(self.diesel.current_volume_liters, Decimal('8.125'))
        self.assertEqual(self.reactor.current_volume_liters, 60)
        self.assertEqual(first.json()['receiver_run_id'], run_id)
        self.assertEqual(self.state()['receivers'][0]['run']['status'], 'drained')

    def test_any_receiver_can_return_to_selected_tank_without_counting_as_receipt(self):
        loading = self.load()
        other_tank = self.make_equipment('receiving_tank', 992)
        payload = {'destination_tank_id': other_tank.pk, 'volume_liters': '8.125'}
        for number in (1, 2, 3, 4):
            with self.subTest(number=number):
                run_id = self.open_and_close(number, loading)
                self.assertIn(run_id, [item['id'] for item in self.client.get(REJECT, **self.headers).json()['items']])
                response = self.post(REJECT, {**payload, 'receiver_run_id': run_id})
                self.assertEqual(response.status_code, 201, response.content)
                self.assertEqual(response.json()['receiver_run_id'], run_id)
                self.assertEqual(response.json()['destination'], other_tank.display_name)
                self.assertEqual(response.json()['created_by'], self.admin.username)
                self.assertTrue(response.json()['moved_at'])
                self.assertEqual(self.drain(number, run_id).status_code, 409)
                self.assertEqual(self.state()['receivers'][number - 1]['run']['status'], 'drained')
        self.assertEqual(self.client.get(REJECT, **self.headers).json()['items'], [])
        overview = self.client.get('/api/dashboard/overview/', **self.headers).json()
        self.assertEqual(overview['receiving_tanks']['current_volume_liters'], '52.500')
        self.assertEqual(overview['reception']['accepted_today_liters'], '0.000')
        self.assertFalse(RawMaterialReceipt.objects.exists())
        self.reactor.refresh_from_db()
        self.assertEqual(self.reactor.current_volume_liters, 60)
        self.assertEqual(self.receiver(2, loading).status_code, 201)
        journal = self.client.get('/api/processing/journal/', {
            'movement_type': MaterialMovement.TYPE_RECEIVER_TO_RECEIVING_TANK,
        }, **self.headers).json()
        self.assertEqual(journal['total'], 4)
        self.assertEqual(journal['items'][0]['product_name'], 'Отработанное масло')

    def test_return_rejects_open_drained_and_invalid_tank_then_replays_same_request(self):
        loading = self.load()
        run_id = self.receiver(1, loading).json()['id']
        payload = {'receiver_run_id': run_id, 'destination_tank_id': self.receiving.pk, 'volume_liters': '8'}
        self.assertEqual(self.post(REJECT, payload).status_code, 409)
        self.assertEqual(self.receiver(1, loading, run_id=run_id).status_code, 200)
        self.assertEqual(self.post(REJECT, {**payload, 'volume_liters': '180.001'}).status_code, 400)
        self.assertEqual(self.post(REJECT, {**payload, 'destination_tank_id': self.diesel.pk}).status_code, 400)
        inactive = self.make_equipment('receiving_tank', 992)
        inactive.is_active = False
        inactive.save(update_fields=['is_active'])
        self.assertEqual(self.post(REJECT, {**payload, 'destination_tank_id': inactive.pk}).status_code, 400)
        self.assertEqual(self.state()['receivers'][0]['run']['status'], 'waiting')
        key = str(uuid4())
        first = self.post(REJECT, {**payload, 'idempotency_key': key})
        self.assertEqual(first.status_code, 201, first.content)
        replay = self.post(REJECT, {**payload, 'idempotency_key': key})
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()['id'], first.json()['id'])
        self.assertEqual(self.post(REJECT, payload).status_code, 409)
        normal_run = self.open_and_close(2, loading)
        self.assertEqual(self.drain(2, normal_run).status_code, 201)
        self.assertEqual(self.post(REJECT, {**payload, 'receiver_run_id': normal_run}).status_code, 409)
        self.receiving.refresh_from_db()
        self.assertEqual(self.receiving.current_volume_liters, 28)

    def test_return_can_be_reversed_before_tank_is_used(self):
        run_id = self.open_and_close(1, self.load())
        payload = {'receiver_run_id': run_id, 'destination_tank_id': self.receiving.pk, 'volume_liters': '8'}
        first = self.post(REJECT, payload).json()
        reversed_return = self.post(f"/api/processing/movements/{first['id']}/compensate/", {'reason': 'Неверный бак'})
        self.assertEqual(reversed_return.status_code, 201, reversed_return.content)
        self.receiving.refresh_from_db()
        self.assertEqual(self.receiving.current_volume_liters, 20)
        self.assertEqual(self.state()['receivers'][0]['run']['status'], 'waiting')
        second = self.post(REJECT, payload).json()
        reloaded = self.post('/api/processing/movements/tank-to-boiler/', {
            'source_tank_id': self.receiving.pk, 'destination_boiler_id': self.boiler.pk, 'volume_liters': '1',
        })
        self.assertEqual(reloaded.status_code, 201, reloaded.content)
        denied = self.post(f"/api/processing/movements/{second['id']}/compensate/", {'reason': 'После загрузки'})
        self.assertEqual(denied.status_code, 400)
        self.assertIn('уже загружали котёл', denied.json()['detail'])

    def test_reject_drain_permission_only_grants_receiving_tank_reference_data(self):
        run_id = self.open_and_close(1, self.load())
        operator = get_user_model().objects.create_user('reject-outlet-operator')
        group = AccessGroup.objects.create(name='Только слив брака')
        UserProfile.objects.filter(user=operator).update(group=group)
        access = GroupModuleAccess.objects.create(group=group, module=Module.objects.get(code='receiver-reject-drain'))
        access.permissions.add(Permission.objects.get(code='view'))
        headers = self.authorization(operator)
        tank_path = '/api/processing/receiving-tanks/'
        tanks = self.client.get(tank_path, **headers)
        self.assertEqual(tanks.status_code, 200)
        receiving = next(tank for tank in tanks.json()['items'] if tank['id'] == self.receiving.pk)
        self.assertEqual(receiving['free_volume_liters'], '180.000')
        self.assertNotIn('capacity_liters', receiving)
        self.assertEqual(self.client.get(REJECT, **headers).json()['items'][0]['id'], run_id)
        for path in (RECEIVERS, DIESEL, SPINDLE, '/api/raw-material/receipts/'):
            self.assertEqual(self.client.get(path, **headers).status_code, 403)
        payload = {'receiver_run_id': run_id, 'destination_tank_id': self.receiving.pk, 'volume_liters': '8'}
        self.assertEqual(self.post(REJECT, payload, headers).status_code, 403)
        access.permissions.add(Permission.objects.get(code='create'))
        self.assertEqual(self.post(REJECT, payload, headers).status_code, 201)
        self.assertEqual(self.post(tank_path, {'number': 6, 'capacity_liters': 100}, headers).status_code, 403)

    def test_last_actual_remains_unchanged_by_loading_nigrol_and_late_drain(self):
        loading = self.load()
        run_id = self.open_and_close(1, loading)
        self.reactor.refresh_from_db()
        saved = self.post(RECONCILIATION, {'measurements': [{
            'container_id': self.reactor.pk, 'version': self.reactor.updated_at.isoformat(), 'actual_liters': '42.125',
        }]})
        self.assertEqual(saved.status_code, 201, saved.content)
        self.assertEqual(saved.json()['summary']['comparable_count'], 0)
        row = saved.json()['measurements'][0]
        self.assertIsNone(row['expected_liters'])
        self.assertEqual(row['actual_liters'], '42.125')
        self.assertIsNone(ContainerMeasurement.objects.get().expected_liters)
        self.assertEqual(self.drain(1, run_id).status_code, 201)
        self.assertEqual(self.post(NIGROL, {
            'source_workshop_id': self.reactor.pk, 'destination_tank_id': self.nigrol.pk, 'volume_liters': '5',
        }).status_code, 201)
        self.load()
        overview = self.client.get('/api/dashboard/overview/', **self.headers).json()
        reactor = next(item for item in overview['processing_reactors']['items'] if item['id'] == self.reactor.pk)
        self.assertEqual(reactor['measured_liters'], '42.125')
        self.assertEqual(reactor['measured_at'], row['measured_at'])
        self.assertEqual(overview['nigrol_tanks']['items'][0]['current_volume_liters'], '5.000')

    def test_access_is_isolated_and_used_loading_cannot_be_cancelled(self):
        loading = self.load()
        run_id = self.open_and_close(1, loading)
        cancelled = self.post(f'/api/processing/movements/{loading}/compensate/', {'reason': 'Проверка'})
        self.assertEqual(cancelled.status_code, 400)
        operator = get_user_model().objects.create_user('receiver-outlet-operator')
        group = AccessGroup.objects.create(name='Только слив солярки')
        UserProfile.objects.update_or_create(user=operator, defaults={'group': group})
        access = GroupModuleAccess.objects.create(group=group, module=Module.objects.get(code='raw-diesel-tank-loading'))
        access.permissions.add(Permission.objects.get(code='view'))
        headers = self.authorization(operator)
        self.assertEqual(self.client.get(RECEIVERS, **headers).status_code, 403)
        self.assertEqual(self.client.get(SPINDLE, **headers).status_code, 403)
        self.assertEqual(self.client.get(DIESEL, **headers).json()['items'][0]['id'], run_id)
        payload = {'receiver_run_id': run_id, 'destination_tank_id': self.diesel.pk, 'volume_liters': '8'}
        self.assertEqual(self.post(DIESEL, payload, headers).status_code, 403)
        access.permissions.add(Permission.objects.get(code='create'))
        self.assertEqual(self.post(DIESEL, payload, headers).status_code, 201)

    def test_unused_loading_can_still_be_cancelled_independently(self):
        run_id = self.open_and_close(1)
        self.assertEqual(self.drain(1, run_id).status_code, 201)
        loading = self.load()
        response = self.post(f'/api/processing/movements/{loading}/compensate/', {'reason': 'Ошибочная загрузка'})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.state()['next_receivers'], [2])
        self.assertEqual(self.receiver(2).status_code, 201)

    def test_existing_loading_link_is_preserved_without_resetting_sequence(self):
        loading = self.load()
        first_run = self.open_and_close(1)
        ReceiverRun.objects.filter(pk=first_run).update(loading_id=loading)
        self.load()
        self.assertEqual(self.state()['next_receivers'], [2])
        second_run = self.receiver(2).json()['id']
        self.assertEqual(ReceiverRun.objects.get(pk=first_run).loading_id, loading)
        self.assertIsNone(ReceiverRun.objects.get(pk=second_run).loading_id)

    def test_drain_cancellation_releases_slot_without_inventing_balance(self):
        loading = self.load()
        run_id = self.open_and_close(1, loading)
        movement = self.drain(1, run_id).json()
        response = self.post(f"/api/processing/movements/{movement['id']}/compensate/", {'reason': 'Неверный бак'})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.state()['receivers'][0]['run']['status'], 'waiting')
        self.assertEqual(self.drain(1, run_id).status_code, 201)
        self.open_and_close(2)
        self.assertEqual(self.receiver(1).status_code, 201)
        current = MaterialMovement.objects.get(receiver_run_id=run_id, is_compensated=False)
        response = self.post(f'/api/processing/movements/{current.pk}/compensate/', {'reason': 'Поздняя отмена'})
        self.assertEqual(response.status_code, 400)


class ReceiverGuideTests(TestCase):
    def test_seeded_guide_is_updated_but_custom_content_is_preserved(self):
        migration = import_module('api.migrations.0075_independent_receiver_sequence')
        guide = KnowledgeArticle.objects.get(content__contains=migration.NEW_SEQUENCE)
        updated_content = guide.content
        old_content = updated_content.replace(migration.NEW_SEQUENCE, migration.OLD_SEQUENCE)
        guide.content = old_content
        guide.save(update_fields=['content'])
        with connection.schema_editor() as schema_editor:
            migration.refresh_receiver_guide(apps, schema_editor)
            migration.refresh_receiver_guide(apps, schema_editor)
        guide.refresh_from_db()
        self.assertEqual(guide.content, updated_content)
        guide.content = old_content + '\n\nПользовательские указания.'
        guide.save(update_fields=['content'])
        with connection.schema_editor() as schema_editor:
            migration.refresh_receiver_guide(apps, schema_editor)
        guide.refresh_from_db()
        self.assertEqual(guide.content, old_content + '\n\nПользовательские указания.')


class ConcurrentReceiverTests(ReactorFixture, TransactionTestCase):
    def test_return_and_normal_drain_cannot_both_credit_tanks(self):
        run_id = self.open_and_close(1, self.load())
        barrier = Barrier(2)

        def send(path, tank_id):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                payload = {'receiver_run_id': run_id, 'destination_tank_id': tank_id, 'volume_liters': '10'}
                return self.post(path, payload, client=Client()).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = [executor.submit(send, REJECT, self.receiving.pk), executor.submit(send, DIESEL, self.diesel.pk)]
            self.assertEqual(sorted(result.result() for result in outcomes), [201, 409])
        self.receiving.refresh_from_db()
        self.diesel.refresh_from_db()
        self.assertEqual(self.receiving.current_volume_liters + self.diesel.current_volume_liters, 30)
        self.assertEqual(MaterialMovement.objects.filter(receiver_run_id=run_id, is_compensated=False).count(), 1)

    def test_repeat_open_requests_produce_one_timed_record(self):
        loading = self.load()
        payload = {'reactor_id': self.reactor.pk, 'number': 1, 'loading_id': loading,
                   'action': 'open', 'idempotency_key': str(uuid4())}
        barrier = Barrier(2)

        def send():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return self.post(RECEIVERS, payload, client=Client()).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = [executor.submit(send), executor.submit(send)]
            self.assertEqual(sorted(result.result() for result in outcomes), [200, 201])
        self.assertEqual(ReceiverRun.objects.count(), 1)

    def test_concurrent_alternative_openings_allow_only_one(self):
        first_run = self.open_and_close(1)
        self.assertEqual(self.drain(1, first_run).status_code, 201)
        latest_run = self.open_and_close(2)
        barrier = Barrier(2)

        def send(number):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return self.post(RECEIVERS, {'reactor_id': self.reactor.pk, 'number': number, 'action': 'open',
                                             'last_run_id': latest_run}, client=Client()).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = [executor.submit(send, number) for number in (1, 3)]
            self.assertEqual(sorted(result.result() for result in outcomes), [201, 409])
        self.assertEqual(ReceiverRun.objects.filter(reactor=self.reactor, closed_at__isnull=True).count(), 1)
