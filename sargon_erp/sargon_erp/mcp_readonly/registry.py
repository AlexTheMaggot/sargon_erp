import argparse
from dataclasses import dataclass


SCHEMAS = {'operational': 'shenoll_mcp', 'admin': 'shenoll_mcp_admin'}
ROLES = {'operational': 'shenoll_mcp_reader', 'admin': 'shenoll_mcp_admin_reader'}


@dataclass(frozen=True)
class Dataset:
    section: str
    source: str
    columns: str
    admin_columns: str = ''
    date_column: str | None = None
    require_dates: bool = False
    admin_only: bool = False
    projections: tuple[tuple[str, str], ...] = ()

    def fields(self, profile):
        return ('id', *self.selected_columns(profile), *(name for name, _ in self.projections))

    def selected_columns(self, profile):
        return (*self.columns.split(), *(self.admin_columns.split() if profile == 'admin' else ()))

    def schema(self, profile):
        if self.admin_only or (profile == 'admin' and self.admin_columns):
            return SCHEMAS['admin']
        return SCHEMAS['operational']

    def identifier_fields(self, profile):
        return ('id', *(field for field in self.selected_columns(profile) if field.endswith('_id')))

    def date_fields(self, profile):
        columns = self.selected_columns(profile)
        return tuple(dict.fromkeys(field for field in (self.date_column, *columns)
                                   if field in columns and (field == self.date_column or field.endswith(('_at', '_date')))))


