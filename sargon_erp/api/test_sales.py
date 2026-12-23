import json
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from .auth import create_access_token
from .models import (
    AccessGroup, GroupModuleAccess, InventoryCategory, InventoryItem, MaterialMovement, Module,
    Permission, ProductionContainer, SalesBuyer, SalesDeal, SalesPayment, UnitOfMeasure, Warehouse,
    WarehouseBalance, WarehouseDocument,
)


class SalesTests(TestCase):
    def setUp(self):
        group = AccessGroup.objects.get(name='Менеджеры продаж')
        self.manager = get_user_model().objects.create_user('sales-manager-test')
        self.manager.access_profile.group = group
        self.manager.access_profile.save()
        self.date = timezone.localdate().isoformat()
        self.buyer_body = {'name': 'Тестовый покупатель', 'phone': '+99800', 'address': 'Тестовый адрес'}
        self.buyer = self.sales('POST', 'buyers/', self.buyer_body, status=201).json()['id']
        self.other_buyer = self.sales('POST', 'buyers/', {
            'name': 'Другой покупатель', 'phone': '+99801', 'address': 'Другой адрес',
        }, status=201).json()['id']
        self.stockroom = Warehouse.objects.create(name='Тестовый склад продаж')
        unit, _ = UnitOfMeasure.objects.get_or_create(symbol='шт', defaults={'name': 'Штуки продаж'})
        category = InventoryCategory.objects.create(name='Тестовая категория продаж')
        self.packaged_item = InventoryItem.objects.create(name='Продажи: товар в таре', category=category, unit=unit)
        WarehouseBalance.objects.create(warehouse=self.stockroom, item=self.packaged_item, quantity=20, average_unit_cost='13.65')
        self.tank = ProductionContainer.objects.create(
            kind=ProductionContainer.KIND_FINISHED_DIESEL_TANK, number=101, system_code='sales-test-diesel',
            capacity_liters=1000, current_volume_liters=500,
        )
        self.bulk_body = {'name': 'Продажи: налив', 'kind': 'bulk', 'price': '10.50', 'tank_ids': [self.tank.pk]}
        self.bulk = self.sales('POST', 'products/', self.bulk_body).json()['id']
        self.packaged = self.sales('POST', 'products/', {
            'name': 'Продажи: товар 5 л', 'kind': 'packaged', 'price': '100', 'item_id': self.packaged_item.pk,
        }, status=201).json()['id']

    def sales(self, method, path, body=None, user=None, status=None):
        result = self.client.generic(
            method, '/api/sales/' + path, json.dumps(body) if body is not None else '',
            content_type='application/json', HTTP_AUTHORIZATION='Bearer ' + create_access_token(user or self.manager),
        )
        if status is not None:
            self.assertEqual(result.status_code, status, result.content)
        return result

    def draft(self, buyer=None):
        return self.sales('POST', 'deals/', {'buyer_id': buyer or self.buyer}, status=201).json()

    def edit(self, deal, lines, terms='postpaid', **kwargs):
        return self.sales('PATCH', f"deals/{deal['id']}/", {
            'revision': deal['revision'], 'terms': terms, 'planned_date': self.date, 'lines': lines, **kwargs,
        }, status=200).json()

    def ship(self, deal, sources, status=200):
        return self.sales('POST', f"deals/{deal['id']}/ship/", {
            'revision': deal['revision'], 'shipment_date': self.date,
            'sources': {line['id']: source for line, source in zip(deal['lines'], sources)},
        }, status=status)

    def payment(self, deal, kind, amount, method='cash', key=None, status=201, **kwargs):
        return self.sales('POST', f"deals/{deal['id']}/payments/", {
            'request_id': key or str(uuid4()), 'payment_date': self.date, 'kind': kind,
            'amount': str(amount), 'method': method, **kwargs,
        }, status=status)

    def deposit(self, amount, key=None, status=201, buyer=None):
        return self.sales('POST', f'buyers/{buyer or self.buyer}/payments/', {
            'request_id': key or str(uuid4()), 'payment_date': self.date, 'amount': str(amount),
        }, status=status)

    def balance(self, item):
        return WarehouseBalance.objects.get(warehouse=self.stockroom, item=item)

    def test_sales_access(self):
        outsider = get_user_model().objects.create_user('sales-outsider-test')
        self.sales('GET', '', user=outsider, status=403)
        other_manager = get_user_model().objects.create_user('sales-other-manager-test')
        other_manager.access_profile.group = self.manager.access_profile.group
        other_manager.access_profile.save()
        deal = self.draft()
        self.assertEqual(self.sales('GET', '', user=other_manager, status=200).json()['deals'][0]['id'], deal['id'])
        self.sales('PATCH', f"deals/{deal['id']}/", {'revision': deal['revision']}, user=other_manager, status=200)
        self.sales('GET', f'buyers/{self.buyer}/payments/', user=outsider, status=403)
        group = AccessGroup.objects.create(name='Только создание продаж')
        link = GroupModuleAccess.objects.create(group=group, module=Module.objects.get(code='sales'))
        link.permissions.add(Permission.objects.get(code='create'))
        outsider.access_profile.group = group
        outsider.access_profile.save()
        self.sales('POST', f'buyers/{self.buyer}/', {}, user=outsider, status=405)
        self.sales('PATCH', f'buyers/{self.buyer}/', self.buyer_body, user=outsider, status=403)

    def test_buyer_requires_name_phone_and_address_on_create_and_edit(self):
        for field in self.buyer_body:
            with self.subTest(field=field):
                body = {**self.buyer_body, field: ' '}
                self.sales('POST', 'buyers/', body, status=400)
                self.sales('PATCH', f'buyers/{self.buyer}/', body, status=400)
        buyer = self.sales('PATCH', f'buyers/{self.buyer}/', {
            **self.buyer_body, 'name': 'Новое имя', 'tax_number': '', 'comment': '', 'balance': '900',
        }, status=200).json()
        self.assertEqual((buyer['name'], buyer['balance']), ('Новое имя', '0.00'))
        overview = self.sales('GET', '', status=200).json()
        self.assertEqual(len(overview['buyers']), 2)
        self.assertNotIn('companies', overview)
        self.assertNotIn('contacts', overview)

    def test_kanban_price_snapshot_and_postpayment_debt(self):
        deal = self.draft()
        self.assertEqual(deal['status'], 'draft')
        deal = self.edit(deal, [{'product_id': self.bulk, 'quantity': '10'}])
        self.assertEqual(deal['status'], 'confirmed')
        line = deal['lines'][0]
        self.assertEqual(line['price'], '10.50')
        self.sales('PATCH', f'products/{self.bulk}/', {**self.bulk_body, 'price': '30'}, status=200)
        deal = self.edit(deal, [{'id': line['id'], 'product_id': self.bulk, 'quantity': '9'}])
        self.assertEqual(deal['total'], '94.50')
        self.assertEqual(deal['debt'], '0.00')
        deal = self.ship(deal, [self.tank.pk]).json()
        self.assertEqual((deal['status'], deal['debt'], deal['shipment_date']), ('shipped', '94.50', self.date))
        self.assertEqual(SalesBuyer.objects.get(pk=self.buyer).balance, Decimal('0.00'))
        self.sales('POST', f"deals/{deal['id']}/cancel/", {'revision': deal['revision']}, status=423)
        self.sales('PATCH', f"deals/{deal['id']}/", {'revision': deal['revision']}, status=423)
        self.ship(deal, [self.tank.pk], status=423)
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.current_volume_liters, 491)
        paid = self.payment(deal, 'direct', 10, method='card').json()
        self.assertEqual(paid['debt'], '84.50')

    def test_exactly_one_buyer_and_cannot_change_after_creation(self):
        self.sales('POST', 'deals/', {}, status=400)
        deal = self.draft(self.other_buyer)
        self.assertEqual(deal['buyer_id'], self.other_buyer)
        self.assertNotIn('company_id', deal)
        self.assertNotIn('contact_id', deal)
        self.assertEqual(deal['customer_name'], 'Другой покупатель')
        self.sales('PATCH', f"deals/{deal['id']}/", {
            'revision': deal['revision'], 'buyer_id': self.buyer,
        }, status=423)
        with self.assertRaises(IntegrityError), transaction.atomic():
            SalesDeal.objects.create()

    def test_each_buyer_has_an_independent_balance_and_direct_payments_stay_on_the_deal(self):
        self.deposit(100)
        deal = self.draft(self.other_buyer)
        other_deal = self.draft(self.other_buyer)
        deal = self.edit(deal, [{'product_id': self.bulk, 'quantity': '10', 'price': '10'}])
        self.payment(deal, 'balance', 10, status=400)
        self.deposit(20, buyer=self.other_buyer)
        self.payment(deal, 'balance', 10)
        self.payment(deal, 'direct', 30, method='card')
        paid = self.payment(deal, 'direct', 10, method='bank').json()
        deal = self.edit(deal, [{**deal['lines'][0], 'quantity': '3'}])
        self.assertEqual(deal['overpayment'], '10.00')
        transfer = next(row for row in paid['payments'] if row['method'] == 'bank' and row['kind'] == 'direct')
        self.payment(deal, 'refund', 10, refund_of=transfer['id'])
        shipped = self.ship(deal, [self.tank.pk]).json()
        self.assertEqual((shipped['paid'], shipped['debt'], shipped['overpayment']), ('30.00', '0.00', '0.00'))
        self.assertEqual(SalesBuyer.objects.get(pk=self.buyer).balance, 100)
        history = self.sales('GET', f'buyers/{self.other_buyer}/payments/', status=200).json()
        self.assertEqual(history['balance'], '20.00')
        self.assertCountEqual([row['kind'] for row in history['payments']], ['deposit', 'balance', 'balance_return'])
        self.assertFalse(SalesPayment.objects.filter(deal_id=deal['id']).exclude(buyer_id=self.other_buyer).exists())
        self.assertFalse(SalesPayment.objects.filter(deal_id=other_deal['id']).exists())

    def test_balance_and_mixed_payments_refund_only_actual_cash(self):
        key = str(uuid4())
        self.deposit(100, key)
        self.deposit(100, key)
        self.deposit(101, key, status=409)
        self.assertEqual(SalesPayment.objects.filter(kind='deposit').count(), 1)
        deal = self.edit(self.draft(), [{'product_id': self.bulk, 'quantity': '10', 'price': '10'}], terms='mixed', advance_percent='40')
        second_deal = self.edit(self.draft(), [{'product_id': self.bulk, 'quantity': '10', 'price': '10'}])
        self.payment(second_deal, 'balance', 30)
        self.payment(deal, 'balance', 25)
        self.payment(deal, 'direct', 30, method='card')
        paid = self.payment(deal, 'direct', 20).json()
        self.assertEqual(SalesBuyer.objects.get(pk=self.buyer).balance, 45)
        deal = self.edit(deal, [{**deal['lines'][0], 'quantity': '4'}])
        self.assertEqual((deal['paid'], deal['overpayment']), ('50.00', '10.00'))
        self.assertEqual(SalesBuyer.objects.get(pk=self.buyer).balance, 70)
        cancelled = self.sales('POST', f"deals/{deal['id']}/cancel/", {'revision': deal['revision']}, status=200).json()
        self.assertEqual((cancelled['status'], cancelled['overpayment']), ('cancelled', '50.00'))
        cash = next(row for row in paid['payments'] if row['method'] == 'cash')
        self.payment(cancelled, 'refund', 21, refund_of=cash['id'], status=400)
        refund_key = str(uuid4())
        self.assertEqual(self.payment(cancelled, 'refund', 20, refund_of=cash['id'], key=refund_key).json()['overpayment'], '30.00')
        self.payment(cancelled, 'refund', 20, refund_of=cash['id'], key=refund_key, status=200)
        self.assertEqual(SalesPayment.objects.filter(kind='refund').count(), 1)
        self.sales('POST', f"deals/{second_deal['id']}/cancel/", {'revision': second_deal['revision']}, status=200)
        self.assertEqual(SalesBuyer.objects.get(pk=self.buyer).balance, 100)

    def test_packaged_goods_only_require_a_warehouse_item(self):
        overview = self.sales('GET', '', status=200).json()
        self.assertNotIn('packaging', overview)
        product = next(product for product in overview['products'] if product['id'] == self.packaged)
        self.assertEqual(product['tank_ids'], [])
        self.assertEqual(product['item_id'], self.packaged_item.pk)
        self.sales('POST', 'packaging/', {}, status=404)
        deal = self.edit(self.draft(), [{'product_id': self.packaged, 'quantity': '6'}])
        self.ship(deal, [self.stockroom.pk])
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.current_volume_liters, 500)
        self.assertEqual(self.balance(self.packaged_item).quantity, 14)
        self.assertFalse(MaterialMovement.objects.filter(movement_type__in=MaterialMovement.SALES_TYPES).exists())

    def test_mixed_shipment_rolls_back_if_either_source_is_insufficient(self):
        deal = self.edit(self.draft(), [
            {'product_id': self.bulk, 'quantity': '501'},
            {'product_id': self.packaged, 'quantity': '6'},
        ], terms='prepaid')
        self.ship(deal, [self.tank.pk, self.stockroom.pk], status=400)
        self.assertEqual(self.balance(self.packaged_item).quantity, 20)
        self.assertFalse(WarehouseDocument.objects.filter(sales_operation='shipment').exists())
        deal = self.edit(deal, [{**deal['lines'][0], 'quantity': '40'}, deal['lines'][1]])
        shipped = self.ship(deal, [self.tank.pk, self.stockroom.pk]).json()
        self.assertEqual(shipped['status'], 'shipped')
        self.assertEqual(shipped['paid'], '0.00')
        self.assertEqual(self.balance(self.packaged_item).quantity, 14)
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.current_volume_liters, 460)
        self.assertEqual(MaterialMovement.objects.filter(movement_type='sales_shipment').count(), 1)

    def test_accounting_entries_cannot_be_reversed_independently(self):
        deal = self.edit(self.draft(), [
            {'product_id': self.bulk, 'quantity': '1'},
            {'product_id': self.packaged, 'quantity': '1'},
        ])
        self.ship(deal, [self.tank.pk, self.stockroom.pk])
        admin = get_user_model().objects.create_superuser('sales-test-admin')
        auth = {'HTTP_AUTHORIZATION': 'Bearer ' + create_access_token(admin)}
        document = WarehouseDocument.objects.get(sales_operation='shipment')
        response = self.client.post(f'/api/warehouse/documents/{document.pk}/cancel/', **auth)
        self.assertEqual(response.status_code, 423, response.content)
        movement = MaterialMovement.objects.get(movement_type='sales_shipment')
        response = self.client.post(
            f'/api/processing/movements/{movement.pk}/compensate/', json.dumps({'reason': 'test'}),
            content_type='application/json', **auth,
        )
        self.assertEqual(response.status_code, 400, response.content)


