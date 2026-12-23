from django.contrib.auth import get_user_model
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone


class Permission(models.Model):
    code = models.SlugField(max_length=80, unique=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class Module(models.Model):
    code = models.SlugField(max_length=80, unique=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    default_path = models.CharField(max_length=160, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class AccessGroup(models.Model):
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    modules = models.ManyToManyField(Module, through='GroupModuleAccess', related_name='access_groups', blank=True)
    start_module = models.ForeignKey(Module, on_delete=models.SET_NULL, null=True, blank=True, related_name='start_groups')

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class GroupModuleAccess(models.Model):
    group = models.ForeignKey(AccessGroup, on_delete=models.CASCADE, related_name='module_access')
    module = models.ForeignKey(Module, on_delete=models.CASCADE, related_name='group_access')
    permissions = models.ManyToManyField(Permission, related_name='group_module_access', blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['group', 'module'], name='unique_group_module_access'),
        ]
        ordering = ['group__name', 'module__name']

    def __str__(self):
        return f'{self.group} · {self.module}'


class UserProfile(models.Model):
    class InterfaceLanguage(models.TextChoices):
        RUSSIAN = 'ru', 'Русский'
        UZBEK = 'uz', 'O‘zbekcha'

    user = models.OneToOneField(get_user_model(), on_delete=models.CASCADE, related_name='access_profile')
    group = models.ForeignKey(AccessGroup, on_delete=models.SET_NULL, null=True, blank=True, related_name='users')
    interface_language = models.CharField(max_length=2, choices=InterfaceLanguage.choices, blank=True, default='')

    class Meta:
        ordering = ['user__username']

    def __str__(self):
        return self.user.get_username()


@receiver(post_save, sender=get_user_model())
def ensure_user_profile(sender, instance, **kwargs):
    UserProfile.objects.get_or_create(user=instance)


class City(models.Model):
    name = models.CharField(max_length=120, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'cities'

    def __str__(self):
        return self.name


class Supplier(models.Model):
    company_name = models.CharField(max_length=180)
    city = models.ForeignKey(City, on_delete=models.PROTECT, related_name='suppliers')
    address = models.CharField(max_length=255)
    phone = models.CharField(max_length=120)

    class Meta:
        ordering = ['company_name']

    def __str__(self):
        return self.company_name


class RawMaterialReceipt(models.Model):
    UNIT_LITERS = 'liters'
    UNIT_KILOGRAMS = 'kilograms'
    UNIT_CHOICES = [
        (UNIT_LITERS, 'Литры'),
        (UNIT_KILOGRAMS, 'Килограммы'),
    ]

    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='raw_material_receipts')
    input_quantity = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    input_unit = models.CharField(max_length=12, choices=UNIT_CHOICES, default=UNIT_LITERS)
    quantity_liters = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    is_completed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.supplier} · {self.quantity_liters or self.input_quantity}'


class ReceiptBatch(models.Model):
    receipt = models.ForeignKey(RawMaterialReceipt, on_delete=models.CASCADE, related_name='batches')
    sequence_number = models.PositiveIntegerField(default=1)
    input_quantity = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    input_unit = models.CharField(max_length=12, choices=RawMaterialReceipt.UNIT_CHOICES, default=RawMaterialReceipt.UNIT_LITERS)
    quantity_liters = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['receipt', 'sequence_number'], name='unique_receipt_batch_number'),
        ]
        ordering = ['receipt_id', 'sequence_number']

    def __str__(self):
        return f'{self.receipt} · Партия #{self.sequence_number}'


class SupplierBatchCost(models.Model):
    batch = models.OneToOneField(ReceiptBatch, on_delete=models.PROTECT, related_name='supplier_cost')
    total_amount = models.DecimalField(max_digits=18, decimal_places=2)
    quantity_kg = models.DecimalField(max_digits=23, decimal_places=7)
    quantity_liters = models.DecimalField(max_digits=14, decimal_places=3)
    updated_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(total_amount__gte=0, quantity_kg__gt=0, quantity_liters__gt=0),
                name='supplier_cost_amount_and_quantities_valid',
            ),
        ]


class SupplierPayment(models.Model):
    class Method(models.TextChoices):
        BANK = 'bank_transfer', 'Банковский перевод'
        CASH = 'cash', 'Наличными'
        P2P = 'p2p', 'Картой (P2P)'

    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='raw_material_payments')
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    method = models.CharField(max_length=16, choices=Method.choices)
    payment_date = models.DateField()
    request_id = models.UUIDField(unique=True)
    target_batches = models.ManyToManyField(ReceiptBatch, through='SupplierPaymentTarget')
    created_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['payment_date', 'pk']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0, method__in=['bank_transfer', 'cash', 'p2p']),
                name='supplier_payment_amount_method_valid',
            ),
        ]


class SupplierPaymentTarget(models.Model):
    payment = models.ForeignKey(SupplierPayment, on_delete=models.PROTECT, related_name='targets')
    batch = models.ForeignKey(ReceiptBatch, on_delete=models.PROTECT, related_name='supplier_payment_targets')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['payment', 'batch'], name='unique_supplier_payment_target')]


class SupplierPaymentAllocation(models.Model):
    payment = models.ForeignKey(SupplierPayment, on_delete=models.PROTECT, related_name='allocations')
    cost = models.ForeignKey(SupplierBatchCost, on_delete=models.PROTECT, related_name='allocations')
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name='supplier_allocation_amount_positive')]


class SupplierPaymentCancellation(models.Model):
    payment = models.OneToOneField(SupplierPayment, on_delete=models.PROTECT, related_name='cancellation')
    reason = models.CharField(max_length=500)
    created_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)


class LaboratoryAnalysis(models.Model):
    receipt = models.OneToOneField(RawMaterialReceipt, on_delete=models.CASCADE, related_name='laboratory_analysis', null=True, blank=True)
    batch = models.OneToOneField(ReceiptBatch, on_delete=models.CASCADE, related_name='laboratory_analysis', null=True, blank=True)
    density = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    flash_point_temperature = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    current_temperature = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    water_percentage = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    is_approved = models.BooleanField(default=False)
    is_rejected = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-id']

    @property
    def is_filled(self):
        return all([
            self.density is not None,
            self.current_temperature is not None,
        ])

    def __str__(self):
        return f'Анализ #{self.pk} · {self.receipt}'


