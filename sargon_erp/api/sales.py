from collections import defaultdict
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from . import views
from .models import (
    InventoryItem, MaterialMovement, ProductionContainer, SalesCompany, SalesContact,
    SalesDeal, SalesDealLine, SalesPayment, SalesProduct, Warehouse,
    WarehouseDocument, WarehouseDocumentLine, WarehouseMovement,
)
from .oil_processing import container_oil_product, lock_oil_line


MODULE = 'sales'
MONEY = Decimal('0.01')
ZERO = Decimal('0.00')
MAX_MONEY = Decimal('9999999999999999.99')
TANK_KINDS = (
    ProductionContainer.KIND_RAW_DIESEL_TANK, ProductionContainer.KIND_RAW_SPINDLE_TANK,
    ProductionContainer.KIND_FINISHED_DIESEL_TANK, ProductionContainer.KIND_FINISHED_SPINDLE_TANK,
    ProductionContainer.KIND_FINISHED_OIL_TANK, ProductionContainer.KIND_NIGROL_TANK,
)
UNIT_PIECES = ('шт', 'шт.', 'dona', 'pcs', 'pc')
LOCKED = (SalesDeal.SHIPPED, SalesDeal.CANCELLED)


class SalesError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def endpoint(**methods):
    def decorate(handler):
        @csrf_exempt
        @wraps(handler)
        def wrapped(request, **kwargs):
            permission = methods.get(request.method)
            if permission is None:
                return views._method_not_allowed()
            user, error = views._require_auth(request)
            if error:
                return error
            if not views._is_admin(user) and not views._has_permission(user, MODULE, permission):
                return views._permission_denied()
            body = {} if request.method == 'GET' else views._json_body(request)
            if not isinstance(body, dict):
                return views._invalid_json_body()
            try:
                if request.method == 'GET':
                    return handler(request, user, body, **kwargs)
                with transaction.atomic():
                    return handler(request, user, body, **kwargs)
            except SalesError as exc:
                return views._json_error(str(exc), exc.status)
            except ObjectDoesNotExist:
                return views._json_error('Запись не найдена или неактивна.', 404)
            except IntegrityError:
                return views._json_error('Не удалось сохранить запись: данные уже существуют или изменились.', 409)
        return wrapped
    return decorate


def text_value(body, key, maximum=2000, required=False):
    value = body.get(key, '')
    if not isinstance(value, str) or len(value.strip()) > maximum or (required and not value.strip()):
        raise SalesError('Заполните обязательные поля и проверьте длину текста.')
    return value.strip()


def identifier(value):
    if type(value) is not int or not 0 < value <= 9223372036854775807:
        raise SalesError('Выберите значение из списка.')
    return value


def identifiers(value):
    if not isinstance(value, list) or not value or len(value) > 100:
        raise SalesError('Выберите хотя бы одно значение из списка.')
    return {identifier(entry) for entry in value}


def request_key(body):
    try:
        return UUID(str(body.get('request_id')))
    except ValueError as exc:
        raise SalesError('Не удалось определить запрос. Обновите форму.') from exc


def number(value, quantum=MONEY, maximum=MAX_MONEY, allow_zero=False):
    try:
        parsed = Decimal(str(value))
        if parsed.is_finite() and ZERO <= parsed <= maximum and (allow_zero or parsed > ZERO) and parsed == parsed.quantize(quantum):
            return parsed.quantize(quantum)
    except InvalidOperation:
        pass
    raise SalesError('Проверьте количество, цену или сумму.')


def date_value(value, *, required=False, allow_future=False):
    if not value and not required:
        return None
    try:
        result = date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise SalesError('Укажите корректную дату.') from exc
    if not allow_future and result > timezone.localdate():
        raise SalesError('Фактическая дата не может быть в будущем.')
    return result


def contact_data(contact):
    return {'id': contact.pk, 'full_name': contact.full_name, 'phone': contact.phone, 'comment': contact.comment}


def company_data(company):
    return {
        'id': company.pk, 'name': company.name, 'address': company.address, 'tax_number': company.tax_number,
        'comment': company.comment, 'contact_ids': [row.pk for row in company.contacts.all()], 'balance': str(company.balance),
    }