class SalesBuyersMigrationTests(TransactionTestCase):
    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_preserves_company_balance_contact_deal_and_shipment(self):
        before = [('api', '0071_supplier_settlements')]
        after = [('api', '0072_unify_sales_buyers')]
        executor = MigrationExecutor(connection)
        executor.migrate(before)
        old = executor.loader.project_state(before).apps.get_model
        try:
            contact = old('api', 'SalesContact').objects.create(full_name='Previous customer', phone='+99801')
            company = old('api', 'SalesCompany').objects.create(
                name='Previous company', address='Company address', balance=75, comment='Original note',
            )
            company.contacts.add(contact)
            company_deal = old('api', 'SalesDeal').objects.create(company=company)
            day = timezone.localdate()
            shipped = old('api', 'SalesDeal').objects.create(
                contact=contact, status='shipped', shipment_date=day, shipped_at=timezone.now(), total=100,
            )
            payments = old('api', 'SalesPayment').objects
            deposit = payments.create(company=company, kind='deposit', method='bank', amount=75, payment_date=day)
            direct = payments.create(deal=shipped, kind='direct', method='card', amount=100, payment_date=day)
            tank = old('api', 'ProductionContainer').objects.create(
                kind='finished_diesel_tank', number=141, system_code='migration-sales-buyer',
                capacity_liters=200, current_volume_liters=90,
            )
            movement = old('api', 'MaterialMovement').objects.create(
                movement_number='previous-sale', movement_type='sales_shipment', source_container=tank,
                volume_liters=10, source_volume_before=100, source_volume_after=90,
            )
            product = old('api', 'SalesProduct').objects.create(
                name='Previous product', kind='bulk', price=10, tank_kind=tank.kind,
            )
            line = old('api', 'SalesDealLine').objects.create(
                deal=shipped, product=product, product_name=product.name, tank=tank,
                quantity=10, price=10, total=100, material_movement=movement,
            )
        finally:
            MigrationExecutor(connection).migrate(after)
        self.assertEqual(SalesBuyer.objects.count(), 2)
        migrated_company = SalesBuyer.objects.get(pk=company.pk)
        self.assertEqual((migrated_company.phone, migrated_company.balance), (contact.phone, 75))
        self.assertIn(contact.full_name, migrated_company.comment)
        self.assertIn('Original note', migrated_company.comment)
        self.assertEqual(SalesDeal.objects.get(pk=company_deal.pk).buyer_id, company.pk)
        self.assertEqual(SalesPayment.objects.get(pk=deposit.pk).buyer_id, company.pk)
        migrated_deal = SalesDeal.objects.get(pk=shipped.pk)
        self.assertNotEqual(migrated_deal.buyer_id, company.pk)
        self.assertEqual((migrated_deal.buyer.name, migrated_deal.buyer.address), (contact.full_name, ''))
        self.assertEqual(SalesPayment.objects.get(pk=direct.pk).buyer_id, migrated_deal.buyer_id)
        self.assertEqual(migrated_deal.lines.get(pk=line.pk).material_movement_id, movement.pk)
        self.assertEqual(ProductionContainer.objects.get(pk=tank.pk).current_volume_liters, 90)