class OilGrade(models.Model):
    name = models.CharField(max_length=120, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class ProductionContainer(models.Model):
    KIND_RECEIVING_TANK = 'receiving_tank'
    KIND_PREHEATING_BOILER = 'preheating_boiler'
    KIND_CHEMICAL_MIXER = 'chemical_mixer'
    KIND_PROCESSING_WORKSHOP = 'processing_workshop'
    KIND_RAW_DIESEL_TANK = 'raw_diesel_tank'
    KIND_RAW_SPINDLE_TANK = 'raw_spindle_tank'
    KIND_NIGROL_TANK = 'nigrol_tank'
    KIND_FINISHING_MIXER = 'finishing_mixer'
    KIND_FINISHING_FILTER = 'finishing_filter'
    KIND_FINISHED_DIESEL_TANK = 'finished_diesel_tank'
    KIND_FINISHED_SPINDLE_TANK = 'finished_spindle_tank'
    KIND_CONCENTRATE_REACTOR = 'concentrate_reactor'
    KIND_OIL_BLENDER = 'oil_blender'
    KIND_FINISHED_OIL_TANK = 'finished_oil_tank'
    OIL_BATCH_KINDS = (KIND_CONCENTRATE_REACTOR, KIND_OIL_BLENDER)
    SHARED_OIL_KINDS = (KIND_CHEMICAL_MIXER, KIND_FINISHING_MIXER)
    RECYCLING_KINDS = (
        KIND_RECEIVING_TANK, KIND_PREHEATING_BOILER, KIND_PROCESSING_WORKSHOP,
        KIND_RAW_DIESEL_TANK, KIND_RAW_SPINDLE_TANK, KIND_NIGROL_TANK, *SHARED_OIL_KINDS,
        KIND_FINISHED_DIESEL_TANK, KIND_FINISHED_SPINDLE_TANK,
    )
    OIL_PRODUCTS = [('diesel', 'Солярка'), ('spindle', 'Веретенка')]
    KIND_CHOICES = [
        (KIND_RECEIVING_TANK, 'Приёмный бак'),
        (KIND_PREHEATING_BOILER, 'Котёл первичного прогрева'),
        (KIND_CHEMICAL_MIXER, 'Химический миксер'),
        (KIND_PROCESSING_WORKSHOP, 'Реактор переработки'),
        (KIND_RAW_DIESEL_TANK, 'Бак сырой солярки'),
        (KIND_RAW_SPINDLE_TANK, 'Бак сырой веретенки'),
        (KIND_NIGROL_TANK, 'Бак нигрола'),
        (KIND_FINISHING_MIXER, 'Песочный миксер'),
        (KIND_FINISHING_FILTER, 'Финишный фильтр'),
        (KIND_FINISHED_DIESEL_TANK, 'Бак готовой солярки'),
        (KIND_FINISHED_SPINDLE_TANK, 'Бак готовой веретенки'),
        (KIND_CONCENTRATE_REACTOR, 'Реактор концентрата'),
        (KIND_OIL_BLENDER, 'Блендинговый смеситель'),
        (KIND_FINISHED_OIL_TANK, 'Бак товарного масла'),
    ]

    kind = models.CharField(max_length=32, choices=KIND_CHOICES)
    number = models.PositiveIntegerField()
    system_code = models.SlugField(max_length=80, unique=True)
    capacity_liters = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    current_volume_liters = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    oil_product = models.CharField(max_length=10, choices=OIL_PRODUCTS, blank=True, default='')
    oil_grade = models.ForeignKey(OilGrade, on_delete=models.PROTECT, null=True, blank=True, related_name='containers')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['kind', 'number'], name='unique_production_container_number'),
            models.CheckConstraint(condition=models.Q(number__gt=0), name='production_container_number_positive'),
            models.CheckConstraint(
                condition=(models.Q(kind='finishing_filter', capacity_liters__isnull=True, current_volume_liters=0)
                           | (~models.Q(kind='finishing_filter') & models.Q(capacity_liters__isnull=False, capacity_liters__gt=0))),
                name='production_volume_only_for_containers',
            ),
            models.UniqueConstraint(
                fields=['kind'], condition=models.Q(kind='finishing_filter', is_active=True),
                name='one_active_finishing_filter',
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=['receiving_tank', 'preheating_boiler', 'raw_diesel_tank', 'raw_spindle_tank',
                                            'nigrol_tank', 'chemical_mixer', 'finishing_mixer', 'finished_diesel_tank',
                                            'finished_spindle_tank']) | models.Q(current_volume_liters__gte=0),
                name='production_container_volume_nonnegative',
            ),
            models.CheckConstraint(
                condition=~models.Q(kind__in=['concentrate_reactor', 'oil_blender']) | models.Q(current_volume_liters=0),
                name='oil_process_vessel_no_inferred_volume',
            ),
            models.CheckConstraint(
                condition=models.Q(kind='finished_oil_tank', oil_grade__isnull=False) | (~models.Q(kind='finished_oil_tank') & models.Q(oil_grade__isnull=True)),
                name='oil_tank_grade_required',
            ),
            models.CheckConstraint(
                condition=(
                    (models.Q(kind__in=['chemical_mixer', 'finishing_mixer'], oil_product__in=['diesel', 'spindle'])
                     & ~models.Q(current_volume_liters=0))
                    | models.Q(kind__in=['chemical_mixer', 'finishing_mixer'], current_volume_liters=0, oil_product='')
                    | (~models.Q(kind__in=['chemical_mixer', 'finishing_mixer']) & models.Q(oil_product=''))
                ),
                name='production_container_oil_product_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=['receiving_tank', 'preheating_boiler', 'raw_diesel_tank', 'raw_spindle_tank',
                                            'nigrol_tank', 'chemical_mixer', 'finishing_mixer', 'finished_diesel_tank',
                                            'finished_spindle_tank']) | models.Q(current_volume_liters__lte=models.F('capacity_liters')),
                name='production_container_volume_within_capacity',
            ),
        ]
        ordering = ['kind', 'number']

    @property
    def display_name(self):
        prefix = dict(self.KIND_CHOICES)[self.kind]
        return f'{prefix} №{self.number}'

    def __str__(self):
        return self.display_name


class ContainerReconciliation(models.Model):
    created_at = models.DateTimeField(default=timezone.now)