def product_data(product):
    return {
        'id': product.pk, 'name': product.name, 'kind': product.kind, 'price': str(product.price), 'is_active': product.is_active,
        'tank_ids': [row.pk for row in product.tanks.all()], 'item_id': product.item_id,
    }


def payment_data(payment):
    return {
        'id': payment.pk, 'kind': payment.kind, 'method': payment.method, 'amount': str(payment.amount),
        'payment_date': payment.payment_date.isoformat(), 'refund_of': payment.refund_of_id, 'deal_id': payment.deal_id,
        'created_by': payment.created_by.get_username() if payment.created_by else '',
    }


def deal_lines(deal):
    return deal.lines.select_related('product')


def payment_totals(payments):
    balance_paid = sum(
        (row.amount if row.kind == SalesPayment.BALANCE else -row.amount
         for row in payments if row.kind in (SalesPayment.BALANCE, SalesPayment.BALANCE_RETURN)), ZERO,
    )
    direct_paid = sum(
        (row.amount if row.kind == SalesPayment.DIRECT else -row.amount
         for row in payments if row.kind in (SalesPayment.DIRECT, SalesPayment.REFUND)), ZERO,
    )
    return balance_paid, direct_paid


def deal_data(deal):
    payments = list(deal.payments.all())
    balance_paid, direct_paid = payment_totals(payments)
    paid = balance_paid + direct_paid
    owed = ZERO if deal.status == SalesDeal.CANCELLED else deal.total
    return {
        'id': deal.pk, 'company_id': deal.company_id, 'contact_id': deal.contact_id,
        'company_name': deal.company.name if deal.company_id else '',
        'customer_name': deal.company.name if deal.company_id else deal.contact.full_name, 'status': deal.status,
        'comment': deal.comment, 'terms': deal.terms, 'advance_percent': str(deal.advance_percent) if deal.advance_percent is not None else '',
        'planned_date': deal.planned_date.isoformat() if deal.planned_date else '',
        'shipment_date': deal.shipment_date.isoformat() if deal.shipment_date else '',
        'total': str(deal.total), 'paid': str(paid), 'remaining': str(max(ZERO, owed - paid)),
        'debt': str(max(ZERO, owed - paid) if deal.status == SalesDeal.SHIPPED else ZERO),
        'overpayment': str(max(ZERO, paid - owed)), 'revision': deal.revision,
        'lines': [{
            'id': line.pk, 'product_id': line.product_id, 'product_name': line.product_name,
            'kind': line.product.kind, 'quantity': str(line.quantity), 'price': str(line.price), 'total': str(line.total),
            'tank_id': line.tank_id, 'warehouse_id': line.warehouse_id,
        } for line in deal.lines.all()],
        'payments': [payment_data(row) for row in payments],
    }


def all_deals():
    return SalesDeal.objects.select_related('company', 'contact').prefetch_related('lines__product', 'payments__created_by')


@endpoint(GET='view')
def overview(request, user, body):
    tanks = ProductionContainer.objects.filter(kind__in=TANK_KINDS, is_active=True).select_related('oil_grade')
    return JsonResponse({
        'currency': 'UZS',
        'contacts': [contact_data(row) for row in SalesContact.objects.all()],
        'companies': [company_data(row) for row in SalesCompany.objects.prefetch_related('contacts')],
        'products': [product_data(row) for row in SalesProduct.objects.prefetch_related('tanks')],
        'deals': [deal_data(row) for row in all_deals()],
        'tanks': [{'id': row.pk, 'name': row.display_name, 'grade': row.oil_grade.name if row.oil_grade else ''} for row in tanks],
        'items': list(piece_items().values('id', 'name')),
        'warehouses': list(Warehouse.objects.filter(is_active=True).values('id', 'name')),
    })


def check_write_method(request, record_id):
    if (request.method == 'POST') != (record_id is None):
        raise SalesError('Method not allowed.', 405)


@endpoint(POST='create', PATCH='update')
def contact_view(request, user, body, record_id=None):
    check_write_method(request, record_id)
    contact = SalesContact.objects.select_for_update().get(pk=record_id) if record_id is not None else SalesContact()
    contact.full_name = text_value(body, 'full_name', 180, required=True)
    contact.phone = text_value(body, 'phone', 50, required=True)
    contact.comment = text_value(body, 'comment')
    contact.save()
    return JsonResponse(contact_data(contact), status=201 if record_id is None else 200)