DATASETS = {
    'cities': Dataset('directories', 'api_city', 'name'),
    'suppliers': Dataset('directories', 'api_supplier', 'city_id', 'company_name'),
    'receipts': Dataset(
        'receiving', 'api_rawmaterialreceipt',
        'supplier_id input_quantity input_unit quantity_liters is_completed created_at completed_at',
        date_column='created_at',
    ),
    'receipt_batches': Dataset(
        'receiving', 'api_receiptbatch', 'receipt_id sequence_number input_quantity input_unit quantity_liters created_at',
        date_column='created_at',
    ),
    'lab_analyses': Dataset(
        'laboratory', 'api_laboratoryanalysis',
        'receipt_id batch_id density flash_point_temperature current_temperature water_percentage '
        'is_approved is_rejected created_at decided_at', date_column='created_at',
    ),
    'oil_grades': Dataset('production', 'api_oilgrade', 'name is_active'),
    'production_containers': Dataset(
        'production', 'api_productioncontainer',
        'kind number system_code capacity_liters oil_product oil_grade_id is_active created_at updated_at',
        date_column='updated_at',
        projections=(('current_volume_liters',
                      "CASE WHEN kind IN ('concentrate_reactor', 'oil_blender', 'processing_workshop', 'finishing_filter') "
                      'THEN NULL ELSE current_volume_liters END'),),
    ),
    'reconciliations': Dataset('reconciliation', 'api_containerreconciliation', 'created_at', date_column='created_at'),
    'reconciliation_revisions': Dataset(
        'reconciliation', 'api_containerreconciliationrevision', 'reconciliation_id number created_at eligible_count',
        'created_by_id', date_column='created_at',
    ),
    'container_measurements': Dataset(
        'reconciliation', 'api_containermeasurement',
        'revision_id container_id expected_liters previous_liters actual_liters previous_product actual_product',
    ),
    'material_movements': Dataset(
        'production', 'api_materialmovement',
        'movement_number movement_type status source_container_id destination_container_id oil_product oil_grade_id '
        'source_oil_batch_id destination_oil_batch_id receiver_run_id via_filter_id volume_liters moved_at created_at '
        'receipt_id receipt_batch_id compensates_id is_compensated source_volume_before source_volume_after '
        'destination_volume_before destination_volume_after', 'created_by_id', date_column='created_at', require_dates=True,
    ),
    'receiver_runs': Dataset(
        'production', 'api_receiverrun', 'reactor_id loading_id number opened_at closed_at', 'opened_by_id closed_by_id',
        date_column='opened_at',
    ),
    'chemical_mixer_discharges': Dataset(
        'production', 'api_chemicalmixerdischarge', 'mixer_id discharge_type quantity created_at', 'created_by_id',
        date_column='created_at',
    ),
    'sand_mixer_discharges': Dataset(
        'production', 'api_sandmixerdischarge', 'mixer_id quantity created_at', 'created_by_id', date_column='created_at',
    ),
    'oil_manufacturing_batches': Dataset(
        'production', 'api_oilmanufacturingbatch',
        'number equipment_id oil_grade_id status input_liters output_liters polypropylene_quantity material_document_id '
        'created_at completed_at', 'created_by_id', date_column='created_at',
    ),
    'inventory_categories': Dataset('warehouse', 'api_inventorycategory', 'name is_active'),
    'units': Dataset('warehouse', 'api_unitofmeasure', 'name symbol decimal_places is_active'),
    'inventory_items': Dataset(
        'warehouse', 'api_inventoryitem',
        'name category_id unit_id production_material production_product is_active created_at updated_at',
        'last_purchase_price', date_column='updated_at',
    ),
    'item_permanent_warehouses': Dataset(
        'warehouse', 'api_inventoryitem_permanent_warehouses', 'inventoryitem_id warehouse_id',
    ),
    'warehouses': Dataset('warehouse', 'api_warehouse', 'name is_active created_at', date_column='created_at'),
    'warehouse_balances': Dataset(
        'warehouse', 'api_warehousebalance', 'warehouse_id item_id quantity reagent_deficit updated_at', 'average_unit_cost',
        date_column='updated_at',
    ),
    'warehouse_number_sequences': Dataset(
        'warehouse', 'api_warehousedocumentsequence', 'document_type year last_number', admin_only=True,
    ),
    'warehouse_documents': Dataset(
        'warehouse', 'api_warehousedocument',
        'number document_type status document_date source_warehouse_id destination_warehouse_id supplier_id '
        'sales_operation production_target production_filter_id production_mixer_id created_at posted_at confirmed_at cancelled_at',
        'created_by_id posted_by_id confirmed_by_id', date_column='document_date',
    ),
    'warehouse_document_lines': Dataset(
        'warehouse', 'api_warehousedocumentline', 'document_id item_id quantity', 'unit_price',
    ),
    'warehouse_movements': Dataset(
        'warehouse', 'api_warehousemovement', 'document_id warehouse_id item_id movement_type quantity_delta created_at',
        'unit_cost total_value_delta created_by_id', date_column='created_at', require_dates=True,
    ),
    'production_outputs': Dataset(
        'packaging', 'api_productionoutput', 'number target created_at is_cancelled cancelled_at',
        'created_by_id cancelled_by_id', date_column='created_at',
    ),
    'production_output_lines': Dataset('packaging', 'api_productionoutputline', 'output_id item_id disposition quantity'),
    'production_material_usage': Dataset(
        'packaging', 'api_productionmaterialusage', 'output_id source_movement_id quantity', 'unit_cost material_cost',
    ),
    'knowledge_categories': Dataset('knowledge', 'api_knowledgecategory', 'name'),
    'knowledge_articles': Dataset(
        'knowledge', 'api_knowledgearticle', 'category_id title created_at updated_at',
        'created_by_id updated_by_id', date_column='updated_at',
    ),
    'sales_products': Dataset(
        'sales', 'api_salesproduct', 'name kind is_active tank_kind oil_grade_id item_id', 'price',
        projections=(('unit', "CASE kind WHEN 'bulk' THEN 'liters' WHEN 'packaged' THEN 'pieces' END"),),
    ),
    'sales_product_tanks': Dataset('sales', 'api_salesproduct_tanks', 'salesproduct_id productioncontainer_id'),
    'sales_buyers': Dataset('sales', 'api_salesbuyer', 'name balance', admin_only=True),
    'sales_deals': Dataset(
        'sales', 'api_salesdeal', 'buyer_id status terms advance_percent planned_date shipment_date shipped_at cancelled_at '
        'created_by_id shipped_by_id cancelled_by_id total revision created_at', date_column='created_at', admin_only=True,
    ),
    'sales_deal_lines': Dataset(
        'sales', 'api_salesdealline', 'deal_id product_id product_name quantity price total tank_id warehouse_id '
        'material_movement_id warehouse_document_id', admin_only=True,
    ),
    'sales_payments': Dataset(
        'sales', 'api_salespayment', 'buyer_id deal_id kind method amount payment_date refund_of_id created_at created_by_id',
        date_column='created_at', admin_only=True,
    ),
    'supplier_batch_costs': Dataset(
        'finance', 'api_supplierbatchcost', 'batch_id total_amount quantity_kg quantity_liters updated_by_id updated_at',
        date_column='updated_at', admin_only=True,
    ),
    'supplier_payments': Dataset(
        'finance', 'api_supplierpayment', 'supplier_id amount method payment_date created_by_id created_at',
        date_column='created_at', admin_only=True,
    ),
    'supplier_payment_targets': Dataset('finance', 'api_supplierpaymenttarget', 'payment_id batch_id', admin_only=True),
    'supplier_payment_allocations': Dataset(
        'finance', 'api_supplierpaymentallocation', 'payment_id cost_id amount created_at', date_column='created_at',
        admin_only=True,
    ),
    'supplier_payment_cancellations': Dataset(
        'finance', 'api_supplierpaymentcancellation', 'payment_id created_by_id created_at', date_column='created_at',
        admin_only=True,
    ),
    'users': Dataset('access', 'auth_user', 'username is_active is_staff is_superuser', admin_only=True),
    'user_profiles': Dataset('access', 'api_userprofile', 'user_id group_id interface_language', admin_only=True),
    'access_groups': Dataset('access', 'api_accessgroup', 'name start_module_id', admin_only=True),
    'modules': Dataset('access', 'api_module', 'code name default_path is_active', admin_only=True),
    'permissions': Dataset('access', 'api_permission', 'code name', admin_only=True),
    'group_module_access': Dataset('access', 'api_groupmoduleaccess', 'group_id module_id', admin_only=True),
    'group_module_permissions': Dataset(
        'access', 'api_groupmoduleaccess_permissions', 'groupmoduleaccess_id permission_id', admin_only=True,
    ),
    'django_groups': Dataset('access', 'auth_group', 'name', admin_only=True),
    'django_permissions': Dataset('access', 'auth_permission', 'name content_type_id codename', admin_only=True),
    'django_user_groups': Dataset('access', 'auth_user_groups', 'user_id group_id', admin_only=True),
    'django_user_permissions': Dataset('access', 'auth_user_user_permissions', 'user_id permission_id', admin_only=True),
    'django_group_permissions': Dataset('access', 'auth_group_permissions', 'group_id permission_id', admin_only=True),
    'django_content_types': Dataset('access', 'django_content_type', 'app_label model', admin_only=True),
    'operation_audit': Dataset(
        'audit', 'api_operationauditlog', 'action object_type result user_id created_at',
        date_column='created_at', require_dates=True, admin_only=True,
        projections=(('object_id', "CASE WHEN object_id ~ '^[0-9]{1,19}$' THEN object_id END"),),
    ),
    'login_journal': Dataset(
        'audit', 'api_loginauditlog',
        'user_id username full_name group_id group_name browser operating_system method created_at',
        date_column='created_at', require_dates=True, admin_only=True,
        projections=(('ip_address', 'host(ip_address)'),),
    ),
    'django_admin_events': Dataset(
        'audit', 'django_admin_log', 'action_time user_id content_type_id action_flag',
        date_column='action_time', require_dates=True, admin_only=True,
    ),
}
EXCLUDED_TABLES = frozenset({'django_session', 'django_migrations', 'oauth2_provider_application',
                             'oauth2_provider_grant', 'oauth2_provider_accesstoken', 'oauth2_provider_refreshtoken',
                             'oauth2_provider_idtoken', 'oauth2_provider_devicegrant'})