class ContainerReconciliationRevision(models.Model):
    reconciliation = models.ForeignKey(ContainerReconciliation, on_delete=models.PROTECT, related_name='revisions')
    number = models.PositiveIntegerField()
    created_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True)
    operator_name = models.CharField(max_length=150)
    eligible_count = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['reconciliation', 'number'], name='unique_container_reconciliation_revision'),
        ]


class ContainerMeasurement(models.Model):
    revision = models.ForeignKey(ContainerReconciliationRevision, on_delete=models.PROTECT, related_name='measurements')
    container = models.ForeignKey(ProductionContainer, on_delete=models.PROTECT, related_name='measurements')
    container_name = models.CharField(max_length=120)
    expected_liters = models.DecimalField(max_digits=14, decimal_places=3, null=True)
    previous_liters = models.DecimalField(max_digits=14, decimal_places=3)
    actual_liters = models.DecimalField(max_digits=14, decimal_places=3)
    previous_product = models.CharField(max_length=10, blank=True)
    actual_product = models.CharField(max_length=10, blank=True)
    movement_watermark = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['revision', 'container'], name='unique_container_measurement_in_revision'),
            models.CheckConstraint(
                condition=models.Q(actual_liters__gte=0),
                name='container_measurement_volumes_nonnegative',
            ),
        ]


