from decimal import Decimal, InvalidOperation

from django.db import connection, IntegrityError, transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from .models import MaterialMovement, ProductionContainer, WarehouseDocument, WarehouseDocumentLine
from .processing_balances import balance_error, balance_warnings


LEGACY_MIXER_SNAPSHOT_PREFIX = 'Финишный миксер №'
SAND_MIXER_SNAPSHOT_PREFIX = f'{dict(ProductionContainer.KIND_CHOICES)[ProductionContainer.KIND_FINISHING_MIXER]} №'
VACUUM_EXPANDER_SNAPSHOT = 'Вакуумный расширитель'


def container_snapshot_label(snapshot):
    if snapshot.startswith(LEGACY_MIXER_SNAPSHOT_PREFIX):
        return SAND_MIXER_SNAPSHOT_PREFIX + snapshot.removeprefix(LEGACY_MIXER_SNAPSHOT_PREFIX)
    return snapshot


OIL_FINISHING_STEPS = {
    'chemical-mixer-loading': {
        'title': 'Загрузка химического миксера',
        'sources': (ProductionContainer.KIND_RAW_DIESEL_TANK, ProductionContainer.KIND_RAW_SPINDLE_TANK),
        'destinations': (ProductionContainer.KIND_CHEMICAL_MIXER,),
        'movement_type': MaterialMovement.TYPE_RAW_TO_CHEMICAL_MIXER,
    },
    'finishing-mixer-loading': {
        'title': 'Загрузка песочного миксера',
        'sources': (ProductionContainer.KIND_CHEMICAL_MIXER,),
        'destinations': (ProductionContainer.KIND_FINISHING_MIXER,),
        'movement_type': MaterialMovement.TYPE_CHEMICAL_TO_FINISHING_MIXER,
    },
    'sand-mixer-diesel-drain': {
        'title': 'Слив солярки из вакуумного расширителя',
        'sources': (),
        'destinations': (ProductionContainer.KIND_FINISHED_DIESEL_TANK,),
        'movement_type': MaterialMovement.TYPE_VACUUM_EXPANDER_DIESEL_DRAIN,
        'legacy_movement_types': (MaterialMovement.TYPE_SAND_MIXER_DIRECT_DIESEL,),
        'from_expander': True,
    },
    'finished-product-loading': {
        'title': 'Перелив через финишный фильтр',
        'sources': (ProductionContainer.KIND_FINISHING_MIXER,),
        'destinations': (ProductionContainer.KIND_FINISHED_DIESEL_TANK, ProductionContainer.KIND_FINISHED_SPINDLE_TANK),
        'movement_type': MaterialMovement.TYPE_MIXER_TO_FINISHED_TANK,
        'via_filter': True,
    },
}

OIL_CONTAINER_PATHS = {
    'chemical-mixers': ProductionContainer.KIND_CHEMICAL_MIXER,
    'finishing-mixers': ProductionContainer.KIND_FINISHING_MIXER,
    'finishing-filters': ProductionContainer.KIND_FINISHING_FILTER,
    'finished-diesel-tanks': ProductionContainer.KIND_FINISHED_DIESEL_TANK,
    'finished-spindle-tanks': ProductionContainer.KIND_FINISHED_SPINDLE_TANK,
}


def lock_oil_line():
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s)', [734092601])


def active_finishing_filter():
    return ProductionContainer.objects.filter(kind=ProductionContainer.KIND_FINISHING_FILTER, is_active=True).first()


def container_oil_product(container):
    if container.kind in (ProductionContainer.KIND_RAW_DIESEL_TANK, ProductionContainer.KIND_FINISHED_DIESEL_TANK):
        return 'diesel'
    if container.kind in (ProductionContainer.KIND_RAW_SPINDLE_TANK, ProductionContainer.KIND_FINISHED_SPINDLE_TANK):
        return 'spindle'
    return container.oil_product


def oil_transfer_error(source, destination, volume, product, *, destination_credit=None, allow_discrepancies=False):
    source_product = container_oil_product(source)
    if not product or (source_product != product and not (allow_discrepancies and not source_product)):
        return 'Продукт источника не соответствует движению.'
    if not allow_discrepancies and source.current_volume_liters < volume:
        return 'В источнике недостаточно продукта.'
    if source.kind in ProductionContainer.SHARED_OIL_KINDS and not source_product and shared_line_conflict(product):
        return 'Общая линия занята другим продуктом. Сначала полностью освободите линию.'
    return oil_destination_error(destination, volume if destination_credit is None else destination_credit, product,
                                 allow_discrepancies=allow_discrepancies)


def shared_line_conflict(product):
    return ProductionContainer.objects.filter(kind__in=ProductionContainer.SHARED_OIL_KINDS).exclude(
        current_volume_liters=0,
    ).exclude(oil_product=product).exists()


def oil_destination_error(destination, credit, product, *, allow_discrepancies=False):
    if not allow_discrepancies and destination.current_volume_liters + credit > destination.capacity_liters:
        return 'Объём превышает свободную вместимость получателя.'
    destination_product = container_oil_product(destination)
    if destination_product and destination_product != product:
        return 'Нельзя смешивать солярку и веретенку.'
    if destination.kind in ProductionContainer.SHARED_OIL_KINDS and shared_line_conflict(product):
        return 'Общая линия занята другим продуктом. Сначала полностью освободите линию.'
    return None


