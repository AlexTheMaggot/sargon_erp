from decimal import Decimal

from django.http import JsonResponse


MAX_BALANCE = Decimal('99999999999.999')
WARNING_MESSAGES = {
    'insufficient_source': 'В источнике недостаточно продукта.',
    'destination_overflow': 'Объём превышает свободную вместимость получателя.',
    'reactor_capacity': 'Объём движения превышает вместимость реактора.',
}


def balance_warnings(source, destination, volume, *, source_known=True, destination_known=True):
    warnings = []
    if source is not None:
        if source_known and source.current_volume_liters < volume:
            warnings.append('insufficient_source')
        elif not source_known and volume > source.capacity_liters:
            warnings.append('reactor_capacity')
    if destination_known and destination.current_volume_liters + volume > destination.capacity_liters:
        warnings.append('destination_overflow')
    elif not destination_known and volume > destination.capacity_liters:
        warnings.append('reactor_capacity')
    return warnings


def balance_error(body, warnings, *resulting_balances):
    if any(value is not None and abs(value) > MAX_BALANCE for value in resulting_balances):
        return JsonResponse({'detail': 'Итоговый остаток превышает допустимую точность учёта.'}, status=400)
    if warnings and body.get('confirm_balance_warnings') is not True:
        return JsonResponse({'detail': WARNING_MESSAGES[warnings[0]], 'balance_warnings': warnings}, status=400)
    return None