class MaterialMovement(models.Model):
    TYPE_RECEIPT_TO_TANK = 'receipt_to_tank'
    TYPE_TANK_TO_BOILER = 'tank_to_boiler'
    TYPE_BOILER_TO_WORKSHOP = 'boiler_to_workshop'
    TYPE_BOILER_TO_REACTOR = 'boiler_to_reactor'
    TYPE_RECEIVER_TO_RAW_DIESEL_TANK = 'receiver_to_raw_diesel_tank'
    TYPE_RECEIVER_TO_RAW_SPINDLE_TANK = 'receiver_to_raw_spindle_tank'
    TYPE_RECEIVER_TO_RECEIVING_TANK = 'receiver_to_receiving_tank'
    TYPE_REACTOR_TO_NIGROL_TANK = 'reactor_to_nigrol_tank'
    REACTOR_OUTLET_TYPES = (
        TYPE_RECEIVER_TO_RAW_DIESEL_TANK,
        TYPE_RECEIVER_TO_RAW_SPINDLE_TANK,
        TYPE_RECEIVER_TO_RECEIVING_TANK,
        TYPE_REACTOR_TO_NIGROL_TANK,
    )
    LEGACY_WORKSHOP_TYPES = ('boiler_to_workshop', 'workshop_to_raw_diesel_tank', 'workshop_to_raw_spindle_tank', 'workshop_to_nigrol_tank')
    TYPE_RAW_TO_CHEMICAL_MIXER = 'raw_to_chemical_mixer'
    TYPE_CHEMICAL_TO_FINISHING_MIXER = 'chemical_to_finishing_mixer'
    TYPE_BOILER_TO_CHEMICAL_MIXER = 'boiler_to_chemical_mixer'
    TYPE_CHEMICAL_MIXER_TO_WORKSHOP = 'chemical_mixer_to_workshop'
    TYPE_WORKSHOP_TO_RAW_DIESEL_TANK = 'workshop_to_raw_diesel_tank'
    TYPE_WORKSHOP_TO_RAW_SPINDLE_TANK = 'workshop_to_raw_spindle_tank'
    TYPE_WORKSHOP_TO_NIGROL_TANK = 'workshop_to_nigrol_tank'
    TYPE_RAW_TO_FINISHING_MIXER = 'raw_to_finishing_mixer'
    TYPE_MIXER_TO_FILTER = 'mixer_to_filter'
    TYPE_FILTER_TO_FINISHED_TANK = 'filter_to_finished_tank'
    TYPE_MIXER_TO_FINISHED_TANK = 'mixer_to_finished_tank'
    TYPE_SAND_MIXER_DIRECT_DIESEL = 'sand_mixer_direct_diesel'
    TYPE_VACUUM_EXPANDER_DIESEL_DRAIN = 'vacuum_expander_diesel_drain'
    TYPE_SPINDLE_TO_CONCENTRATE = 'spindle_to_concentrate'
    TYPE_SPINDLE_TO_BLENDER = 'spindle_to_blender'
    TYPE_CONCENTRATE_TO_BLENDER = 'concentrate_to_blender'
    TYPE_BLENDER_TO_OIL_TANK = 'blender_to_oil_tank'
    TYPE_OIL_FILLING = 'oil_filling'
    TYPE_SALES_SHIPMENT = 'sales_shipment'
    TYPE_LEGACY_SALES_PACKAGING = 'sales_packaging'
    SALES_TYPES = (TYPE_SALES_SHIPMENT, TYPE_LEGACY_SALES_PACKAGING)
    OIL_MANUFACTURING_TYPES = (TYPE_SPINDLE_TO_CONCENTRATE, TYPE_SPINDLE_TO_BLENDER, TYPE_CONCENTRATE_TO_BLENDER, TYPE_BLENDER_TO_OIL_TANK, TYPE_OIL_FILLING)
    OIL_FINISHING_TYPES = (TYPE_RAW_TO_CHEMICAL_MIXER, TYPE_CHEMICAL_TO_FINISHING_MIXER, TYPE_RAW_TO_FINISHING_MIXER, TYPE_MIXER_TO_FINISHED_TANK)
    LEGACY_FILTER_TYPES = (TYPE_MIXER_TO_FILTER, TYPE_FILTER_TO_FINISHED_TANK)
    TYPE_COMPENSATION = 'compensation'
    TYPE_CHOICES = [
        (TYPE_RECEIPT_TO_TANK, 'Поступление из приёмки'),
        (TYPE_TANK_TO_BOILER, 'Загрузка котла'),
        (TYPE_BOILER_TO_WORKSHOP, 'Загрузка в цех переработки'),
        (TYPE_BOILER_TO_REACTOR, 'Загрузка реактора переработки'),
        (TYPE_RECEIVER_TO_RAW_DIESEL_TANK, 'Слив солярки из ресивера'),
        (TYPE_RECEIVER_TO_RAW_SPINDLE_TANK, 'Слив веретенки из ресивера'),
        (TYPE_RECEIVER_TO_RECEIVING_TANK, 'Слив бракованной партии из ресивера'),
        (TYPE_REACTOR_TO_NIGROL_TANK, 'Отгрузка нигрола из реактора'),
        (TYPE_RAW_TO_CHEMICAL_MIXER, 'Загрузка химического миксера'),
        (TYPE_CHEMICAL_TO_FINISHING_MIXER, 'Загрузка песочного миксера'),
        (TYPE_BOILER_TO_CHEMICAL_MIXER, 'Загрузка химического миксера (прежний маршрут)'),
        (TYPE_CHEMICAL_MIXER_TO_WORKSHOP, 'Загрузка в цех переработки (прежний маршрут)'),
        (TYPE_WORKSHOP_TO_RAW_DIESEL_TANK, 'Загрузка бака сырой солярки'),
        (TYPE_WORKSHOP_TO_RAW_SPINDLE_TANK, 'Загрузка бака сырой веретенки'),
        (TYPE_WORKSHOP_TO_NIGROL_TANK, 'Отгрузка нигрола'),
        (TYPE_RAW_TO_FINISHING_MIXER, 'Загрузка песочного миксера (прежний маршрут)'),
        (TYPE_MIXER_TO_FILTER, 'Загрузка финишного фильтра'),
        (TYPE_FILTER_TO_FINISHED_TANK, 'Загрузка бака готовой продукции'),
        (TYPE_MIXER_TO_FINISHED_TANK, 'Перелив через финишный фильтр'),
        (TYPE_SAND_MIXER_DIRECT_DIESEL, 'Прямой слив солярки из песочного миксера'),
        (TYPE_VACUUM_EXPANDER_DIESEL_DRAIN, 'Слив солярки из вакуумного расширителя'),
        (TYPE_SPINDLE_TO_CONCENTRATE, 'Загрузка реактора концентрата'),
        (TYPE_SPINDLE_TO_BLENDER, 'Загрузка основы в смеситель'),
        (TYPE_CONCENTRATE_TO_BLENDER, 'Передача концентрата в смеситель'),
        (TYPE_BLENDER_TO_OIL_TANK, 'Перелив товарного масла в бак'),
        (TYPE_OIL_FILLING, 'Розлив товарного масла'),
        (TYPE_SALES_SHIPMENT, 'Отгрузка продажи наливом'),
        (TYPE_LEGACY_SALES_PACKAGING, 'Фасовка для продажи'),
        (TYPE_COMPENSATION, 'Компенсирующее движение'),
    ]

    STATUS_CONFIRMED = 'confirmed'
    STATUS_CHOICES = [
        (STATUS_CONFIRMED, 'Подтверждено'),
    ]

    movement_number = models.CharField(max_length=40, unique=True)
    movement_type = models.CharField(max_length=32, choices=TYPE_CHOICES)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_CONFIRMED)
    source_container = models.ForeignKey(
        ProductionContainer,
        on_delete=models.PROTECT,
        related_name='outgoing_movements',
        null=True,
        blank=True,
    )
    destination_container = models.ForeignKey(
        ProductionContainer,
        on_delete=models.PROTECT,
        related_name='incoming_movements',
        null=True,
        blank=True,
    )
    product_name = models.CharField(max_length=120, default='Отработанное масло')
    oil_product = models.CharField(max_length=10, choices=ProductionContainer.OIL_PRODUCTS, blank=True, default='')
    source_oil_batch = models.ForeignKey('OilManufacturingBatch', on_delete=models.PROTECT, null=True, blank=True, related_name='outgoing_movements')
    destination_oil_batch = models.ForeignKey('OilManufacturingBatch', on_delete=models.PROTECT, null=True, blank=True, related_name='incoming_movements')
    receiver_run = models.ForeignKey('ReceiverRun', on_delete=models.PROTECT, null=True, blank=True, related_name='discharges')
    via_filter = models.ForeignKey(ProductionContainer, on_delete=models.PROTECT, null=True, blank=True, related_name='filtered_movements')
    oil_grade = models.ForeignKey(OilGrade, on_delete=models.PROTECT, null=True, blank=True, related_name='movements')
    volume_liters = models.DecimalField(max_digits=14, decimal_places=3)
    moved_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        related_name='material_movements',
        null=True,
        blank=True,
    )
    receipt = models.ForeignKey(
        RawMaterialReceipt,
        on_delete=models.SET_NULL,
        related_name='material_movements',
        null=True,
        blank=True,
    )
    receipt_batch = models.ForeignKey(
        ReceiptBatch,
        on_delete=models.SET_NULL,
        related_name='material_movements',
        null=True,
        blank=True,
    )
    compensates = models.OneToOneField(
        'self',
        on_delete=models.PROTECT,
        related_name='compensation',
        null=True,
        blank=True,
    )
    is_compensated = models.BooleanField(default=False)
    source_event_key = models.CharField(max_length=160, unique=True, null=True, blank=True)
    idempotency_key = models.CharField(max_length=80, unique=True, null=True, blank=True)
    source_snapshot = models.CharField(max_length=180, blank=True)
    destination_snapshot = models.CharField(max_length=180, blank=True)
    receipt_snapshot = models.CharField(max_length=180, blank=True)
    batch_snapshot = models.CharField(max_length=180, blank=True)
    source_volume_before = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    source_volume_after = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    destination_volume_before = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    destination_volume_after = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    balance_warnings = models.JSONField(default=list, blank=True)
    reason = models.TextField(blank=True)
    system_description = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(volume_liters__gt=0), name='material_movement_volume_positive'),
            models.CheckConstraint(
                condition=(models.Q(movement_type='mixer_to_finished_tank', via_filter__isnull=False)
                           | (~models.Q(movement_type='mixer_to_finished_tank') & models.Q(via_filter__isnull=True))),
                name='finished_tank_transfer_records_filter',
            ),
            models.CheckConstraint(
                condition=~models.Q(movement_type='sand_mixer_direct_diesel') | models.Q(
                    oil_product='diesel', source_container__isnull=False, destination_container__isnull=False,
                    source_volume_before__isnull=False, source_volume_before__gt=0,
                    source_volume_after__isnull=False, source_volume_after=models.F('source_volume_before'),
                    destination_volume_before__isnull=False, destination_volume_after__isnull=False,
                    destination_volume_after=models.F('destination_volume_before') + models.F('volume_liters'),
                ),
                name='direct_diesel_discharge_snapshot_valid',
            ),
            models.CheckConstraint(
                condition=~models.Q(movement_type='vacuum_expander_diesel_drain') | (
                    models.Q(
                        oil_product='diesel', source_container__isnull=True, destination_container__isnull=False,
                        source_volume_before__isnull=True, source_volume_after__isnull=True,
                        destination_volume_before__isnull=False, destination_volume_after__isnull=False,
                        destination_volume_after=models.F('destination_volume_before') + models.F('volume_liters'),
                    ) & ~models.Q(source_snapshot='')
                ),
                name='vacuum_expander_drain_snapshot_valid',
            ),
            models.UniqueConstraint(
                fields=['receiver_run'], condition=models.Q(is_compensated=False, receiver_run__isnull=False),
                name='one_active_discharge_per_receiver_run',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        movement_type__in=['receiver_to_raw_diesel_tank', 'receiver_to_raw_spindle_tank', 'receiver_to_receiving_tank'],
                        receiver_run__isnull=False, source_container__isnull=True, destination_container__isnull=False,
                    )
                    | (~models.Q(movement_type__in=['receiver_to_raw_diesel_tank', 'receiver_to_raw_spindle_tank', 'receiver_to_receiving_tank'])
                       & models.Q(receiver_run__isnull=True))
                ),
                name='receiver_discharge_requires_run',
            ),
        ]
        ordering = ['-moved_at', '-id']

    def __str__(self):
        return self.movement_number