def save_oil_balance(container, volume, product=None):
    container.current_volume_liters = volume
    if container.kind in ProductionContainer.SHARED_OIL_KINDS:
        container.oil_product = (product or container.oil_product) if volume else ''
    container.save(update_fields=['current_volume_liters', 'oil_product', 'updated_at'])


def oil_incoming_movement_types(kind):
    return tuple(
        movement_type
        for config in OIL_FINISHING_STEPS.values() if kind in config['destinations']
        for movement_type in (config['movement_type'], *config.get('legacy_movement_types', ()))
    )


@csrf_exempt
def oil_containers_view(request, container_path):
    from .views import _production_containers_view
    kind = OIL_CONTAINER_PATHS.get(container_path)
    if kind is None:
        return JsonResponse({'detail': 'Production container not found.'}, status=404)
    return _production_containers_view(request, kind)


def _idempotent_response(existing, user, config, source_id, destination_id, volume, requested_product):
    from .views import _serialize_movement
    if (existing.created_by_id != user.pk or existing.movement_type != config['movement_type']
            or existing.source_container_id != source_id or existing.destination_container_id != destination_id
            or existing.volume_liters != volume or (requested_product and existing.oil_product != requested_product)):
        return JsonResponse({'detail': 'Ключ повторного запроса уже использован для другой операции.'}, status=409)
    return JsonResponse(_serialize_movement(existing))