@endpoint(POST='create', PATCH='update')
def company_view(request, user, body, record_id=None):
    check_write_method(request, record_id)
    company = SalesCompany.objects.select_for_update().get(pk=record_id) if record_id is not None else SalesCompany()
    company.name = text_value(body, 'name', 180, required=True)
    company.address = text_value(body, 'address', 300, required=True)
    company.tax_number = text_value(body, 'tax_number', 32)
    company.comment = text_value(body, 'comment')
    contact_ids = identifiers(body.get('contact_ids'))
    if SalesContact.objects.filter(pk__in=contact_ids).count() != len(contact_ids):
        raise SalesError('Выбранный контакт не найден.')
    company.save()
    company.contacts.set(contact_ids)
    return JsonResponse(company_data(company), status=201 if record_id is None else 200)


def piece_items():
    return InventoryItem.objects.filter(
        is_active=True, category__is_active=True, unit__is_active=True, unit__decimal_places=0,
        unit__symbol__in=UNIT_PIECES,
    )


@endpoint(POST='create', PATCH='update')
def product_view(request, user, body, record_id=None):
    check_write_method(request, record_id)
    lock_oil_line()
    product = SalesProduct.objects.select_for_update().get(pk=record_id) if record_id is not None else SalesProduct()
    kind = body.get('kind')
    if kind not in (SalesProduct.BULK, SalesProduct.PACKAGED):
        raise SalesError('Укажите вид продажи.')
    tank_ids, tank_kind, oil_grade_id, item_id = set(), '', None, None
    if kind == SalesProduct.BULK:
        tank_ids = identifiers(body.get('tank_ids'))
        tanks = list(ProductionContainer.objects.filter(pk__in=tank_ids, kind__in=TANK_KINDS, is_active=True))
        if len(tanks) != len(tank_ids) or len({(tank.kind, tank.oil_grade_id) for tank in tanks}) != 1:
            raise SalesError('Выберите баки одного вида и одной марки.')
        tank_kind, oil_grade_id = tanks[0].kind, tanks[0].oil_grade_id
    else:
        item_id = identifier(body.get('item_id'))
        if not piece_items().filter(pk=item_id).exists():
            raise SalesError('Выберите складскую позицию с учётом в штуках.')
    if product.pk and product.deal_lines.exists():
        if (product.kind, product.tank_kind, product.oil_grade_id, product.item_id) != (kind, tank_kind, oil_grade_id, item_id):
            raise SalesError('Нельзя менять вид, марку или складскую позицию товара с историей.', 423)
    product.kind = kind
    product.name = text_value(body, 'name', 120, required=True)
    product.price = number(body.get('price'), maximum=Decimal('999999999999.99'), allow_zero=True)
    product.is_active = body.get('is_active') is not False
    product.tank_kind, product.oil_grade_id, product.item_id = tank_kind, oil_grade_id, item_id
    product.save()
    product.tanks.set(tank_ids)
    return JsonResponse(product_data(product), status=201 if record_id is None else 200)


def assert_revision(deal, body):
    if body.get('revision') != deal.revision:
        raise SalesError('Сделка изменилась. Обновите данные.', 409)


def read_deal(record_id):
    return all_deals().get(pk=record_id)


def wallet_entry(company, deal, kind, amount, user, payment_date, key=None):
    balance = company.balance + (-amount if kind == SalesPayment.BALANCE else amount)
    if not ZERO <= balance <= MAX_MONEY:
        raise SalesError('Недостаточно средств на балансе клиента или превышен предел суммы.')
    company.balance = balance
    company.save(update_fields=['balance'])
    return SalesPayment.objects.create(
        company=company, deal=deal, kind=kind, method='bank', amount=amount,
        payment_date=payment_date, request_id=key, created_by=user,
    )


def release_excess(deal, target, user):
    if deal.company_id is None:
        return
    balance_paid, direct_paid = payment_totals(deal.payments.all())
    amount = min(balance_paid, balance_paid + direct_paid - target)
    if amount > ZERO:
        company = SalesCompany.objects.select_for_update().get(pk=deal.company_id)
        wallet_entry(company, deal, SalesPayment.BALANCE_RETURN, amount, user, timezone.localdate())


