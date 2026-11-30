from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase

from .auth import create_access_token
from .models import (
    AccessGroup, ChemicalMixerDischarge, GroupModuleAccess, MaterialMovement, Module,
    OperationAuditLog, Permission, ProductionContainer, SandMixerDischarge, UserProfile,
    WarehouseDocument, WarehouseMovement,
)


ENDPOINT = '/api/processing/sand-mixer-discharges/'
JOURNAL_ENDPOINT = '/api/processing/journal/'


class SandMixerDischargeTests(TestCase):
    def setUp(self):
        self.operator = get_user_model().objects.create_user('sand-discharge-operator')
        self.admin = get_user_model().objects.create_superuser('sand-discharge-admin')
        self.headers = {'HTTP_AUTHORIZATION': f'Bearer {create_access_token(self.operator)}'}
        self.admin_headers = {'HTTP_AUTHORIZATION': f'Bearer {create_access_token(self.admin)}'}
        UserProfile.objects.filter(user=self.operator).update(group=AccessGroup.objects.get(name='Начальник смены'))
        self.mixer = ProductionContainer.objects.create(
            kind='finishing_mixer', number=91, system_code='sand-discharge-mixer', capacity_liters=100,
            current_volume_liters=20, oil_product='diesel',
        )
        self.inactive = ProductionContainer.objects.create(
            kind='finishing_mixer', number=92, system_code='sand-discharge-inactive', capacity_liters=100, is_active=False,
        )
        self.chemical_mixer = ProductionContainer.objects.create(
            kind='chemical_mixer', number=91, system_code='sand-discharge-chemical', capacity_liters=100,
        )

    def payload(self, **updates):
        return {'mixer_id': self.mixer.pk, 'quantity': '3.125', 'idempotency_key': str(uuid4()), **updates}

    def post(self, payload, headers=None):
        return self.client.post(ENDPOINT, payload, content_type='application/json', **(self.headers if headers is None else headers))

    def test_saves_measured_weight_and_operator_without_changing_stock(self):
        response = self.post(self.payload(discharge_type='waste'))
        self.assertEqual(response.status_code, 201, response.content)
        record = SandMixerDischarge.objects.get(pk=response.json()['id'])
        self.assertEqual((record.mixer, record.quantity, record.created_by), (self.mixer, Decimal('3.125'), self.operator))
        self.assertEqual(response.json()['created_at'], record.created_at.isoformat())
        self.assertEqual(response.json()['quantity_unit'], 'кг')
        self.mixer.refresh_from_db()
        self.assertEqual((self.mixer.current_volume_liters, self.mixer.oil_product), (20, 'diesel'))
        self.assertFalse(MaterialMovement.objects.exists())
        self.assertFalse(WarehouseDocument.objects.exists())
        self.assertFalse(WarehouseMovement.objects.exists())
        self.assertFalse(ChemicalMixerDischarge.objects.exists())

        entries = self.client.get(JOURNAL_ENDPOINT, {'query': 'sand_mixer_discharge'}, **self.admin_headers).json()['items']
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['user'], self.operator.username)
        self.assertEqual(entries[0]['action'], 'sand_mixer_discharge_created')
        self.assertEqual(entries[0]['object_id'], str(record.pk))
        self.assertEqual(entries[0]['changes'], {
            'sand_mixer': self.mixer.display_name, 'discharge_kind': 'Мусор', 'quantity': '3.125', 'quantity_unit': 'кг',
        })

    def test_retries_record_only_one_discharge_and_audit_entry(self):
        payload = self.payload()
        first = self.post(payload)
        repeated = self.post(payload)
        self.assertEqual((first.status_code, repeated.status_code), (201, 200))
        self.assertEqual(first.json(), repeated.json())
        self.assertEqual(self.post({**payload, 'quantity': '3.126'}).status_code, 409)
        self.assertEqual(self.post(payload, self.admin_headers).status_code, 409)
        self.assertEqual(SandMixerDischarge.objects.count(), 1)
        self.assertEqual(OperationAuditLog.objects.filter(object_type='sand_mixer_discharge').count(), 1)

    def test_rejects_wrong_mixer_type_inactive_mixer_and_invalid_weight(self):
        for updates in (
            {'mixer_id': self.chemical_mixer.pk}, {'mixer_id': self.inactive.pk}, {'mixer_id': True},
            {'quantity': '0'}, {'quantity': '-1'}, {'quantity': '1.0001'}, {'quantity': 'NaN'},
            {'quantity': '100000000000'}, {'discharge_type': 'water'},
        ):
            with self.subTest(updates=updates):
                self.assertEqual(self.post(self.payload(**updates)).status_code, 400)
        self.assertFalse(SandMixerDischarge.objects.exists())
        self.assertFalse(OperationAuditLog.objects.filter(object_type='sand_mixer_discharge').exists())

    def test_permission_is_independent_from_chemical_and_warehouse_permissions(self):
        self.assertEqual(self.client.get(ENDPOINT).status_code, 401)
        viewer = get_user_model().objects.create_user('sand-discharge-viewer')
        headers = {'HTTP_AUTHORIZATION': f'Bearer {create_access_token(viewer)}'}
        self.assertEqual(self.client.get(ENDPOINT, **headers).status_code, 403)
        group = AccessGroup.objects.create(name='Sand discharge viewer')
        module = Module.objects.get(code='sand-mixer-discharges')
        grant = GroupModuleAccess.objects.create(group=group, module=module)
        grant.permissions.add(Permission.objects.get(code='view'))
        UserProfile.objects.filter(user=viewer).update(group=group)
        response = self.client.get(ENDPOINT, **headers)
        self.assertEqual(response.status_code, 200)
        mixer_ids = {mixer['id'] for mixer in response.json()['mixers']}
        self.assertIn(self.mixer.pk, mixer_ids)
        self.assertFalse({self.chemical_mixer.pk, self.inactive.pk} & mixer_ids)
        self.assertEqual(self.post(self.payload(), headers).status_code, 403)
        grant.permissions.add(Permission.objects.get(code='create'))
        self.assertEqual(self.post(self.payload(), headers).status_code, 201)
        for path in ('/api/processing/chemical-mixer-discharges/', '/api/warehouse/overview/', JOURNAL_ENDPOINT):
            self.assertEqual(self.client.get(path, **headers).status_code, 403)
        self.assertEqual(self.client.delete(ENDPOINT, **self.headers).status_code, 405)

    def test_discharge_does_not_require_oil_and_protects_equipment_history(self):
        empty_mixer = ProductionContainer.objects.create(
            kind='finishing_mixer', number=93, system_code='sand-discharge-empty', capacity_liters=100,
        )
        self.assertEqual(self.post(self.payload(mixer_id=empty_mixer.pk)).status_code, 201)
        deletion = self.client.delete(f'/api/processing/containers/{empty_mixer.pk}/', **self.admin_headers)
        self.assertEqual(deletion.status_code, 400)
        self.assertTrue(SandMixerDischarge.objects.filter(mixer=empty_mixer).exists())