class ReceiverRun(models.Model):
    reactor = models.ForeignKey(ProductionContainer, on_delete=models.PROTECT, related_name='receiver_runs')
    loading = models.ForeignKey(MaterialMovement, on_delete=models.PROTECT, related_name='receiver_runs_started', null=True, blank=True)
    number = models.PositiveSmallIntegerField()
    opened_at = models.DateTimeField(default=timezone.now)
    closed_at = models.DateTimeField(null=True, blank=True)
    opened_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, related_name='opened_receiver_runs')
    closed_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, blank=True, related_name='closed_receiver_runs')
    open_key = models.CharField(max_length=80, unique=True)
    close_key = models.CharField(max_length=80, unique=True, null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(number__range=(1, 4)), name='receiver_number_in_range'),
            models.UniqueConstraint(fields=['reactor'], condition=models.Q(closed_at__isnull=True), name='one_open_receiver_per_reactor'),
            models.CheckConstraint(
                condition=(models.Q(closed_at__isnull=True, close_key__isnull=True)
                           | models.Q(closed_at__gte=models.F('opened_at'), closed_at__isnull=False, close_key__isnull=False)),
                name='receiver_close_after_open',
            ),
        ]


class ChemicalMixerDischarge(models.Model):
    TYPE_WATER = 'water'
    TYPE_WASTE = 'waste'
    TYPE_CHOICES = [(TYPE_WATER, 'Вода'), (TYPE_WASTE, 'Мусор')]

    mixer = models.ForeignKey(ProductionContainer, on_delete=models.PROTECT, related_name='chemical_discharges')
    mixer_name = models.CharField(max_length=120)
    discharge_type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    idempotency_key = models.CharField(max_length=80, unique=True)
    created_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, related_name='chemical_discharges')
    created_at = models.DateTimeField(default=timezone.now)

    @property
    def quantity_unit(self):
        return 'л' if self.discharge_type == self.TYPE_WATER else 'кг'

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name='chemical_discharge_quantity_positive'),
            models.CheckConstraint(condition=models.Q(discharge_type__in=['water', 'waste']), name='chemical_discharge_type_valid'),
        ]


class SandMixerDischarge(models.Model):
    mixer = models.ForeignKey(ProductionContainer, on_delete=models.PROTECT, related_name='sand_discharges')
    mixer_name = models.CharField(max_length=120)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    idempotency_key = models.CharField(max_length=80, unique=True)
    created_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, related_name='sand_discharges')
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name='sand_discharge_quantity_positive'),
        ]


class OilManufacturingBatch(models.Model):
    STATUS_OPEN = 'open'
    STATUS_COMPLETED = 'completed'
    STATUS_CANCELLED = 'cancelled'
    number = models.CharField(max_length=80, unique=True)
    equipment = models.ForeignKey(ProductionContainer, on_delete=models.PROTECT, related_name='oil_batches')
    oil_grade = models.ForeignKey(OilGrade, on_delete=models.PROTECT, null=True, blank=True, related_name='batches')
    grade_snapshot = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=12, choices=[('open', 'Открыта'), ('completed', 'Завершена'), ('cancelled', 'Отменена')], default='open')
    input_liters = models.DecimalField(max_digits=14, decimal_places=3)
    output_liters = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    polypropylene_quantity = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    material_document = models.OneToOneField('WarehouseDocument', on_delete=models.PROTECT, null=True, blank=True, related_name='oil_batch')
    idempotency_key = models.CharField(max_length=80, unique=True)
    request_snapshot = models.JSONField(default=dict)
    created_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, related_name='oil_batches')
    created_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [
            models.UniqueConstraint(fields=['equipment'], condition=models.Q(status='open'), name='one_open_oil_batch_per_equipment'),
            models.CheckConstraint(condition=models.Q(input_liters__gt=0), name='oil_batch_input_positive'),
            models.CheckConstraint(condition=models.Q(output_liters__gte=0), name='oil_batch_output_nonnegative'),
            models.CheckConstraint(condition=models.Q(polypropylene_quantity__gte=0), name='oil_batch_polypropylene_nonnegative'),
        ]


class OperationAuditLog(models.Model):
    RESULT_SUCCESS = 'success'
    RESULT_REJECTED = 'rejected'
    RESULT_CHOICES = [
        (RESULT_SUCCESS, 'Успешно'),
        (RESULT_REJECTED, 'Отклонено'),
    ]

    action = models.CharField(max_length=80)
    object_type = models.CharField(max_length=80)
    object_id = models.CharField(max_length=80, blank=True)
    result = models.CharField(max_length=20, choices=RESULT_CHOICES, default=RESULT_SUCCESS)
    user = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        related_name='operation_audit_logs',
        null=True,
        blank=True,
    )
    changes = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.action} · {self.object_type} #{self.object_id}'