@csrf_exempt
def oil_movements_view(request, step):
    from .views import (
        _audit_operation, _invalid_json_body, _json_body, _method_not_allowed,
        _movement_number, _require_processing_permission, _serialize_movement,
    )
    config = OIL_FINISHING_STEPS.get(step)
    if config is None:
        return JsonResponse({'detail': 'Movement not found.'}, status=404)
    user, error = _require_processing_permission(request, step)
    if error:
        return error
    if request.method == 'GET':
        try:
            page = max(1, int(request.GET.get('page', 1)))
        except ValueError:
            return JsonResponse({'detail': 'Некорректный номер страницы.'}, status=400)
        movement_types = [config['movement_type'], *config.get('legacy_movement_types', ())]
        if config.get('via_filter'):
            movement_types.append(MaterialMovement.TYPE_FILTER_TO_FINISHED_TANK)
        rows = MaterialMovement.objects.filter(movement_type__in=movement_types).select_related('created_by', 'via_filter')
        total = rows.count()
        page_count = max(1, (total + 9) // 10)
        page = min(page, page_count)
        filter_equipment = active_finishing_filter() if config.get('via_filter') else None
        return JsonResponse({
            'items': [_serialize_movement(row) for row in rows.order_by('-moved_at', '-id')[(page - 1) * 10:page * 10]],
            'total': total, 'page': page, 'page_count': page_count,
            'filter_name': filter_equipment.display_name if filter_equipment else '',
            'line_product': ProductionContainer.objects.filter(
                kind__in=ProductionContainer.SHARED_OIL_KINDS,
            ).exclude(current_volume_liters=0).values_list('oil_product', flat=True).first() or '',
        })
    if request.method != 'POST':
        return _method_not_allowed()
    body = _json_body(request)
    if not isinstance(body, dict):
        return _invalid_json_body()
    from_expander = config.get('from_expander', False)
    requested_product = body.get('oil_product', '')
    if requested_product not in ('', 'diesel', 'spindle') or (from_expander and requested_product not in ('', 'diesel')):
        return JsonResponse({'detail': 'Продукт источника не соответствует движению.'}, status=400)
    if from_expander and body.get('source_id') not in (None, ''):
        return JsonResponse({'detail': 'При сливе из расширителя не нужно выбирать песочный миксер.'}, status=400)
    try:
        source_value = str(body.get('source_id', '')).strip()
        destination_value = str(body.get('destination_id', '')).strip()
        if (not from_expander and not source_value.isdecimal()) or not destination_value.isdecimal():
            raise ValueError
        source_id = None if from_expander else int(source_value)
        destination_id = int(destination_value)
        if (source_id is not None and not 0 < source_id < 2 ** 63) or not 0 < destination_id < 2 ** 63:
            raise ValueError
        volume = Decimal(str(body.get('volume_liters')))
        if not volume.is_finite() or not 0 < volume <= Decimal('99999999999.999') or volume != volume.quantize(Decimal('0.001')):
            raise ValueError
        volume = volume.quantize(Decimal('0.001'))
    except (TypeError, ValueError, InvalidOperation, OverflowError):
        detail = (
            'Выберите бак и укажите положительный объём с точностью до 0,001 л.' if from_expander
            else 'Выберите источник, получателя и положительный объём с точностью до 0,001 л.'
        )
        return JsonResponse({'detail': detail}, status=400)
    key = body.get('idempotency_key')
    if not isinstance(key, str) or not key.strip() or len(key) > 80:
        return JsonResponse({'detail': 'Valid idempotency key is required.'}, status=400)
    with transaction.atomic():
        lock_oil_line()
        existing = MaterialMovement.objects.filter(idempotency_key=key).select_related('created_by').first()
        if existing:
            return _idempotent_response(existing, user, config, source_id, destination_id, volume, requested_product)
        container_ids = [destination_id] if from_expander else [source_id, destination_id]
        containers = {container.pk: container for container in ProductionContainer.objects.select_for_update().filter(
            pk__in=container_ids,
        ).order_by('pk')}
        source, destination = containers.get(source_id), containers.get(destination_id)
        if not from_expander and (source is None or not source.is_active or source.kind not in config['sources']):
            return JsonResponse({'detail': 'Выберите активный источник соответствующего этапа.'}, status=400)
        if destination is None or not destination.is_active or destination.kind not in config['destinations']:
            return JsonResponse({'detail': 'Выберите активного получателя соответствующего этапа.'}, status=400)
        if from_expander:
            product = 'diesel'
            error = oil_destination_error(destination, volume, product, allow_discrepancies=True)
            source_after = None
        else:
            known_product = container_oil_product(source)
            if known_product and requested_product and known_product != requested_product:
                return JsonResponse({'detail': 'Продукт источника не соответствует движению.'}, status=400)
            product = known_product or requested_product
            if not product:
                return JsonResponse({'detail': 'Выберите продукт исходного миксера.', 'product_required': True}, status=400)
            error = oil_transfer_error(source, destination, volume, product, allow_discrepancies=True)
            source_after = Decimal('0.000') if config.get('via_filter') else source.current_volume_liters - volume
        if error:
            return JsonResponse({'detail': error}, status=400)
        warnings = balance_warnings(source, destination, volume)
        error = balance_error(body, warnings, source_after, destination.current_volume_liters + volume)
        if error:
            return error
        filter_equipment = active_finishing_filter() if config.get('via_filter') else None
        if config.get('via_filter') and filter_equipment is None:
            return JsonResponse({'detail': 'Настройте активный финишный фильтр.'}, status=400)
        product_name = dict(ProductionContainer.OIL_PRODUCTS)[product]
        try:
            with transaction.atomic():
                movement = MaterialMovement.objects.create(
                    movement_number=_movement_number(), movement_type=config['movement_type'],
                    source_container=source, destination_container=destination, product_name=product_name,
                    via_filter=filter_equipment,
                    oil_product=product, volume_liters=volume, created_by=user, idempotency_key=key,
                    source_snapshot=source.display_name if source else VACUUM_EXPANDER_SNAPSHOT,
                    destination_snapshot=destination.display_name,
                    source_volume_before=source.current_volume_liters if source else None, source_volume_after=source_after,
                    destination_volume_before=destination.current_volume_liters, destination_volume_after=destination.current_volume_liters + volume,
                    system_description=config['title'],
                    balance_warnings=warnings,
                )
        except IntegrityError:
            existing = MaterialMovement.objects.filter(idempotency_key=key).select_related('created_by').first()
            if existing:
                return _idempotent_response(existing, user, config, source_id, destination_id, volume, requested_product)
            raise
        if source:
            save_oil_balance(source, movement.source_volume_after, product)
        save_oil_balance(destination, movement.destination_volume_after, product)
        _audit_operation('movement_created', 'material_movement', movement.pk, user, {
            'movement_number': movement.movement_number, 'volume_liters': str(volume), 'product_name': product_name,
            'balance_warnings': warnings,
        })
        return JsonResponse(_serialize_movement(movement), status=201)


def oil_overview():
    from .views import _overview_container_items, _overview_container_totals
    result = {}
    for kind in OIL_CONTAINER_PATHS.values():
        if kind == ProductionContainer.KIND_FINISHING_FILTER:
            continue
        items = _overview_container_items(kind, *oil_incoming_movement_types(kind))
        products = dict(ProductionContainer.objects.filter(kind=kind).values_list('pk', 'oil_product'))
        for item in items:
            item['oil_product'] = products[item['id']]
        if kind == ProductionContainer.KIND_FINISHING_MIXER:
            latest_loadings = WarehouseDocumentLine.objects.filter(
                document__production_target=WarehouseDocument.TARGET_BENTONITE_MIXER,
                document__status=WarehouseDocument.STATUS_POSTED,
                document__production_mixer_id__in=[item['id'] for item in items],
            ).order_by('document__production_mixer_id', '-document__posted_at', '-document_id').distinct(
                'document__production_mixer_id',
            ).values_list('document__production_mixer_id', 'quantity', 'document__posted_at')
            loadings_by_mixer = {
                mixer_id: (str(quantity), posted_at.isoformat())
                for mixer_id, quantity, posted_at in latest_loadings
            }
            for item in items:
                item['last_bentonite_kg'], item['last_bentonite_at'] = loadings_by_mixer.get(item['id'], (None, None))
        result[kind] = {**_overview_container_totals(kind), 'items': items}
    filter_equipment = active_finishing_filter()
    result[ProductionContainer.KIND_FINISHING_FILTER] = {
        'name': filter_equipment.display_name if filter_equipment else '',
    }
    return result