class RetireSalesPackagingMigrationTests(TransactionTestCase):
    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_archives_packaging_without_changing_remaining_stock(self):
        before = [('api', '0065_sales_access')]
        after = [('api', '0066_remove_sales_packaging')]
        executor = MigrationExecutor(connection)
        executor.migrate(before)
        old = executor.loader.project_state(before).apps.get_model
        try:
            warehouse = old('api', 'Warehouse').objects.create(name='Previous packaging')
            category = old('api', 'InventoryCategory').objects.create(name='Previous packaging')
            unit, _ = old('api', 'UnitOfMeasure').objects.get_or_create(symbol='шт', defaults={'name': 'Previous pieces'})
            packed, canister, cap = [
                old('api', 'InventoryItem').objects.create(name=name, unit=unit, category=category)
                for name in ('Previous packed oil', 'Previous canister', 'Previous cap')
            ]
            grade = old('api', 'OilGrade').objects.create(name='Previous oil')
            tank = old('api', 'ProductionContainer').objects.create(
                kind='finished_oil_tank', oil_grade=grade, number=141, system_code='previous-sales-packaging',
                capacity_liters=200, current_volume_liters=150,
            )
            product = old('api', 'SalesProduct').objects.create(
                name='Previous 5 L', kind='packaged', price=100, tank_kind=tank.kind, oil_grade=grade,
                item=packed, canister=canister, cap=cap, liters_per_unit=5,
            )
            product.tanks.add(tank)
            balance = old('api', 'WarehouseBalance').objects.create(
                warehouse=warehouse, item=packed, quantity=10, average_unit_cost=13,
            )
            movement = old('api', 'MaterialMovement').objects.create(
                movement_number='previous-packaging', movement_type='sales_packaging', source_container=tank,
                volume_liters=50, source_volume_before=200, source_volume_after=150,
            )
            issue = old('api', 'WarehouseDocument').objects.create(
                number='previous-packaging-issue', document_type='issue', sales_operation='packaging_issue',
                status='posted', source_warehouse=warehouse,
            )
            receipt = old('api', 'WarehouseDocument').objects.create(
                number='previous-packaging-receipt', document_type='receipt', sales_operation='packaging_receipt',
                status='posted', destination_warehouse=warehouse,
            )
            operation = old('api', 'SalesPackaging').objects.create(
                product=product, quantity=10, movement=movement, issue=issue, receipt=receipt, request_id=uuid4(),
            )
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(after)
        current = executor.loader.project_state(after).apps.get_model
        current_product = current('api', 'SalesProduct').objects.get(pk=product.pk)
        self.assertEqual(current_product.item_id, packed.pk)
        self.assertEqual(current_product.tank_kind, '')
        self.assertIsNone(current_product.oil_grade_id)
        self.assertFalse(current_product.tanks.exists())
        archived = current('api', 'OperationAuditLog').objects.get(action='sales_packaging_archived', object_id=str(operation.pk))
        self.assertEqual(archived.changes['movement_id'], movement.pk)
        self.assertEqual(archived.changes['receipt_document_id'], receipt.pk)
        self.assertEqual(archived.changes['issue_document_id'], issue.pk)
        self.assertEqual(WarehouseDocument.objects.filter(pk__in=[issue.pk, receipt.pk]).count(), 2)
        self.assertEqual(ProductionContainer.objects.get(pk=tank.pk).current_volume_liters, 150)
        self.assertEqual(WarehouseBalance.objects.values_list('quantity', flat=True).get(pk=balance.pk), 10)
