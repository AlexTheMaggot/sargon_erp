from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import close_old_connections
from django.test import Client, TestCase, TransactionTestCase
from django.utils import timezone

from .auth import create_access_token
from .models import (
    AccessGroup, City, GroupModuleAccess, LaboratoryAnalysis, MaterialMovement, Module, Permission,
    ProductionContainer, RawMaterialReceipt, ReceiptBatch, Supplier, SupplierPayment, SupplierPaymentAllocation,
    SupplierPaymentCancellation, UserProfile,
)


class SettlementFixture:
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('settlement-admin')
        self.headers = self.auth(self.admin)
        city = City.objects.create(name='Город поставщика')
        self.supplier = Supplier.objects.create(company_name='Поставщик №1', city=city, address='Адрес', phone='123')
        self.other = Supplier.objects.create(company_name='Поставщик №2', city=city, address='Адрес', phone='456')
        self.tank = ProductionContainer.objects.create(
            kind=ProductionContainer.KIND_RECEIVING_TANK,
            number=907, system_code='settlement-receiving-tank', capacity_liters=10000,
        )
        self.url = f'/api/supplier-settlements/{self.supplier.pk}/'
        self.today = timezone.localdate().isoformat()

    def auth(self, user):
        return {'HTTP_AUTHORIZATION': f'Bearer {create_access_token(user)}'}

    def draft(self, quantity='100', unit='liters', supplier=None, receipt=None):
        receipt = receipt or RawMaterialReceipt.objects.create(supplier=supplier or self.supplier)
        batch = ReceiptBatch.objects.create(
            receipt=receipt, sequence_number=receipt.batches.count() + 1, input_quantity=quantity, input_unit=unit,
        )
        LaboratoryAnalysis.objects.create(batch=batch)
        return batch

    def decision(self, batch, *, reject=False):
        response = self.client.patch(f'/api/laboratory/analyses/{batch.laboratory_analysis.pk}/', {
            'density': '0.8000', 'current_temperature': '20', 'is_approved': not reject, 'is_rejected': reject,
        }, content_type='application/json', **self.headers)
        self.assertEqual(response.status_code, 200, response.content)

    def accept(self, *batches):
        distributions = []
        for batch in batches:
            self.decision(batch)
            batch.refresh_from_db()
            distributions.append({'batch_id': batch.pk, 'tank_id': self.tank.pk, 'volume_liters': str(batch.quantity_liters)})
        response = self.client.patch(f'/api/raw-material/receipts/{batches[0].receipt_id}/', {
            'is_completed': True, 'distributions': distributions,
        }, content_type='application/json', **self.headers)
        self.assertEqual(response.status_code, 200, response.content)

    def cost(self, batch, amount, expected=201, headers=None):
        response = self.client.post(f'{self.url}batches/{batch.pk}/cost/', {'total_amount': amount},
                                    content_type='application/json', **(headers or self.headers))
        self.assertEqual(response.status_code, expected, response.content)
        return response.json()

    def pay(self, amount, targets=(), expected=201, headers=None, **kwargs):
        response = self.client.post(f'{self.url}payments/', {
            'amount': amount, 'payment_date': self.today, 'method': 'bank_transfer',
            'batch_ids': [batch.pk for batch in targets], 'request_id': str(uuid4()), **kwargs,
        }, content_type='application/json', **(headers or self.headers))
        self.assertEqual(response.status_code, expected, response.content)
        return response.json()

    def cancel(self, payment, reason='Ошибка записи', expected=201, headers=None):
        response = self.client.post(f"{self.url}payments/{payment['id']}/cancel/", {'reason': reason},
                                    content_type='application/json', **(headers or self.headers))
        self.assertEqual(response.status_code, expected, response.content)
        return response.json()

    def ledger(self, **query):
        response = self.client.get(self.url, query, **self.headers)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def balance(self, debt, free, reserved):
        self.assertEqual(self.ledger()['balance'], {'debt': debt, 'free_advance': free, 'reserved_advance': reserved})