def available_datasets(profile):
    return {name: dataset for name, dataset in DATASETS.items() if profile == 'admin' or not dataset.admin_only}


def view_statements():
    for profile, schema in SCHEMAS.items():
        for name, dataset in available_datasets(profile).items():
            if dataset.schema(profile) != schema:
                continue
            fields = ['id', *dataset.selected_columns(profile),
                      *(f'{expression} AS {alias}' for alias, expression in dataset.projections)]
            view = f'{schema}.{name}'
            yield f'CREATE VIEW {view} WITH (security_barrier = true) AS\n    SELECT {", ".join(fields)} FROM public.{dataset.source};'
            yield f'REVOKE ALL ON {view} FROM PUBLIC;'


def views_sql():
    statements = ['BEGIN;']
    for schema in SCHEMAS.values():
        statements.extend((f'CREATE SCHEMA {schema};', f'REVOKE ALL ON SCHEMA {schema} FROM PUBLIC;'))
    statements.extend(view_statements())
    return '\n'.join([*statements, 'COMMIT;', ''])


def grant_statements(profile, *, include_schema_usage=True):
    role = ROLES[profile]
    for schema in SCHEMAS.values():
        views = [f'{schema}.{name}' for name, dataset in available_datasets(profile).items()
                 if dataset.schema(profile) == schema]
        if views:
            if include_schema_usage:
                yield f'GRANT USAGE ON SCHEMA {schema} TO {role};'
            yield f'GRANT SELECT ON {", ".join(views)} TO {role};'


def grants_sql(profile):
    return '\n'.join(['BEGIN;', *grant_statements(profile), 'COMMIT;', ''])


def main():
    parser = argparse.ArgumentParser(description='Print reviewable MCP view or privilege SQL; never connects to a database.')
    parser.add_argument('--grants', choices=ROLES)
    options = parser.parse_args()
    print(grants_sql(options.grants) if options.grants else views_sql(), end='')