class LoginAuditLog(models.Model):
    class Method(models.TextChoices):
        ERP = 'erp', 'ERP'
        MCP = 'mcp', 'MCP'

    user_id = models.PositiveBigIntegerField(db_index=True)
    username = models.CharField(max_length=150)
    full_name = models.CharField(max_length=301, blank=True)
    group_id = models.PositiveBigIntegerField(null=True, blank=True, db_index=True)
    group_name = models.CharField(max_length=120, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    browser = models.CharField(max_length=40, blank=True)
    operating_system = models.CharField(max_length=40, blank=True)
    method = models.CharField(max_length=3, choices=Method.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [models.Index(fields=['-created_at', '-id'], name='login_audit_time_idx')]


class InventoryCategory(models.Model):
    name = models.CharField(max_length=120, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class UnitOfMeasure(models.Model):
    DECIMAL_PLACES_CHOICES = [(0, 'Целые'), (1, 'Десятые'), (2, 'Сотые')]

    name = models.CharField(max_length=120, unique=True)
    symbol = models.CharField(max_length=20, unique=True)
    decimal_places = models.PositiveSmallIntegerField(choices=DECIMAL_PLACES_CHOICES, default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.symbol


class InventoryItem(models.Model):
    MATERIAL_GRANULES = 'granules'
    MATERIAL_DYE = 'dye'
    MATERIAL_POLYPROPYLENE = 'polypropylene'
    MATERIAL_BENTONITE = 'bentonite'
    MATERIAL_ACID = 'acid'
    MATERIAL_CHOICES = [
        ('', 'Не используется в производственной загрузке'),
        (MATERIAL_GRANULES, 'Гранулы'),
        (MATERIAL_DYE, 'Краситель'),
        (MATERIAL_POLYPROPYLENE, 'Полипропилен'),
        (MATERIAL_BENTONITE, 'Бентонит'),
        (MATERIAL_ACID, 'Кислота'),
    ]
    PRODUCT_CHOICES = [('', 'Не является выпускаемой упаковкой'), ('canisters', 'Канистры'), ('caps', 'Крышки')]

    name = models.CharField(max_length=180, unique=True)
    category = models.ForeignKey(InventoryCategory, on_delete=models.PROTECT, related_name='items')
    unit = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT, related_name='items')
    last_purchase_price = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    production_material = models.CharField(max_length=20, choices=MATERIAL_CHOICES, blank=True, default='')
    production_product = models.CharField(max_length=20, choices=PRODUCT_CHOICES, blank=True, default='')
    permanent_warehouses = models.ManyToManyField('Warehouse', related_name='permanent_items', blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(last_purchase_price__gte=0),
                name='inventory_item_purchase_price_nonnegative',
            ),
            models.CheckConstraint(
                condition=models.Q(production_material='') | models.Q(production_product=''),
                name='inventory_item_single_production_role',
            ),
            models.UniqueConstraint(
                fields=['production_material'], condition=models.Q(production_material='acid'),
                name='one_warehouse_acid_item',
            ),
        ]

    def __str__(self):
        return self.name


class Warehouse(models.Model):
    name = models.CharField(max_length=160, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class WarehouseBalance(models.Model):
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name='balances')
    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name='warehouse_balances')
    quantity = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    reagent_deficit = models.BooleanField(default=False)
    average_unit_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['warehouse__name', 'item__name']
        constraints = [
            models.UniqueConstraint(fields=['warehouse', 'item'], name='unique_warehouse_item_balance'),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=0, reagent_deficit=False) | models.Q(quantity__lt=0, reagent_deficit=True),
                name='warehouse_balance_reagent_deficit_consistent',
            ),
            models.CheckConstraint(
                condition=models.Q(average_unit_cost__gte=0),
                name='warehouse_balance_average_cost_nonnegative',
            ),
        ]

    def __str__(self):
        return f'{self.warehouse} · {self.item}: {self.quantity}'


class WarehouseDocumentSequence(models.Model):
    document_type = models.CharField(max_length=20)
    year = models.PositiveIntegerField()
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['document_type', 'year'], name='unique_warehouse_document_sequence'),
        ]


