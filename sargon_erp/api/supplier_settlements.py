from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Exists, F, OuterRef, Prefetch, Q
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from . import views
from .models import (
    MaterialMovement, RawMaterialReceipt, ReceiptBatch, Supplier, SupplierBatchCost,
    SupplierPayment, SupplierPaymentAllocation, SupplierPaymentCancellation, SupplierPaymentTarget,
)


MODULE = 'supplier-settlements'
ZERO = Decimal('0.00')
CENT = Decimal('0.01')
MAX_AMOUNT = Decimal('9999999999999999.99')
FINANCIAL_HISTORY = 'Нельзя удалить приём или партию с историей расчётов.'


class SettlementError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def endpoint(method, permission):
    def decorate(handler):
        @csrf_exempt
        @never_cache
        @wraps(handler)
        def wrapped(request, **kwargs):
            if request.method != method:
                return views._method_not_allowed()
            user, error = views._require_processing_permission(request, MODULE, permission)
            if error:
                return error
            if not user.is_active:
                return views._json_error('Authentication required.', 401)
            body = {} if method == 'GET' else views._json_body(request)
            if not isinstance(body, dict):
                return views._invalid_json_body()
            try:
                with transaction.atomic():
                    return handler(request, user, body, **kwargs)
            except SettlementError as error:
                return views._json_error(str(error), error.status)
            except IntegrityError:
                return views._json_error('Не удалось сохранить расчёт: данные уже изменились.', 409)
        return wrapped
    return decorate


def lock_supplier(supplier_id):
    supplier = Supplier.objects.select_for_update(no_key=True).filter(pk=supplier_id).first()
    if supplier is None:
        raise SettlementError('Supplier not found.', 404)
    return supplier


def has_financial_history(batches):
    return batches.filter(Q(supplier_cost__isnull=False) | Q(supplier_payment_targets__isnull=False)).exists()


def amount_value(value, *, allow_zero=False):
    try:
        amount = Decimal(str(value))
        if ZERO <= amount <= MAX_AMOUNT and (allow_zero or amount > ZERO) and amount == amount.quantize(CENT):
            return amount.quantize(CENT)
    except InvalidOperation:
        pass
    raise SettlementError('Укажите корректную сумму в сумах с точностью до сотых.')