@endpoint(POST='create', PATCH='update')
def deal_view(request, user, body, record_id=None):
    check_write_method(request, record_id)
    if record_id is None:
        company_id, contact_id = body.get('company_id'), body.get('contact_id')
        if (company_id is None) == (contact_id is None):
            raise SalesError('Выберите одного покупателя: компанию или контакт.')
        company = SalesCompany.objects.get(pk=identifier(company_id)) if company_id is not None else None
        contact = SalesContact.objects.get(pk=identifier(contact_id)) if contact_id is not None else None
        deal = SalesDeal.objects.create(company=company, contact=contact, created_by=user, comment=text_value(body, 'comment'))
        return JsonResponse(deal_data(deal), status=201)
    deal = SalesDeal.objects.select_for_update().get(pk=record_id)
    assert_revision(deal, body)
    if deal.status in LOCKED:
        raise SalesError('Отгруженную или отменённую сделку нельзя изменить.', 423)
    if body.get('company_id', deal.company_id) != deal.company_id or body.get('contact_id', deal.contact_id) != deal.contact_id:
        raise SalesError('Покупателя в созданной сделке нельзя изменить.', 423)
    terms = body.get('terms', '')
    if terms not in ('', 'prepaid', 'postpaid', 'mixed'):
        raise SalesError('Укажите условия оплаты.')
    advance = {'': None, 'prepaid': Decimal('100'), 'postpaid': ZERO}.get(terms)
    if terms == 'mixed':
        advance = number(body.get('advance_percent'), maximum=Decimal('99.99'))
    planned_date = date_value(body.get('planned_date'), allow_future=True)
    raw_lines = body.get('lines', [])
    if not isinstance(raw_lines, list) or len(raw_lines) > 100:
        raise SalesError('Проверьте список товаров сделки.')
    existing = {line.pk: line for line in deal.lines.all()}
    new_lines = []
    total = ZERO
    seen_line_ids = set()
    for raw in raw_lines:
        if not isinstance(raw, dict):
            raise SalesError('Проверьте список товаров сделки.')
        product = SalesProduct.objects.get(pk=identifier(raw.get('product_id')))
        line_id = raw.get('id')
        previous = None
        if line_id is not None:
            line_id = identifier(line_id)
            previous = existing.get(line_id)
            if previous is None or previous.product_id != product.pk or line_id in seen_line_ids:
                raise SalesError('Не удалось сопоставить строку сделки.', 409)
            seen_line_ids.add(line_id)
        if previous is None and not product.is_active:
            raise SalesError('Выбранный товар неактивен.')
        quantum = Decimal('1') if product.kind == SalesProduct.PACKAGED else Decimal('0.001')
        quantity = number(raw.get('quantity'), quantum, Decimal('99999999999.999'))
        fallback_price = previous.price if previous else product.price
        price = number(raw.get('price', fallback_price), maximum=Decimal('999999999999.99'), allow_zero=True)
        line_total = (quantity * price).quantize(MONEY, rounding=ROUND_HALF_UP)
        total += line_total
        if total > MAX_MONEY:
            raise SalesError('Сумма сделки превышает допустимый предел.')
        new_lines.append(SalesDealLine(
            deal=deal, product=product, product_name=previous.product_name if previous else product.name,
            quantity=quantity, price=price, total=line_total,
        ))
    deal.comment = text_value(body, 'comment')
    deal.terms, deal.advance_percent, deal.planned_date, deal.total = terms, advance, planned_date, total
    deal.status = SalesDeal.CONFIRMED if new_lines and terms and planned_date else SalesDeal.DRAFT
    deal.revision += 1
    deal.save()
    deal.lines.all().delete()
    SalesDealLine.objects.bulk_create(new_lines)
    release_excess(deal, total, user)
    return JsonResponse(deal_data(read_deal(deal.pk)))


@endpoint(POST='update')
def cancel_view(request, user, body, record_id):
    deal = SalesDeal.objects.select_for_update().get(pk=record_id)
    assert_revision(deal, body)
    if deal.status in LOCKED:
        raise SalesError('Отгруженную или отменённую сделку нельзя отменить.', 423)
    deal.status = SalesDeal.CANCELLED
    deal.cancelled_at = timezone.now()
    deal.cancelled_by = user
    deal.revision += 1
    deal.save(update_fields=['status', 'cancelled_at', 'cancelled_by', 'revision'])
    release_excess(deal, ZERO, user)
    return JsonResponse(deal_data(read_deal(deal.pk)))