class WarehouseDocument(models.Model):
    SALES_SHIPMENT = 'shipment'
    LEGACY_PACKAGING_RECEIPT = 'packaging_receipt'
    TARGET_CANISTERS = 'canisters'
    TARGET_CAPS = 'caps'
    TARGET_OIL_CONCENTRATE = 'oil_concentrate'
    TARGET_BENTONITE_FILTER = 'bentonite_filter'
    TARGET_BENTONITE_MIXER = 'bentonite_mixer'
    TARGET_CHEMICAL_ACID = 'chemical_acid'
    TARGET_CHEMICAL_BENTONITE = 'chemical_bentonite'
    PRODUCTION_TARGET_CHOICES = [
        (TARGET_CANISTERS, 'Производство канистр'),
        (TARGET_CAPS, 'Производство крышек'),
        (TARGET_OIL_CONCENTRATE, 'Приготовление концентрата'),
        (TARGET_BENTONITE_FILTER, 'Загрузка бентонита'),
        (TARGET_BENTONITE_MIXER, 'Загрузка бентонита в песочный миксер'),
        (TARGET_CHEMICAL_ACID, 'Загрузка кислоты в химический миксер'),
        (TARGET_CHEMICAL_BENTONITE, 'Загрузка бентонита в химический миксер'),
    ]

    TYPE_RECEIPT = 'receipt'
    TYPE_ISSUE = 'issue'
    TYPE_TRANSFER = 'transfer'
    TYPE_INVENTORY = 'inventory'
    TYPE_CHOICES = [
        (TYPE_RECEIPT, 'Поступление'),
        (TYPE_ISSUE, 'Внутренний расход'),
        (TYPE_TRANSFER, 'Перемещение'),
        (TYPE_INVENTORY, 'Инвентаризация'),
    ]

    STATUS_DRAFT = 'draft'
    STATUS_POSTED = 'posted'
    STATUS_IN_TRANSIT = 'in_transit'
    STATUS_COMPLETED = 'completed'
    STATUS_REJECTED = 'rejected'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Черновик'),
        (STATUS_POSTED, 'Проведён'),
        (STATUS_IN_TRANSIT, 'В пути'),
        (STATUS_COMPLETED, 'Завершён'),
        (STATUS_REJECTED, 'Отклонён'),
        (STATUS_CANCELLED, 'Отменён'),
    ]

    number = models.CharField(max_length=40, unique=True)
    document_type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    document_date = models.DateTimeField(default=timezone.now)
    source_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name='outgoing_documents',
        null=True,
        blank=True,
    )
    destination_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name='incoming_documents',
        null=True,
        blank=True,
    )
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        related_name='warehouse_receipts',
        null=True,
        blank=True,
    )
    purpose = models.TextField(blank=True)
    sales_operation = models.CharField(max_length=24, blank=True, default='')
    production_target = models.CharField(max_length=20, choices=PRODUCTION_TARGET_CHOICES, blank=True, default='')
    production_filter = models.ForeignKey(ProductionContainer, on_delete=models.PROTECT, null=True, blank=True, related_name='filter_material_documents')
    production_mixer = models.ForeignKey(ProductionContainer, on_delete=models.PROTECT, null=True, blank=True, related_name='mixer_material_documents')
    idempotency_key = models.CharField(max_length=80, unique=True, null=True, blank=True)
    created_by = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        related_name='created_warehouse_documents',
        null=True,
    )
    posted_by = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        related_name='posted_warehouse_documents',
        null=True,
        blank=True,
    )
    confirmed_by = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        related_name='confirmed_warehouse_documents',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    posted_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-document_date', '-id']
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(production_target='bentonite_filter', production_filter__isnull=False)
                           | (~models.Q(production_target='bentonite_filter') & models.Q(production_filter__isnull=True))),
                name='bentonite_loading_records_filter',
            ),
            models.CheckConstraint(
                condition=(models.Q(production_target__in=['chemical_acid', 'chemical_bentonite', 'bentonite_mixer'], production_mixer__isnull=False)
                           | (~models.Q(production_target__in=['chemical_acid', 'chemical_bentonite', 'bentonite_mixer']) & models.Q(production_mixer__isnull=True))),
                name='production_loading_records_mixer',
            ),
            models.CheckConstraint(
                condition=models.Q(production_target='') | models.Q(
                    document_type='issue', source_warehouse__isnull=False,
                    destination_warehouse__isnull=True, idempotency_key__isnull=False,
                ),
                name='production_loading_is_warehouse_issue',
            ),
        ]

    def __str__(self):
        return self.number


class WarehouseDocumentLine(models.Model):
    document = models.ForeignKey(WarehouseDocument, on_delete=models.CASCADE, related_name='lines')
    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name='document_lines')
    quantity = models.DecimalField(max_digits=18, decimal_places=2)
    unit_price = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(fields=['document', 'item'], name='unique_warehouse_document_item'),
            models.CheckConstraint(condition=models.Q(quantity__gte=0), name='warehouse_document_line_quantity_nonnegative'),
            models.CheckConstraint(
                condition=models.Q(unit_price__isnull=True) | models.Q(unit_price__gte=0),
                name='warehouse_document_line_unit_price_nonnegative',
            ),
        ]

    def __str__(self):
        return f'{self.document} · {self.item}'


class WarehouseMovement(models.Model):
    TYPE_RECEIPT = 'receipt'
    TYPE_ISSUE = 'issue'
    TYPE_TRANSFER_OUT = 'transfer_out'
    TYPE_TRANSFER_IN = 'transfer_in'
    TYPE_TRANSFER_RETURN = 'transfer_return'
    TYPE_INVENTORY = 'inventory'
    TYPE_REVERSAL = 'reversal'
    TYPE_CHOICES = [
        (TYPE_RECEIPT, 'Поступление'),
        (TYPE_ISSUE, 'Внутренний расход'),
        (TYPE_TRANSFER_OUT, 'Отправка перемещения'),
        (TYPE_TRANSFER_IN, 'Получение перемещения'),
        (TYPE_TRANSFER_RETURN, 'Возврат перемещения'),
        (TYPE_INVENTORY, 'Корректировка инвентаризации'),
        (TYPE_REVERSAL, 'Отмена документа'),
    ]

    document = models.ForeignKey(WarehouseDocument, on_delete=models.PROTECT, related_name='movements')
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name='movements')
    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name='warehouse_movements')
    movement_type = models.CharField(max_length=24, choices=TYPE_CHOICES)
    quantity_delta = models.DecimalField(max_digits=18, decimal_places=2)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=2)
    total_value_delta = models.DecimalField(max_digits=20, decimal_places=2)
    created_by = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        related_name='warehouse_movements',
        null=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [
            models.CheckConstraint(condition=~models.Q(quantity_delta=0), name='warehouse_movement_quantity_nonzero'),
            models.CheckConstraint(condition=models.Q(unit_cost__gte=0), name='warehouse_movement_unit_cost_nonnegative'),
        ]

    def __str__(self):
        return f'{self.document} · {self.item}'


class ProductionOutput(models.Model):
    TARGET_CHOICES = [('canisters', 'Производство канистр'), ('caps', 'Производство крышек')]

    number = models.CharField(max_length=40, unique=True)
    target = models.CharField(max_length=20, choices=TARGET_CHOICES)
    note = models.CharField(max_length=1000, blank=True)
    idempotency_key = models.CharField(max_length=80, unique=True)
    created_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, related_name='production_outputs', null=True)
    created_at = models.DateTimeField(default=timezone.now)
    is_cancelled = models.BooleanField(default=False)
    cancelled_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, related_name='cancelled_production_outputs', null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [models.CheckConstraint(
            condition=models.Q(is_cancelled=False, cancelled_at__isnull=True) | models.Q(is_cancelled=True, cancelled_at__isnull=False),
            name='production_output_cancellation_timestamp',
        )]


class ProductionOutputLine(models.Model):
    DISPOSITION_GOOD = 'good'
    DISPOSITION_DEVIATION = 'deviation'
    DISPOSITION_REJECT = 'reject'
    DISPOSITION_CHOICES = [('good', 'Годные'), ('deviation', 'С отклонениями'), ('reject', 'Брак')]

    output = models.ForeignKey(ProductionOutput, on_delete=models.PROTECT, related_name='lines')
    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name='production_output_lines')
    disposition = models.CharField(max_length=20, choices=DISPOSITION_CHOICES)
    quantity = models.PositiveIntegerField()

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(fields=['output', 'item', 'disposition'], name='unique_production_output_item_disposition'),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name='production_output_quantity_positive'),
        ]