class SupplierSettlementTests(SettlementFixture, TestCase):
    def test_financial_cost_is_separate_and_rates_use_actual_batch_quantities(self):
        kilos = self.draft('800', 'kilograms')
        liters = self.draft('100', receipt=kilos.receipt)
        self.cost(kilos, '4000', expected=400)
        self.accept(kilos, liters)
        self.assertEqual(MaterialMovement.objects.filter(receipt=kilos.receipt).count(), 2)
        report = self.ledger()['report']
        self.assertEqual((report['received_liters'], report['missing_cost_count'], report['incomplete']), ('1100.000', 2, True))
        self.cost(kilos, '4000')
        self.cost(liters, '400')
        batch_rows = {batch['id']: batch for batch in self.ledger()['batches']}
        self.assertEqual(batch_rows[kilos.pk]['quantity_liters'], '1000.000')
        self.assertEqual(batch_rows[liters.pk]['quantity_kg'], '80.0000000')
        for batch in batch_rows.values():
            self.assertEqual((batch['price_per_kg'], batch['price_per_liter']), ('5.0000', '4.0000'))
        self.assertFalse(self.ledger()['report']['incomplete'])
        self.cost(kilos, '4200', expected=200)
        self.balance('4600.00', '0.00', '0.00')
        physical = self.client.get(f'/api/raw-material/receipts/{kilos.receipt_id}/', **self.headers).json()
        self.assertNotIn('total_amount', physical['batches'][0])

    def test_untargeted_advance_skips_unpriced_and_never_moves_existing_allocations(self):
        oldest = self.draft()
        middle = self.draft()
        latest = self.draft()
        for batch in (oldest, middle, latest):
            self.accept(batch)
        self.cost(middle, '100')
        self.cost(latest, '100')
        initial = self.pay('130', method='cash')
        self.cost(oldest, '90')
        entries = {batch['id']: batch for batch in self.ledger()['batches']}
        self.assertEqual((entries[oldest.pk]['paid_amount'], entries[middle.pk]['paid_amount'], entries[latest.pk]['paid_amount']),
                         ('0.00', '100.00', '30.00'))
        second = self.pay('200', method='p2p')
        self.balance('0.00', '40.00', '0.00')
        rows = {payment['id']: payment for payment in self.ledger()['payments']}
        self.assertEqual([item['batch_id'] for item in rows[second['id']]['allocations']], [oldest.pk, latest.pk])
        self.assertTrue(all(item['timing'] == 'postpayment' for item in rows[initial['id']]['allocations']))
        self.cost(latest, '101', expected=409)

    def test_targeted_advance_is_retained_until_rejected_target_releases_surplus(self):
        old_debt = self.draft()
        self.accept(old_debt)
        self.cost(old_debt, '50')
        planned_first = self.draft()
        planned_second = self.draft()
        payment = self.pay('100', (planned_second, planned_first))
        self.balance('50.00', '0.00', '100.00')
        self.accept(planned_first)
        self.cost(planned_first, '30')
        self.balance('50.00', '0.00', '70.00')
        self.decision(planned_second, reject=True)
        self.balance('0.00', '20.00', '0.00')
        rows = self.ledger()['payments'][0]['allocations']
        self.assertEqual([(item['batch_id'], item['amount'], item['timing']) for item in rows], [
            (planned_first.pk, '30.00', 'prepayment'), (old_debt.pk, '50.00', 'postpayment'),
        ])
        self.assertEqual(SupplierPaymentAllocation.objects.filter(payment_id=payment['id']).count(), 2)

    def test_cancellation_is_idempotent_and_preserves_price_lock_and_history(self):
        batch = self.draft()
        self.accept(batch)
        self.cost(batch, '100')
        request_id = str(uuid4())
        payment = self.pay('40', request_id=request_id)
        self.assertEqual(self.pay('40', request_id=request_id, expected=200), payment)
        self.pay('41', request_id=request_id, expected=409)
        self.cancel(payment, reason=' ', expected=400)
        self.cost(batch, '101', expected=409)
        cancellation = self.cancel(payment)
        self.assertEqual(self.cancel(payment, expected=200), cancellation)
        self.balance('100.00', '0.00', '0.00')
        self.cost(batch, '101', expected=409)
        row = self.ledger()['payments'][0]
        self.assertEqual(row['cancellation']['reason'], 'Ошибка записи')
        self.assertEqual(row['allocations'][0]['amount'], '40.00')
        self.assertEqual(SupplierPaymentCancellation.objects.count(), 1)
        self.assertEqual(self.ledger()['report']['paid_amount'], '0.00')
        self.assertEqual(self.client.delete(f'/api/raw-material/receipts/{batch.receipt_id}/', **self.headers).status_code, 423)

    def test_report_periods_use_receipt_and_payment_dates_independently(self):
        yesterday = (timezone.localdate() - timedelta(days=1)).isoformat()
        self.pay('20', payment_date=yesterday)
        batch = self.draft()
        self.accept(batch)
        self.cost(batch, '30')
        before = self.ledger(date_from=yesterday, date_to=yesterday)['report']
        current = self.ledger(date_from=self.today, date_to=self.today)['report']
        self.assertEqual((before['known_cost'], before['paid_amount']), ('0.00', '20.00'))
        self.assertEqual((current['known_cost'], current['paid_amount']), ('30.00', '0.00'))
        self.assertEqual(self.ledger()['payments'][0]['allocations'][0]['timing'], 'prepayment')

    def test_money_and_permissions_are_supplier_scoped(self):
        foreign = self.draft(supplier=self.other)
        self.pay('8', targets=(foreign,), expected=400)
        for value in ('0', '-1', '1.005', 'NaN', 'Infinity'):
            self.pay(value, expected=400)
        self.pay('8', method='other', expected=400)
        self.assertEqual(self.client.get(self.url).status_code, 401)
        operator = get_user_model().objects.create_user('supplier-settlements-operator')
        group = AccessGroup.objects.create(name='Оплата поставщикам')
        UserProfile.objects.filter(user=operator).update(group=group)
        headers = self.auth(operator)
        self.assertEqual(self.client.get(self.url, **headers).status_code, 403)
        grant = GroupModuleAccess.objects.create(group=group, module=Module.objects.get(code='supplier-settlements'))
        grant.permissions.add(Permission.objects.get(code='view'))
        self.assertEqual(self.client.get(self.url, **headers).status_code, 200)
        options = self.client.get('/api/supplier-settlements/', **headers).json()['items']
        supplier = next(item for item in options if item['id'] == self.supplier.pk)
        self.assertEqual((supplier['city']['name'], supplier['address'], supplier['phone']), (self.supplier.city.name, self.supplier.address, self.supplier.phone))
        self.assertEqual(self.client.get('/api/directories/suppliers/', **headers).status_code, 403)
        self.pay('8', headers=headers, expected=403)
        grant.permissions.add(Permission.objects.get(code='create'))
        for path in ('/api/raw-material/receipts/', '/api/laboratory/analyses/', '/api/sales/'):
            self.assertEqual(self.client.get(path, **headers).status_code, 403)
        payment = self.pay('8', headers=headers)
        self.cancel(payment, headers=headers)
        self.balance('0.00', '0.00', '0.00')


class ConcurrentSupplierSettlementTests(SettlementFixture, TransactionTestCase):
    def test_concurrent_payments_do_not_overpay_a_batch_or_double_register_a_request(self):
        batch = self.draft()
        self.accept(batch)
        self.cost(batch, '100')
        barrier = Barrier(3)
        duplicate = str(uuid4())

        def send(key):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return Client().post(f'{self.url}payments/', {
                    'amount': '80', 'payment_date': self.today, 'method': 'cash', 'request_id': key,
                }, content_type='application/json', **self.headers).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=3) as executor:
            self.assertEqual(sorted(executor.map(send, [duplicate, duplicate, str(uuid4())])), [200, 201, 201])
        self.assertEqual(SupplierPayment.objects.count(), 2)
        self.assertEqual(sum((row.amount for row in SupplierPaymentAllocation.objects.all()), Decimal('0')), 100)
        self.balance('0.00', '60.00', '0.00')