def date_value(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise SettlementError('Укажите корректную дату.') from None


def batch_ids_value(value):
    if not isinstance(value, list) or len(value) > 200 or any(type(item) is not int or not 0 < item < 2 ** 63 for item in value):
        raise SettlementError('Выберите партии этого поставщика.')
    return set(value)


def accepted_batches(supplier_id):
    receipt_entries = MaterialMovement.objects.filter(
        receipt_batch_id=OuterRef('pk'), movement_type=MaterialMovement.TYPE_RECEIPT_TO_TANK,
    )
    return ReceiptBatch.objects.filter(receipt__supplier_id=supplier_id).select_related(
        'receipt', 'laboratory_analysis', 'supplier_cost',
    ).annotate(received=Exists(receipt_entries)).order_by(
        F('receipt__completed_at').asc(nulls_last=True), 'receipt_id', 'sequence_number', 'pk',
    )


def batch_state(batch):
    analysis = getattr(batch, 'laboratory_analysis', None)
    if batch.receipt.is_completed:
        if batch.received and batch.receipt.completed_at and batch.quantity_liters and batch.quantity_liters > 0:
            return 'received'
        return 'rejected'
    return 'rejected' if analysis and analysis.is_rejected else 'pending'


def batch_quantities(batch):
    if batch_state(batch) != 'received':
        return None, None
    if batch.input_unit == RawMaterialReceipt.UNIT_KILOGRAMS:
        return batch.input_quantity, batch.quantity_liters
    analysis = getattr(batch, 'laboratory_analysis', None)
    if not analysis or not analysis.density:
        return None, batch.quantity_liters
    return batch.quantity_liters * analysis.density, batch.quantity_liters


class SupplierLedger:
    def __init__(self, supplier_id):
        self.batches = {batch.pk: batch for batch in accepted_batches(supplier_id)}
        self.states = {batch.pk: batch_state(batch) for batch in self.batches.values()}
        self.costs = {
            batch.pk: batch.supplier_cost for batch in self.batches.values()
            if getattr(batch, 'supplier_cost', None) is not None
        }
        self.cost_batches = {cost.pk: batch_id for batch_id, cost in self.costs.items()}
        self.payments = list(SupplierPayment.objects.filter(supplier_id=supplier_id).select_related(
            'created_by', 'cancellation__created_by',
        ).prefetch_related('targets', Prefetch('allocations', queryset=SupplierPaymentAllocation.objects.order_by('pk'))))
        self.targets = {payment.pk: {target.batch_id for target in payment.targets.all()} for payment in self.payments}
        self.paid = defaultdict(lambda: ZERO)
        self.previous_allocations = set()
        self.remaining = {}
        self.new_allocations = []
        for payment in self.payments:
            for allocation in payment.allocations.all():
                self.previous_allocations.add(allocation.cost_id)
                if not hasattr(payment, 'cancellation'):
                    self.paid[allocation.cost_id] += allocation.amount
            if not hasattr(payment, 'cancellation'):
                self.remaining[payment.pk] = payment.amount - sum((row.amount for row in payment.allocations.all()), ZERO)

    def debt(self, batch_id):
        cost = self.costs.get(batch_id)
        return cost.total_amount - self.paid[cost.pk] if cost else ZERO

    def is_reserved(self, payment):
        return any(
            self.states[batch_id] != 'rejected' and (batch_id not in self.costs or self.debt(batch_id) > ZERO)
            for batch_id in self.targets[payment.pk]
        )

    def allocate(self, payment, batch_ids):
        for batch_id in batch_ids:
            if not self.remaining[payment.pk]:
                break
            amount = min(self.remaining[payment.pk], self.debt(batch_id))
            if amount <= ZERO:
                continue
            cost = self.costs[batch_id]
            self.new_allocations.append(SupplierPaymentAllocation(payment=payment, cost=cost, amount=amount))
            self.remaining[payment.pk] -= amount
            self.paid[cost.pk] += amount

    def distribute(self):
        active = [payment for payment in self.payments if self.remaining.get(payment.pk, ZERO) > ZERO]
        for payment in active:
            if targets := self.targets[payment.pk]:
                self.allocate(payment, (batch_id for batch_id in self.costs if batch_id in targets))
        for payment in active:
            if self.remaining[payment.pk] > ZERO and not self.is_reserved(payment):
                self.allocate(payment, self.costs)
        SupplierPaymentAllocation.objects.bulk_create(self.new_allocations)

    def balance(self):
        reserved = sum((self.remaining[payment.pk] for payment in self.payments
                        if self.remaining.get(payment.pk, ZERO) and self.is_reserved(payment)), ZERO)
        return {
            'debt': str(sum((self.debt(batch_id) for batch_id in self.costs), ZERO)),
            'free_advance': str(sum(self.remaining.values(), ZERO) - reserved),
            'reserved_advance': str(reserved),
        }

    def report(self, start, end):
        def in_period(day):
            return (not start or day >= start) and (not end or day <= end)

        received = [batch for batch in self.batches.values()
                    if self.states[batch.pk] == 'received' and in_period(timezone.localtime(batch.receipt.completed_at).date())]
        costs = [self.costs[batch.pk] for batch in received if batch.pk in self.costs]
        return {
            'received_count': len(received),
            'missing_cost_count': len(received) - len(costs),
            'incomplete': len(received) != len(costs),
            'received_liters': str(sum((batch.quantity_liters for batch in received), Decimal('0.000'))),
            'known_cost': str(sum((cost.total_amount for cost in costs), ZERO)),
            'paid_amount': str(sum((payment.amount for payment in self.payments
                                    if not hasattr(payment, 'cancellation') and in_period(payment.payment_date)), ZERO)),
        }

    def serialize_batch(self, batch):
        cost = self.costs.get(batch.pk)
        mass, volume = (cost.quantity_kg, cost.quantity_liters) if cost else batch_quantities(batch)
        total = cost.total_amount if cost else None
        rate_quantum = Decimal('0.0001')
        return {
            'id': batch.pk,
            'receipt_id': batch.receipt_id,
            'number': batch.sequence_number,
            'state': self.states[batch.pk],
            'receipt_created_at': batch.receipt.created_at.isoformat(),
            'received_at': batch.receipt.completed_at.isoformat() if self.states[batch.pk] == 'received' else None,
            'quantity_kg': str(mass) if mass is not None else None,
            'quantity_liters': str(volume) if volume is not None else None,
            'total_amount': str(total) if cost else None,
            'price_per_kg': str((total / mass).quantize(rate_quantum, rounding=ROUND_HALF_UP)) if cost else None,
            'price_per_liter': str((total / volume).quantize(rate_quantum, rounding=ROUND_HALF_UP)) if cost else None,
            'paid_amount': str(self.paid[cost.pk]) if cost else None,
            'debt': str(self.debt(batch.pk)) if cost else None,
            'cost_locked': cost is not None and cost.pk in self.previous_allocations,
        }

    def serialize_payment(self, payment):
        cancellation = getattr(payment, 'cancellation', None)
        remaining = self.remaining.get(payment.pk, ZERO)
        reserved = self.is_reserved(payment)
        return {
            'id': payment.pk,
            'payment_date': payment.payment_date.isoformat(),
            'amount': str(payment.amount),
            'method': payment.method,
            'target_ids': sorted(self.targets[payment.pk]),
            'free_advance': str(remaining if not reserved else ZERO),
            'reserved_advance': str(remaining if reserved else ZERO),
            'created_by': payment.created_by.get_username() if payment.created_by else '',
            'allocations': [self.serialize_allocation(payment, allocation) for allocation in payment.allocations.all()],
            'cancellation': {
                'reason': cancellation.reason,
                'created_at': cancellation.created_at.isoformat(),
                'created_by': cancellation.created_by.get_username() if cancellation.created_by else '',
            } if cancellation else None,
        }

    def serialize_allocation(self, payment, allocation):
        batch_id = self.cost_batches[allocation.cost_id]
        received_at = self.batches[batch_id].receipt.completed_at
        received_date = timezone.localdate(received_at)
        is_advance = payment.payment_date < received_date or (
            payment.payment_date == received_date and payment.created_at < received_at
        )
        return {
            'batch_id': batch_id, 'amount': str(allocation.amount),
            'allocated_at': allocation.created_at.isoformat(),
            'timing': 'prepayment' if is_advance else 'postpayment',
        }


def allocate_supplier_payments(supplier_id):
    SupplierLedger(supplier_id).distribute()


@endpoint('GET', 'view')
def suppliers_view(request, user, body):
    suppliers = Supplier.objects.select_related('city').order_by('company_name', 'pk')
    return JsonResponse({'items': [views._serialize_supplier(supplier) for supplier in suppliers], 'today': timezone.localdate().isoformat()})


@endpoint('GET', 'view')
def supplier_view(request, user, body, supplier_id):
    supplier = lock_supplier(supplier_id)
    start = date_value(request.GET['date_from']) if request.GET.get('date_from') else None
    end = date_value(request.GET['date_to']) if request.GET.get('date_to') else None
    if start and end and end < start:
        raise SettlementError('Дата окончания не может быть раньше даты начала.')
    ledger = SupplierLedger(supplier.pk)
    return JsonResponse({
        'supplier': {'id': supplier.pk, 'company_name': supplier.company_name},
        'balance': ledger.balance(),
        'report': ledger.report(start, end),
        'batches': [ledger.serialize_batch(batch) for batch in reversed(tuple(ledger.batches.values()))],
        'payments': [ledger.serialize_payment(payment) for payment in reversed(ledger.payments)],
    })


@endpoint('POST', 'create')
def cost_view(request, user, body, supplier_id, batch_id):
    supplier = lock_supplier(supplier_id)
    batch = accepted_batches(supplier.pk).filter(pk=batch_id).first()
    if batch is None:
        raise SettlementError('Receipt batch not found.', 404)
    mass, volume = batch_quantities(batch)
    if not mass or not volume or mass <= 0:
        raise SettlementError('Стоимость можно указать только для принятой партии с фактическим количеством.')
    amount = amount_value(body.get('total_amount'), allow_zero=True)
    cost = getattr(batch, 'supplier_cost', None)
    if cost and cost.total_amount == amount:
        return JsonResponse({'id': cost.pk})
    if cost and cost.allocations.exists():
        raise SettlementError('Стоимость нельзя изменить после зачёта оплаты по партии.', 409)
    cost, created = SupplierBatchCost.objects.update_or_create(batch=batch, defaults={
        'total_amount': amount, 'quantity_kg': mass, 'quantity_liters': volume, 'updated_by': user,
    })
    allocate_supplier_payments(supplier.pk)
    return JsonResponse({'id': cost.pk}, status=201 if created else 200)


@endpoint('POST', 'create')
def payment_view(request, user, body, supplier_id):
    supplier = lock_supplier(supplier_id)
    amount = amount_value(body.get('amount'))
    method = body.get('method')
    if method not in SupplierPayment.Method.values:
        raise SettlementError('Выберите способ оплаты поставщику.')
    payment_date = date_value(body.get('payment_date'))
    if payment_date > timezone.localdate():
        raise SettlementError('Дата оплаты не может быть в будущем.')
    targets = batch_ids_value(body.get('batch_ids', []))
    try:
        request_id = UUID(str(body.get('request_id')))
    except ValueError:
        raise SettlementError('Не удалось определить запрос. Обновите форму.') from None
    existing = SupplierPayment.objects.filter(request_id=request_id).first()
    if existing:
        if (existing.supplier_id == supplier.pk and existing.created_by_id == user.pk
                and existing.amount == amount and existing.method == method and existing.payment_date == payment_date
                and set(existing.targets.values_list('batch_id', flat=True)) == targets):
            return JsonResponse({'id': existing.pk})
        raise SettlementError('Ключ повторного запроса уже использован для другой операции.', 409)
    if targets:
        ledger = SupplierLedger(supplier.pk)
        if any(batch_id not in ledger.batches or ledger.states[batch_id] == 'rejected'
               or (batch_id in ledger.costs and ledger.debt(batch_id) == ZERO) for batch_id in targets):
            raise SettlementError('Выберите неоплаченные или ожидающие приёмки партии этого поставщика.')
    payment = SupplierPayment.objects.create(
        supplier=supplier, amount=amount, method=method, payment_date=payment_date, request_id=request_id, created_by=user,
    )
    SupplierPaymentTarget.objects.bulk_create([SupplierPaymentTarget(payment=payment, batch_id=batch_id) for batch_id in sorted(targets)])
    allocate_supplier_payments(supplier.pk)
    return JsonResponse({'id': payment.pk}, status=201)


@endpoint('POST', 'create')
def cancel_payment_view(request, user, body, supplier_id, payment_id):
    supplier = lock_supplier(supplier_id)
    payment = SupplierPayment.objects.filter(pk=payment_id, supplier=supplier).first()
    if payment is None:
        raise SettlementError('Оплата поставщику не найдена.', 404)
    reason = body.get('reason')
    if not isinstance(reason, str) or not 0 < len(reason.strip()) <= 500:
        raise SettlementError('Укажите причину отмены оплаты (до 500 символов).')
    existing = getattr(payment, 'cancellation', None)
    if existing:
        if existing.created_by_id == user.pk and existing.reason == reason.strip():
            return JsonResponse({'id': existing.pk})
        raise SettlementError('Оплата уже отменена.', 409)
    cancellation = SupplierPaymentCancellation.objects.create(payment=payment, created_by=user, reason=reason.strip())
    allocate_supplier_payments(supplier.pk)
    return JsonResponse({'id': cancellation.pk}, status=201)