def matching_payment(key, company_id, deal_id, kind, amount, payment_date, method, refund_id=None):
    existing = SalesPayment.objects.filter(request_id=key).first()
    if existing is not None and (
        existing.company_id, existing.deal_id, existing.kind, existing.amount,
        existing.payment_date, existing.method, existing.refund_of_id,
    ) != (company_id, deal_id, kind, amount, payment_date, method, refund_id):
        raise SalesError('Такой запрос уже использован для другого платежа.', 409)
    return existing


@endpoint(GET='view', POST='update')
def company_payments_view(request, user, body, record_id):
    if request.method == 'GET':
        company = SalesCompany.objects.get(pk=record_id)
        return JsonResponse({
            'balance': str(company.balance),
            'payments': [payment_data(row) for row in company.payments.select_related('created_by')],
        })
    company = SalesCompany.objects.select_for_update().get(pk=record_id)
    amount = number(body.get('amount'))
    paid_date = date_value(body.get('payment_date'), required=True)
    key = request_key(body)
    payment = matching_payment(key, company.pk, None, SalesPayment.DEPOSIT, amount, paid_date, 'bank')
    if payment is None:
        payment = wallet_entry(company, None, SalesPayment.DEPOSIT, amount, user, paid_date, key)
    return JsonResponse(payment_data(payment), status=201)


@endpoint(POST='update')
def deal_payment_view(request, user, body, record_id):
    deal = SalesDeal.objects.select_for_update().get(pk=record_id)
    kind = body.get('kind')
    refund = None
    direct_methods = ('cash', 'card') if deal.company_id is not None else ('cash', 'card', 'bank')
    if kind == SalesPayment.BALANCE:
        if deal.company_id is None:
            raise SalesError('Баланс доступен только компаниям.')
        method = 'bank'
    elif kind == SalesPayment.DIRECT and body.get('method') in direct_methods:
        method = body['method']
    elif kind == SalesPayment.REFUND:
        refund = deal.payments.get(pk=identifier(body.get('refund_of')), kind=SalesPayment.DIRECT)
        method = refund.method
    else:
        raise SalesError('Выберите способ оплаты.')
    amount = number(body.get('amount'))
    paid_date = date_value(body.get('payment_date'), required=True)
    key = request_key(body)
    if matching_payment(key, deal.company_id, deal.pk, kind, amount, paid_date, method, refund.pk if refund else None):
        return JsonResponse(deal_data(read_deal(deal.pk)))
    balance_paid, direct_paid = payment_totals(deal.payments.all())
    target = ZERO if deal.status == SalesDeal.CANCELLED else deal.total
    if kind == SalesPayment.REFUND:
        already_refunded = sum((row.amount for row in refund.refunds.all()), ZERO)
        if paid_date < refund.payment_date or amount > min(refund.amount - already_refunded, direct_paid + balance_paid - target):
            raise SalesError('Сумма или дата возврата не соответствует переплате.')
    elif deal.status == SalesDeal.CANCELLED or amount > target - balance_paid - direct_paid:
        raise SalesError('Оплата превышает сумму к оплате или сделка отменена.')
    if kind == SalesPayment.BALANCE:
        company = SalesCompany.objects.select_for_update().get(pk=deal.company_id)
        wallet_entry(company, deal, kind, amount, user, paid_date, key)
    else:
        SalesPayment.objects.create(
            company_id=deal.company_id, deal=deal, kind=kind, amount=amount, method=method,
            payment_date=paid_date, refund_of=refund, request_id=key, created_by=user,
        )
    return JsonResponse(deal_data(read_deal(deal.pk)), status=201)


def sale_tank(product, tank_id):
    tank = ProductionContainer.objects.select_for_update().get(pk=identifier(tank_id), is_active=True)
    if (tank.kind, tank.oil_grade_id) != (product.tank_kind, product.oil_grade_id) or not product.tanks.filter(pk=tank.pk).exists():
        raise SalesError('Выбранный бак не подходит для товара.')
    return tank