class ProductionMaterialUsage(models.Model):
    output = models.ForeignKey(ProductionOutput, on_delete=models.PROTECT, related_name='material_usages')
    source_movement = models.ForeignKey(WarehouseMovement, on_delete=models.PROTECT, related_name='production_usages')
    quantity = models.DecimalField(max_digits=18, decimal_places=2)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=2)
    material_cost = models.DecimalField(max_digits=20, decimal_places=2)

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(fields=['output', 'source_movement'], name='unique_output_material_source'),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name='production_usage_quantity_positive'),
            models.CheckConstraint(condition=models.Q(unit_cost__gte=0, material_cost__gte=0), name='production_usage_cost_nonnegative'),
        ]


class KnowledgeCategory(models.Model):
    name = models.CharField(max_length=120, unique=True)
    description = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class KnowledgeArticle(models.Model):
    category = models.ForeignKey(KnowledgeCategory, on_delete=models.PROTECT, related_name='articles')
    title = models.CharField(max_length=200)
    summary = models.CharField(max_length=500, blank=True)
    content = models.TextField()
    created_by = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        related_name='created_knowledge_articles',
        null=True,
        blank=True,
    )
    updated_by = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        related_name='updated_knowledge_articles',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['category__name', 'title', 'id']

    def __str__(self):
        return self.title


class SalesBuyer(models.Model):
    name = models.CharField(max_length=180)
    phone = models.CharField(max_length=50)
    address = models.CharField(max_length=300)
    tax_number = models.CharField(max_length=32, blank=True)
    comment = models.TextField(blank=True)
    balance = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    class Meta:
        ordering = ['name', 'pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(balance__gte=0), name='sales_buyer_balance_nonnegative'),
        ]


class SalesProduct(models.Model):
    BULK = 'bulk'
    PACKAGED = 'packaged'
    name = models.CharField(max_length=120, unique=True)
    kind = models.CharField(max_length=12, choices=[(BULK, 'Наливом'), (PACKAGED, 'В таре')])
    price = models.DecimalField(max_digits=14, decimal_places=2)
    is_active = models.BooleanField(default=True)
    tanks = models.ManyToManyField(ProductionContainer, related_name='sales_products', blank=True)
    tank_kind = models.CharField(max_length=32, blank=True, default='')
    oil_grade = models.ForeignKey(OilGrade, on_delete=models.PROTECT, null=True, blank=True)
    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, null=True, blank=True, related_name='sales_products')

    class Meta:
        ordering = ['name']
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name='sales_product_price_nonnegative'),
            models.CheckConstraint(condition=(
                (models.Q(kind='bulk', item__isnull=True) & ~models.Q(tank_kind=''))
                | models.Q(kind='packaged', item__isnull=False, tank_kind='', oil_grade__isnull=True)
            ), name='sales_product_source_valid'),
        ]


class SalesDeal(models.Model):
    DRAFT = 'draft'
    CONFIRMED = 'confirmed'
    SHIPPED = 'shipped'
    CANCELLED = 'cancelled'
    TERMS = [('prepaid', 'Предоплата'), ('postpaid', 'Постоплата'), ('mixed', 'Предоплата и постоплата')]

    buyer = models.ForeignKey(SalesBuyer, on_delete=models.PROTECT, related_name='deals')
    status = models.CharField(max_length=12, choices=[
        (DRAFT, 'Черновик'), (CONFIRMED, 'Согласована'), (SHIPPED, 'Отгружена'), (CANCELLED, 'Отменена'),
    ], default=DRAFT)
    comment = models.TextField(blank=True)
    terms = models.CharField(max_length=12, choices=TERMS, blank=True)
    advance_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    planned_date = models.DateField(null=True, blank=True)
    shipment_date = models.DateField(null=True, blank=True)
    shipped_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, related_name='+')
    shipped_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, related_name='+')
    cancelled_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, related_name='+')
    total = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(total__gte=0), name='sales_deal_total_nonnegative'),
            models.CheckConstraint(condition=(
                models.Q(status='shipped', shipment_date__isnull=False, shipped_at__isnull=False)
                | (~models.Q(status='shipped') & models.Q(shipment_date__isnull=True, shipped_at__isnull=True))
            ), name='sales_deal_shipment_valid'),
        ]


class SalesDealLine(models.Model):
    deal = models.ForeignKey(SalesDeal, on_delete=models.CASCADE, related_name='lines')
    product = models.ForeignKey(SalesProduct, on_delete=models.PROTECT, related_name='deal_lines')
    product_name = models.CharField(max_length=120)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    price = models.DecimalField(max_digits=14, decimal_places=2)
    total = models.DecimalField(max_digits=18, decimal_places=2)
    tank = models.ForeignKey(ProductionContainer, on_delete=models.PROTECT, null=True)
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, null=True)
    material_movement = models.OneToOneField(MaterialMovement, on_delete=models.PROTECT, null=True, related_name='+')
    warehouse_document = models.ForeignKey(WarehouseDocument, on_delete=models.PROTECT, null=True, related_name='+')

    class Meta:
        ordering = ['pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0, price__gte=0, total__gte=0), name='sales_line_values_valid'),
        ]


class SalesPayment(models.Model):
    DEPOSIT = 'deposit'
    BALANCE = 'balance'
    BALANCE_RETURN = 'balance_return'
    DIRECT = 'direct'
    REFUND = 'refund'
    buyer = models.ForeignKey(SalesBuyer, on_delete=models.PROTECT, related_name='payments')
    deal = models.ForeignKey(SalesDeal, on_delete=models.PROTECT, null=True, related_name='payments')
    kind = models.CharField(max_length=16)
    method = models.CharField(max_length=12, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    payment_date = models.DateField()
    refund_of = models.ForeignKey('self', on_delete=models.PROTECT, null=True, related_name='refunds')
    request_id = models.UUIDField(null=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, related_name='+')

    class Meta:
        ordering = ['-payment_date', '-pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='sales_payment_amount_positive'),
            models.CheckConstraint(condition=(
                models.Q(kind='deposit', deal__isnull=True)
                | models.Q(kind__in=['balance', 'balance_return', 'direct', 'refund'], deal__isnull=False)
            ), name='sales_payment_deal_valid'),
        ]