def remove_liters(tank, volume, name, user, destination):
    before = tank.current_volume_liters
    if volume > before:
        raise SalesError('Недостаточно масла в выбранном баке.')
    tank.current_volume_liters = before - volume
    tank.save(update_fields=['current_volume_liters', 'updated_at'])
    return MaterialMovement.objects.create(
        movement_number=views._movement_number(), movement_type=MaterialMovement.TYPE_SALES_SHIPMENT, source_container=tank,
        source_snapshot=tank.display_name, destination_snapshot=destination, volume_liters=volume,
        product_name=name, oil_product=container_oil_product(tank) or '', oil_grade_id=tank.oil_grade_id,
        source_volume_before=before, source_volume_after=tank.current_volume_liters, created_by=user,
    )


def shipment_document(warehouse, user, deal, shipped_on):
    document_date = timezone.make_aware(datetime.combine(shipped_on, time.min))
    kind = WarehouseDocument.TYPE_ISSUE
    return WarehouseDocument.objects.create(
        number=views._next_warehouse_document_number(kind, document_date), document_type=kind,
        sales_operation=WarehouseDocument.SALES_SHIPMENT, status=WarehouseDocument.STATUS_POSTED, document_date=document_date,
        source_warehouse=warehouse, purpose=f'Отгрузка по сделке №{deal.pk}',
        created_by=user, posted_by=user, posted_at=timezone.now(),
    )


def issue_line(document, warehouse, item, quantity, user):
    balance = views._locked_warehouse_balance(warehouse, item)
    if balance.quantity < quantity:
        raise SalesError('Недостаточно выбранного товара на складе.')
    cost = views._remove_from_warehouse_balance(balance, quantity)
    WarehouseDocumentLine.objects.create(document=document, item=item, quantity=quantity)
    views._create_warehouse_movement(document, warehouse, item, WarehouseMovement.TYPE_ISSUE, -quantity, cost, user)


@endpoint(POST='update')
def ship_view(request, user, body, record_id):
    lock_oil_line()
    deal = SalesDeal.objects.select_for_update().get(pk=record_id)
    assert_revision(deal, body)
    if deal.status != SalesDeal.CONFIRMED:
        raise SalesError('Отгрузить можно только согласованную сделку.', 423)
    shipped_on = date_value(body.get('shipment_date'), required=True)
    lines = list(deal_lines(deal))
    raw_sources = body.get('sources')
    if not isinstance(raw_sources, dict) or set(raw_sources) != {str(line.pk) for line in lines}:
        raise SalesError('Выберите источник для каждой строки.')
    stock = defaultdict(lambda: defaultdict(lambda: ZERO))
    warehouses, items, tanks = {}, {}, {}
    for line in lines:
        source = raw_sources[str(line.pk)]
        product = line.product
        if product.kind == SalesProduct.BULK:
            tank = sale_tank(product, source)
            tanks.setdefault(tank.pk, tank)
            line.tank = tanks[tank.pk]
        else:
            warehouse = Warehouse.objects.get(pk=identifier(source), is_active=True)
            item = piece_items().get(pk=product.item_id)
            warehouses[warehouse.pk], items[item.pk] = warehouse, item
            stock[warehouse.pk][item.pk] += line.quantity
            line.warehouse = warehouse
    documents = {}
    for warehouse_id in sorted(stock):
        warehouse = warehouses[warehouse_id]
        document = shipment_document(warehouse, user, deal, shipped_on)
        for item_id in sorted(stock[warehouse_id]):
            issue_line(document, warehouse, items[item_id], stock[warehouse_id][item_id], user)
        documents[warehouse_id] = document
    for line in lines:
        if line.tank_id:
            line.material_movement = remove_liters(
                tanks[line.tank_id], line.quantity, line.product_name, user, f'Сделка №{deal.pk}',
            )
        else:
            line.warehouse_document = documents[line.warehouse_id]
        line.save(update_fields=['tank', 'warehouse', 'material_movement', 'warehouse_document'])
    deal.shipment_date, deal.shipped_at = shipped_on, timezone.now()
    deal.shipped_by, deal.status = user, SalesDeal.SHIPPED
    deal.revision += 1
    deal.save(update_fields=['shipment_date', 'shipped_at', 'shipped_by', 'status', 'revision'])
    views._audit_operation('sales_shipment', 'sales_deal', deal.pk, user, {'shipment_date': shipped_on.isoformat()})
    return JsonResponse(deal_data(read_deal(deal.pk)))
