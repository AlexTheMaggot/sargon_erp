import asyncio
import base64
from contextlib import asynccontextmanager, closing
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx2
from mcp import Client, ClientSession, StdioServerParameters
from mcp.client.auth import OAuthClientProvider
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientInformationFull, OAuthClientMetadata
import psycopg2
from psycopg2 import errors, sql

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'sargon_erp'))

from sargon_erp.mcp_readonly.registry import DATASETS, EXCLUDED_TABLES, ROLES, available_datasets, grants_sql, views_sql


PORT = '55439'
DAY = {'date_from': '2026-12-17', 'date_to': '2026-12-17'}
PRIVATE_VALUE = 'synthetic-private-marker'


@asynccontextmanager
async def mcp_session(environment):
    parameters = StdioServerParameters(
        command=sys.executable, args=[str(ROOT / 'scripts/mcp_server.py')], env=environment, cwd=ROOT,
    )
    async with stdio_client(parameters) as (receiver, sender):
        async with ClientSession(receiver, sender) as session:
            initialized = await session.initialize()
            yield session, initialized


class MCPWithoutDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_handshake_tools_and_no_database_fallback(self):
        async with mcp_session({'DJANGO_DB_NAME': 'must_not_be_used', 'SHENOLL_MCP_DB_NAME': ''}) as (session, init):
            self.assertEqual(init.server_info.name, 'shenoll-erp-readonly')
            listed = await session.list_tools()
            self.assertEqual({tool.name for tool in listed.tools}, {'list_datasets', 'list_records'})
            self.assertTrue(all(tool.annotations.read_only_hint for tool in listed.tools))
            self.assertIsNone(init.capabilities.resources)
            directory = await session.call_tool('list_datasets')
            self.assertEqual(directory.structured_content['profile'], 'operational')
            names = {entry['name'] for entry in directory.structured_content['datasets']}
            self.assertTrue({'sales_products', 'warehouse_movements'} <= names)
            self.assertTrue({'operation_audit', 'users', 'sales_payments', 'supplier_payments'}.isdisjoint(names))
            result = await session.call_tool('list_records', {'dataset': 'sales_products'})
            self.assertTrue(result.is_error)
            self.assertIn('отдельное локальное подключение', result.content[0].text)
            result = await session.call_tool('delete_records', {'dataset': 'sales_products'})
            self.assertTrue(result.is_error)

    async def test_argument_validation_is_fail_closed(self):
        cases = [
            {'dataset': 'auth_user'}, {'dataset': 'operation_audit', **DAY},
            {'dataset': 'sales_products', 'sql': 'SELECT 1'}, {'dataset': 'sales_products', 'limit': 51},
            {'dataset': 'sales_products', 'limit': True}, {'dataset': 'sales_products', 'after_id': -1},
            {'dataset': 'sales_products', 'date_from': '2026-12-17', 'date_to': '2026-12-17'},
            {'dataset': 'warehouse_movements'}, {'dataset': 'warehouse_movements', 'date_from': '2026-12-17'},
            {'dataset': 'warehouse_movements', 'date_from': '2026-12-17', 'date_to': '2027-01-17'},
            {'dataset': 'warehouse_movements', 'date_from': '2026-02-30', 'date_to': '2026-02-30'},
            {'dataset': 'warehouse_movements', 'date_from': '9999-12-31', 'date_to': '9999-12-31'},
            {'dataset': 'warehouse_movements', 'date_field': 'created_at'},
            {'dataset': 'warehouse_movements', 'date_field': 'password', **DAY},
            {'dataset': 'warehouse_movements', 'ids': {'created_by_id': 1}, **DAY},
            {'dataset': 'sales_products', 'ids': {'price': 1}},
            {'dataset': 'sales_products', 'ids': {'id': True}},
            {'dataset': 'sales_products', 'ids': {'id; DROP TABLE auth_user': 1}},
        ]
        async with mcp_session({'SHENOLL_MCP_DB_NAME': ''}) as (session, _):
            for arguments in cases:
                with self.subTest(arguments=arguments):
                    result = await session.call_tool('list_records', arguments)
                    self.assertTrue(result.is_error)
                    self.assertNotIn('отдельное локальное подключение', result.content[0].text)

    async def test_admin_does_not_fall_back_to_operational_credentials(self):
        async with mcp_session({'SHENOLL_MCP_PROFILE': 'admin', 'SHENOLL_MCP_DB_NAME': 'synthetic',
                                'SHENOLL_MCP_DB_SOCKET_DIR': '/tmp', 'SHENOLL_MCP_DB_PORT': PORT,
                                'SHENOLL_MCP_ADMIN_DB_PASSWORD': '', 'SHENOLL_MCP_DB_PASSWORD': PRIVATE_VALUE}) as (session, _):
            result = await session.call_tool('list_records', {'dataset': 'users'})
            self.assertTrue(result.is_error)
            self.assertIn('отдельное локальное подключение', result.content[0].text)


class MCPPostgreSQLTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        binary_directory = os.environ.get('MCP_TEST_PG_BIN')
        if not binary_directory or not all((Path(binary_directory) / name).is_file() for name in ('initdb', 'pg_ctl')):
            raise unittest.SkipTest('Укажите MCP_TEST_PG_BIN для отдельного тестового PostgreSQL.')
        if os.getuid() == 0:
            raise unittest.SkipTest('initdb требуется запускать от непривилегированного пользователя ОС.')
        import django
        from django.conf import settings
        from django.core.management import call_command

        cls.workspace = Path(cls.enterClassContext(TemporaryDirectory(prefix='shenoll-mcp-pg-', dir='/tmp')))
        cluster = cls.workspace / 'db'
        binaries = Path(binary_directory).resolve()
        cls.passwords = {role: secrets.token_hex(24) for role in ('fixture_superuser', 'fixture_owner', *ROLES.values())}
        password_file = cls.workspace / 'init-password'
        password_file.write_text(cls.passwords['fixture_superuser'] + '\n')
        subprocess.run(
            [binaries / 'initdb', '-D', cluster, '-U', 'fixture_superuser', '--auth=scram-sha-256',
             '--encoding=UTF8', '--no-locale', f'--pwfile={password_file}'], check=True, capture_output=True,
        )
        password_file.unlink()
        stop_command = [binaries / 'pg_ctl', '-D', cluster, '-m', 'fast', '-w', 'stop']
        subprocess.run(
            [binaries / 'pg_ctl', '-D', cluster, '-l', cls.workspace / 'postgres.log', '-w', 'start',
             '-o', f"-c listen_addresses='' -c unix_socket_directories={cls.workspace} -p {PORT}"],
            check=True, capture_output=True,
        )
        cls.addClassCleanup(subprocess.run, stop_command, check=True, capture_output=True)
        with closing(cls.connect('fixture_superuser')) as connection:
            connection.autocommit = True
            with connection.cursor() as cursor:
                for role in ('fixture_owner', *ROLES.values()):
                    cursor.execute(sql.SQL('CREATE ROLE {} LOGIN NOINHERIT PASSWORD %s').format(sql.Identifier(role)),
                                   (cls.passwords[role],))
                cursor.execute('CREATE DATABASE shenoll_mcp_fixture OWNER fixture_owner')
        cls.database = 'shenoll_mcp_fixture'
        with closing(cls.connect('fixture_superuser')) as connection:
            with connection, connection.cursor() as cursor:
                cursor.execute('ALTER SCHEMA public OWNER TO fixture_owner')
        settings.configure(
            SECRET_KEY=secrets.token_hex(32), USE_TZ=True, TIME_ZONE='Asia/Samarkand',
            INSTALLED_APPS=['django.contrib.contenttypes', 'django.contrib.auth', 'django.contrib.admin',
                            'django.contrib.sessions', 'oauth2_provider', 'api'],
            DATABASES={'default': {
                'ENGINE': 'django.db.backends.postgresql', 'NAME': cls.database, 'HOST': str(cls.workspace),
                'PORT': PORT, 'USER': 'fixture_owner', 'PASSWORD': cls.passwords['fixture_owner'],
                'OPTIONS': {'require_auth': 'scram-sha-256'},
            }},
        )
        django.setup()
        call_command('migrate', interactive=False, verbosity=0)
        cls.seed_records()
        with closing(cls.connect('fixture_owner')) as connection:
            with connection, connection.cursor() as cursor:
                cursor.execute('REVOKE CREATE, TEMP ON DATABASE shenoll_mcp_fixture FROM PUBLIC')
                cursor.execute('REVOKE CREATE ON SCHEMA public FROM PUBLIC')
            with connection, connection.cursor() as cursor:
                cursor.execute(views_sql())
                for profile in ROLES:
                    cursor.execute(grants_sql(profile))

    @classmethod
    def connect(cls, role):
        return psycopg2.connect(dbname=getattr(cls, 'database', 'postgres'), host=str(cls.workspace), port=PORT,
                                user=role, password=cls.passwords[role], require_auth='scram-sha-256')

    @classmethod
    def seed_records(cls):
        from django.contrib.auth import get_user_model

        from api import models
        from oauth2_provider.models import get_application_model

        user = get_user_model().objects.create(username='synthetic_operator', password=PRIVATE_VALUE, email=PRIVATE_VALUE)
        cls.oauth_password = secrets.token_urlsafe(32)
        cls.oauth_secret = secrets.token_urlsafe(32)
        cls.oauth_client_id = 'synthetic_chatgpt'
        cls.oauth_redirect = 'http://127.0.0.1:7777/callback'
        cls.oauth_admin = get_user_model().objects.create_user(username='synthetic_oauth_admin', password=cls.oauth_password,
                                                              is_superuser=True, is_staff=True).pk
        cls.oauth_reader = get_user_model().objects.create_user(username='synthetic_oauth_reader', password=cls.oauth_password,
                                                               is_superuser=True, is_staff=True).pk
        get_application_model().objects.create(name='Synthetic ChatGPT', client_id=cls.oauth_client_id,
                                               client_secret=cls.oauth_secret, client_type='confidential',
                                               authorization_grant_type='authorization-code', redirect_uris=cls.oauth_redirect)
        models.OperationAuditLog.objects.create(
            action='synthetic_created', object_type='sales_product', object_id='1', user=user,
            changes={'nested': [{'credentials': {'password': PRIVATE_VALUE}}]},
        )
        models.OperationAuditLog.objects.filter(action='synthetic_created').update(
            created_at=datetime(2026, 12, 16, 19, tzinfo=timezone.utc),
        )
        login = models.LoginAuditLog.objects.create(
            user_id=user.pk, username=user.username, full_name='Синтетический сотрудник',
            ip_address='192.0.2.15', browser='Chrome', operating_system='Linux', method='erp',
        )
        models.LoginAuditLog.objects.filter(pk=login.pk).update(created_at=datetime(2026, 12, 16, 19, tzinfo=timezone.utc))
        for number in range(3):
            models.SalesProduct.objects.create(name=f'Синтетическое масло {number}', kind='bulk', price='1234.56',
                                               tank_kind='finished_diesel_tank')
        buyer = models.SalesBuyer.objects.create(name='Синтетический покупатель', phone=PRIVATE_VALUE, address=PRIVATE_VALUE,
                                                tax_number=PRIVATE_VALUE, comment=PRIVATE_VALUE, balance='100.00')
        deal = models.SalesDeal.objects.create(buyer=buyer, status='shipped', shipment_date='2026-12-17',
                                               shipped_at=datetime(2026, 12, 18, 9, tzinfo=timezone.utc), total='100.00')
        models.SalesDeal.objects.filter(pk=deal.pk).update(created_at=datetime(2026, 12, 15, 9, tzinfo=timezone.utc))
        for payment_date in ('2026-12-16', '2026-12-17', '2026-12-18'):
            payment = models.SalesPayment.objects.create(buyer=buyer, deal=deal, kind='direct', method='cash',
                                                        amount='25.00', payment_date=payment_date)
            models.SalesPayment.objects.filter(pk=payment.pk).update(created_at=datetime(2026, 12, 19, 9, tzinfo=timezone.utc))
        knowledge_category = models.KnowledgeCategory.objects.create(name='Синтетическая категория базы знаний')
        models.KnowledgeArticle.objects.create(category=knowledge_category, title='Синтетическая статья',
                                               summary=PRIVATE_VALUE, content=PRIVATE_VALUE)
        warehouse = models.Warehouse.objects.create(name='Синтетический склад', description=PRIVATE_VALUE)
        category = models.InventoryCategory.objects.create(name='Синтетическая категория')
        unit = models.UnitOfMeasure.objects.create(name='Синтетический килограмм', symbol='test-kg')
        item = models.InventoryItem.objects.create(name='Синтетический бентонит', category=category, unit=unit)
        document = models.WarehouseDocument.objects.create(
            number='TEST-1', document_type='receipt', destination_warehouse=warehouse, purpose=PRIVATE_VALUE,
        )
        for timestamp in ('2026-12-16T18:59:59+00:00', '2026-12-16T19:00:00+00:00',
                          '2026-12-17T18:59:59+00:00', '2026-12-17T19:00:00+00:00'):
            movement = models.WarehouseMovement.objects.create(
                document=document, warehouse=warehouse, item=item, movement_type='receipt',
                quantity_delta='1.25', unit_cost='7.00', total_value_delta='8.75', created_by=user,
            )
            models.WarehouseMovement.objects.filter(pk=movement.pk).update(created_at=datetime.fromisoformat(timestamp))

    def environment(self, profile='operational'):
        password_variable = 'SHENOLL_MCP_ADMIN_DB_PASSWORD' if profile == 'admin' else 'SHENOLL_MCP_DB_PASSWORD'
        return {'SHENOLL_MCP_PROFILE': profile, 'SHENOLL_MCP_DB_SOCKET_DIR': str(self.workspace),
                'SHENOLL_MCP_DB_NAME': self.database, 'SHENOLL_MCP_DB_PORT': PORT,
                password_variable: self.passwords[ROLES[profile]]}

    def test_coverage_matches_django_model_registry(self):
        from django.apps import apps

        sources = {entry.source for entry in DATASETS.values()}
        model_tables = {model._meta.db_table for model in apps.get_models(include_auto_created=True)}
        self.assertEqual(len(sources), len(DATASETS))
        self.assertEqual(sources, model_tables - EXCLUDED_TABLES)

    def owner_query(self, statement, params=None):
        with closing(self.connect('fixture_owner')) as owner:
            with owner, owner.cursor() as cursor:
                cursor.execute(statement, params)
                return cursor.fetchall() if cursor.description else None

    def test_deploy_command_refreshes_views_and_skips_when_disabled(self):
        from django.core.management import call_command
        from io import StringIO

        original = self.owner_query("SELECT 'shenoll_mcp.sales_products'::regclass::oid")
        with patch.dict(os.environ, {'SHENOLL_MCP_HTTP_ENABLED': '0'}):
            call_command('migrate_with_mcp', verbosity=0, stdout=StringIO())
        self.assertEqual(self.owner_query("SELECT 'shenoll_mcp.sales_products'::regclass::oid"), original)
        self.owner_query('CREATE VIEW shenoll_mcp.obsolete_product WITH (security_barrier=true) AS SELECT id FROM public.api_salesproduct')
        self.owner_query('GRANT SELECT ON shenoll_mcp.obsolete_product TO shenoll_mcp_reader, shenoll_mcp_admin_reader')
        with patch.dict(os.environ, {'SHENOLL_MCP_HTTP_ENABLED': '1'}):
            call_command('migrate_with_mcp', verbosity=0, stdout=StringIO())
        self.assertEqual(self.owner_query("SELECT to_regclass('shenoll_mcp.obsolete_product')"), [(None,)])
        self.assertNotEqual(self.owner_query("SELECT 'shenoll_mcp.sales_products'::regclass::oid"), original)
        self.assertEqual(self.owner_query("SELECT has_table_privilege('shenoll_mcp_reader','shenoll_mcp.sales_products','SELECT')"), [(True,)])

    def test_deploy_sync_handles_changed_columns_and_new_admin_view(self):
        from django.db import connection
        from sargon_erp.mcp_readonly.deploy import migrate_with_mcp

        def alter_products():
            with connection.cursor() as cursor:
                cursor.execute('ALTER TABLE public.api_salesproduct ALTER COLUMN name TYPE text')
                cursor.execute('ALTER TABLE public.api_salesproduct ADD COLUMN sync_test_value integer DEFAULT 7')

        def restore_products():
            with connection.cursor() as cursor:
                cursor.execute('ALTER TABLE public.api_salesproduct DROP COLUMN IF EXISTS sync_test_value')
                cursor.execute('ALTER TABLE public.api_salesproduct ALTER COLUMN name TYPE varchar(120)')

        product = DATASETS['sales_products']
        try:
            with patch.dict(DATASETS, {'sales_products': replace(product, columns=product.columns + ' sync_test_value'),
                                       'sync_test_admin': replace(product, columns='name', admin_only=True)}):
                self.assertEqual(set(migrate_with_mcp(alter_products)), set(ROLES))
                with closing(self.connect(ROLES['operational'])) as reader, reader.cursor() as cursor:
                    cursor.execute('SELECT sync_test_value FROM shenoll_mcp.sales_products LIMIT 1')
                    self.assertEqual(cursor.fetchone(), (7,))
                    with self.assertRaises(errors.UndefinedColumn):
                        cursor.execute('SELECT price FROM shenoll_mcp.sales_products LIMIT 0')
                with closing(self.connect(ROLES['admin'])) as reader, reader.cursor() as cursor:
                    cursor.execute('SELECT name FROM shenoll_mcp_admin.sync_test_admin LIMIT 1')
                    self.assertTrue(cursor.fetchone()[0].startswith('Синтетическое масло'))
                self.assertEqual(self.owner_query("SELECT has_table_privilege('shenoll_mcp_reader','shenoll_mcp_admin.sync_test_admin','SELECT')"), [(False,)])
        finally:
            migrate_with_mcp(restore_products)
        self.assertEqual(self.owner_query("SELECT to_regclass('shenoll_mcp_admin.sync_test_admin')"), [(None,)])

    def test_deploy_command_applies_real_pending_schema_migration(self):
        from django.core.management import call_command
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        from django.test import override_settings
        from io import StringIO
        import api.migrations
        from sargon_erp.mcp_readonly.deploy import migrate_with_mcp

        previous, = MigrationExecutor(connection).loader.graph.leaf_nodes('api')
        migration_name = '9999_mcp_sync_fixture'
        with TemporaryDirectory(prefix='mcp-migration-') as directory:
            package = Path(directory) / 'mcp_deploy_fixture_migrations'
            shutil.copytree(Path(api.migrations.__file__).parent, package, ignore=shutil.ignore_patterns('__pycache__'))
            migration_file = package / f'{migration_name}.py'
            migration_file.write_text(f'''from django.db import migrations

class Migration(migrations.Migration):
    dependencies = [{previous!r}]
    operations = [migrations.RunSQL(
        "ALTER TABLE public.api_salesproduct ALTER COLUMN name TYPE text",
        "ALTER TABLE public.api_salesproduct ALTER COLUMN name TYPE varchar(120)",
    )]
''')
            with patch.object(sys, 'path', [directory, *sys.path]), override_settings(MIGRATION_MODULES={'api': package.name}), patch.dict(os.environ, {'SHENOLL_MCP_HTTP_ENABLED': '1'}):
                try:
                    call_command('migrate_with_mcp', verbosity=0, stdout=StringIO())
                    self.assertEqual(self.owner_query("SELECT data_type FROM information_schema.columns WHERE table_schema='shenoll_mcp' AND table_name='sales_products' AND column_name='name'"), [('text',)])
                    self.assertIn(('api', migration_name), MigrationExecutor(connection).loader.applied_migrations)
                finally:
                    if ('api', migration_name) in MigrationExecutor(connection).loader.applied_migrations:
                        migrate_with_mcp(lambda: call_command('migrate', *previous, interactive=False, verbosity=0, stdout=StringIO()))
                    for module_name in tuple(sys.modules):
                        if module_name == package.name or module_name.startswith(package.name + '.'):
                            sys.modules.pop(module_name)
        self.assertEqual(self.owner_query("SELECT data_type FROM information_schema.columns WHERE table_schema='shenoll_mcp' AND table_name='sales_products' AND column_name='name'"), [('character varying',)])

    def test_deploy_sync_rolls_back_on_migration_or_view_error(self):
        from django.db import connection, ProgrammingError
        from sargon_erp.mcp_readonly.deploy import migrate_with_mcp

        original = self.owner_query("SELECT 'shenoll_mcp.sales_products'::regclass::oid")

        def failing_migration():
            with connection.cursor() as cursor:
                cursor.execute('ALTER TABLE public.api_salesproduct ADD COLUMN rollback_test integer')
            raise RuntimeError('synthetic migration failure')

        with self.assertRaises(RuntimeError):
            migrate_with_mcp(failing_migration)
        self.assertEqual(self.owner_query("SELECT 'shenoll_mcp.sales_products'::regclass::oid"), original)
        self.assertEqual(self.owner_query("SELECT count(*) FROM information_schema.columns WHERE table_name='api_salesproduct' AND column_name='rollback_test'"), [(0,)])
        product = DATASETS['sales_products']
        with patch.dict(DATASETS, {'sales_products': replace(product, columns=product.columns + ' nonexistent_column')}):
            with self.assertRaises(ProgrammingError):
                migrate_with_mcp(lambda: None)
        self.assertEqual(self.owner_query("SELECT 'shenoll_mcp.sales_products'::regclass::oid"), original)
        self.assertEqual(self.owner_query("SELECT has_table_privilege('shenoll_mcp_reader','shenoll_mcp.sales_products','SELECT')"), [(True,)])

    def test_deploy_sync_does_not_restore_disabled_admin_profile(self):
        from sargon_erp.mcp_readonly.deploy import migrate_with_mcp

        self.owner_query('REVOKE USAGE ON SCHEMA shenoll_mcp_admin FROM shenoll_mcp_admin_reader')
        try:
            self.assertEqual(migrate_with_mcp(lambda: None), ['operational'])
            self.assertEqual(self.owner_query("SELECT has_table_privilege('shenoll_mcp_admin_reader','shenoll_mcp_admin.users','SELECT')"), [(False,)])
            self.assertEqual(self.owner_query("SELECT has_table_privilege('shenoll_mcp_reader','shenoll_mcp.sales_products','SELECT')"), [(True,)])
        finally:
            self.owner_query(grants_sql('admin'))

    def test_deploy_sync_rejects_partially_revoked_view_grants(self):
        from django.core.management import CommandError
        from sargon_erp.mcp_readonly.deploy import migrate_with_mcp

        self.owner_query('REVOKE SELECT ON shenoll_mcp_admin.users FROM shenoll_mcp_admin_reader')
        try:
            with self.assertRaises(CommandError):
                migrate_with_mcp(lambda: self.fail('Migration must not begin'))
            self.assertEqual(self.owner_query("SELECT has_table_privilege('shenoll_mcp_admin_reader','shenoll_mcp_admin.users','SELECT')"), [(False,)])
        finally:
            self.owner_query('GRANT SELECT ON shenoll_mcp_admin.users TO shenoll_mcp_admin_reader')

    def test_deploy_sync_rolls_back_if_migration_changes_profile_access(self):
        from django.core.management import CommandError
        from django.db import connection
        from sargon_erp.mcp_readonly.deploy import migrate_with_mcp

        def revoke_schema():
            with connection.cursor() as cursor:
                cursor.execute('REVOKE USAGE ON SCHEMA shenoll_mcp_admin FROM shenoll_mcp_admin_reader')

        with self.assertRaises(CommandError):
            migrate_with_mcp(revoke_schema)
        self.assertEqual(self.owner_query("SELECT has_schema_privilege('shenoll_mcp_admin_reader','shenoll_mcp_admin','USAGE')"), [(True,)])
        self.assertEqual(self.owner_query("SELECT has_table_privilege('shenoll_mcp_admin_reader','shenoll_mcp_admin.users','SELECT')"), [(True,)])

    def test_deploy_sync_rejects_unmanaged_schema_objects(self):
        from django.core.management import CommandError
        from sargon_erp.mcp_readonly.deploy import migrate_with_mcp

        self.owner_query('CREATE TABLE shenoll_mcp.unmanaged_test (id integer)')
        try:
            with self.assertRaises(CommandError):
                migrate_with_mcp(lambda: self.fail('Migration must not begin'))
            self.assertEqual(self.owner_query("SELECT to_regclass('shenoll_mcp.unmanaged_test')::text"), [('shenoll_mcp.unmanaged_test',)])
        finally:
            self.owner_query('DROP TABLE shenoll_mcp.unmanaged_test')

    async def test_every_view_through_mcp(self):
        for profile in ROLES:
            async with mcp_session(self.environment(profile)) as (session, _):
                directory = (await session.call_tool('list_datasets')).structured_content['datasets']
                self.assertEqual({entry['name'] for entry in directory}, set(available_datasets(profile)))
                for entry in directory:
                    arguments = {'dataset': entry['name'], 'limit': 1}
                    if entry['requires_date_range']:
                        arguments.update(DAY)
                    result = await session.call_tool('list_records', arguments)
                    self.assertFalse(result.is_error, (profile, entry['name'], result.content))
                    for item in result.structured_content['items']:
                        self.assertEqual(set(item), set(entry['fields']))
                    self.assertNotIn(PRIVATE_VALUE, result.model_dump_json())

    async def test_catalog_pagination_and_warehouse_date_boundaries(self):
        async with mcp_session(self.environment()) as (session, _):
            first = await session.call_tool('list_records', {'dataset': 'sales_products', 'limit': 2})
            self.assertFalse(first.is_error, first.content)
            items = first.structured_content['items']
            self.assertEqual(len(items), 2)
            self.assertEqual(items[0]['unit'], 'liters')
            self.assertNotIn('price', items[0])
            second = await session.call_tool('list_records', {'dataset': 'sales_products', 'limit': 2,
                                                              'after_id': first.structured_content['next_after_id']})
            self.assertFalse(second.is_error, second.content)
            self.assertEqual(len(second.structured_content['items']), 1)
            self.assertGreater(second.structured_content['items'][0]['id'], items[-1]['id'])
            self.assertIsNone(second.structured_content['next_after_id'])
            result = await session.call_tool('list_records', {'dataset': 'warehouse_movements', **DAY})
            self.assertFalse(result.is_error, result.content)
            movements = result.structured_content['items']
            self.assertEqual([row['created_at'] for row in movements], ['2026-12-16T19:00:00+00:00', '2026-12-17T18:59:59+00:00'])
            self.assertEqual(movements[0]['quantity_delta'], '1.25')
            self.assertNotIn('created_by_id', movements[0])
            self.assertNotIn('unit_cost', movements[0])

    async def test_admin_reads_finance_and_metadata_not_secrets(self):
        async with mcp_session(self.environment('admin')) as (session, _):
            for name, field, value in [('sales_products', 'price', '1234.56'), ('sales_buyers', 'balance', '100.00'),
                                       ('users', 'username', 'synthetic_operator'),
                                       ('operation_audit', 'action', 'synthetic_created')]:
                result = await session.call_tool('list_records', {'dataset': name, **(DAY if name == 'operation_audit' else {})})
                self.assertFalse(result.is_error, result.content)
                self.assertIn(value, [row[field] for row in result.structured_content['items']])
                self.assertNotIn(PRIVATE_VALUE, result.model_dump_json())

    async def test_login_journal_is_admin_only(self):
        for profile in ('operational', 'admin'):
            async with mcp_session(self.environment(profile)) as (session, _):
                directory = await session.call_tool('list_datasets')
                names = {entry['name'] for entry in directory.structured_content['datasets']}
                self.assertEqual('login_journal' in names, profile == 'admin')
                result = await session.call_tool('list_records', {'dataset': 'login_journal', **DAY})
                self.assertEqual(result.is_error, profile == 'operational')
                if profile == 'admin':
                    entry = result.structured_content['items'][0]
                    self.assertEqual((entry['username'], entry['full_name'], entry['ip_address'], entry['method']),
                                     ('synthetic_operator', 'Синтетический сотрудник', '192.0.2.15', 'erp'))
                    self.assertNotIn(PRIVATE_VALUE, result.model_dump_json())
                    denied = await session.call_tool('list_records', {'dataset': 'login_journal'})
                    self.assertTrue(denied.is_error)

    async def test_filter_by_related_ids_and_business_dates(self):
        async with mcp_session(self.environment('admin')) as (session, _):
            directory = await session.call_tool('list_datasets')
            datasets = {entry['name']: entry for entry in directory.structured_content['datasets']}
            self.assertIn('shipment_date', datasets['sales_deals']['date_fields'])
            self.assertIn('payment_date', datasets['sales_payments']['date_fields'])
            self.assertIn('deal_id', datasets['sales_payments']['identifier_fields'])
            deals = await session.call_tool('list_records', {'dataset': 'sales_deals', 'date_field': 'shipment_date', **DAY})
            self.assertFalse(deals.is_error, deals.content)
            self.assertEqual(len(deals.structured_content['items']), 1)
            deal_id = deals.structured_content['items'][0]['id']
            payments = await session.call_tool('list_records', {'dataset': 'sales_payments', 'date_field': 'payment_date',
                                                                'ids': {'deal_id': deal_id}, **DAY})
            self.assertFalse(payments.is_error, payments.content)
            self.assertEqual([row['payment_date'] for row in payments.structured_content['items']], ['2026-12-17'])
            for filters in ({'ids': {'deal_id': deal_id + 1}, 'date_field': 'payment_date'}, {}):
                result = await session.call_tool('list_records', {'dataset': 'sales_payments', **filters, **DAY})
                self.assertFalse(result.is_error, result.content)
                self.assertEqual(result.structured_content['items'], [])

    def test_postgresql_denies_writes_and_unlisted_reads(self):
        for role in ROLES.values():
            with closing(self.connect(role)) as connection:
                for statement in (
                    'DELETE FROM shenoll_mcp.sales_products', "UPDATE shenoll_mcp.sales_products SET name = 'x'",
                    "INSERT INTO shenoll_mcp.sales_products (name) VALUES ('x')", 'SELECT * FROM public.api_salesproduct',
                    'SELECT password FROM public.auth_user', 'SELECT changes FROM public.api_operationauditlog',
                    'SELECT * FROM public.django_session', 'SELECT * FROM public.oauth2_provider_accesstoken',
                    'SELECT * FROM public.oauth2_provider_refreshtoken', 'CREATE TABLE public.forbidden (id integer)',
                ):
                    with self.subTest(role=role, statement=statement):
                        with self.assertRaises(errors.InsufficientPrivilege), connection, connection.cursor() as cursor:
                            cursor.execute(statement)
        with (closing(self.connect(ROLES['operational'])) as connection, self.assertRaises(errors.InsufficientPrivilege),
              connection, connection.cursor() as cursor):
            cursor.execute('SELECT * FROM shenoll_mcp_admin.users')

    async def test_mcp_rejects_overscoped_role(self):
        with closing(self.connect('fixture_owner')) as owner:
            with owner, owner.cursor() as cursor:
                cursor.execute('GRANT SELECT (password) ON public.auth_user TO shenoll_mcp_reader')
            try:
                async with mcp_session(self.environment()) as (session, _):
                    result = await session.call_tool('list_records', {'dataset': 'sales_products'})
                    self.assertTrue(result.is_error)
                    self.assertIn('за пределами разрешённых представлений', result.content[0].text)
            finally:
                with owner, owner.cursor() as cursor:
                    cursor.execute('REVOKE SELECT (password) ON public.auth_user FROM shenoll_mcp_reader')

    async def test_connection_failure_does_not_expose_credentials(self):
        environment = {**self.environment('admin'), 'SHENOLL_MCP_ADMIN_DB_PASSWORD': PRIVATE_VALUE}
        async with mcp_session(environment) as (session, _):
            result = await session.call_tool('list_records', {'dataset': 'users'})
            self.assertTrue(result.is_error)
            self.assertIn('Не удалось прочитать данные', result.content[0].text)
            for secret in (PRIVATE_VALUE, str(self.workspace), self.database, ROLES['admin']):
                self.assertNotIn(secret, result.model_dump_json())

    @asynccontextmanager
    async def erp_http(self, *, mode='asgi', enabled=True, oauth=False, **overrides):
        if any(importlib.util.find_spec(package) is None for package in ('daphne', 'channels', 'environ', 'gunicorn')):
            self.skipTest('Для проверки ERP по HTTP установите requirements.txt.')
        with TemporaryDirectory(prefix='erp-', dir=self.workspace) as directory:
            source = Path(directory) / 'sargon_erp'
            shutil.copytree(ROOT / 'sargon_erp', source,
                            ignore=shutil.ignore_patterns('.env*', '__pycache__', 'media', 'staticfiles'))
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                port = listener.getsockname()[1]
            address = f'127.0.0.1:{port}'
            url = f'http://{address}'
            tokens = {profile: secrets.token_urlsafe(32) for profile in ROLES}
            environment = {
                'PATH': os.defpath, 'HOME': directory, 'PYTHONUNBUFFERED': '1',
                'DJANGO_SECRET_KEY': secrets.token_hex(32), 'DJANGO_DEBUG': '0',
                'DJANGO_ALLOWED_HOSTS': '127.0.0.1,example.test', 'DJANGO_DB_NAME': self.database,
                'DJANGO_DB_USER': 'fixture_owner', 'DJANGO_DB_PASSWORD': self.passwords['fixture_owner'],
                'DJANGO_DB_HOST': str(self.workspace), 'DJANGO_DB_PORT': PORT,
                'SHENOLL_MCP_HTTP_HOSTS': f'{address} example.test:{port}', 'SHENOLL_MCP_HTTP_ORIGINS': url,
                'SHENOLL_MCP_HTTP_OPERATIONAL_SHA256': sha256(tokens['operational'].encode()).hexdigest(),
                'SHENOLL_MCP_HTTP_ADMIN_SHA256': sha256(tokens['admin'].encode()).hexdigest(),
                **self.environment(), **self.environment('admin'),
            }
            if enabled:
                environment['SHENOLL_MCP_HTTP_ENABLED'] = '1'
            if oauth:
                environment.update({'SHENOLL_MCP_OAUTH_ENABLED': '1', 'SHENOLL_MCP_OAUTH_ISSUER': url,
                                    'SHENOLL_MCP_OAUTH_CLIENT_ID': self.oauth_client_id,
                                    'SHENOLL_MCP_OAUTH_REDIRECT_URI': self.oauth_redirect,
                                    'SHENOLL_MCP_OAUTH_USER_IDS': f'{self.oauth_admin} {self.oauth_reader}',
                                    'SHENOLL_MCP_OAUTH_ADMIN_USER_IDS': str(self.oauth_admin)})
            environment.update(overrides)
            if mode == 'asgi':
                command = [sys.executable, 'manage.py', 'runserver', address, '--noreload']
            else:
                command = [sys.executable, '-m', 'gunicorn', '--bind', address, '--workers', '1',
                           'sargon_erp.wsgi:application']
            with (Path(directory) / 'erp.log').open('w+b') as log:
                process = subprocess.Popen(command, cwd=source, env=environment, stdout=log, stderr=log)
                try:
                    async with httpx2.AsyncClient(trust_env=False, timeout=1) as ready:
                        deadline = time.monotonic() + 20
                        while process.poll() is None and time.monotonic() < deadline:
                            try:
                                if (await ready.get(f'{url}/api/auth/login-options/')).status_code == 200:
                                    break
                            except httpx2.TransportError:
                                pass
                            await asyncio.sleep(0.1)
                        else:
                            log.seek(0)
                            self.fail(f'Не запустилась тестовая ERP ({mode}): {log.read().decode(errors="replace")}')
                    yield url, tokens
                finally:
                    process.terminate()
                    try:
                        await asyncio.to_thread(process.wait, timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        await asyncio.to_thread(process.wait)
                    log.seek(0)
                    output = log.read()
                    self.assertTrue(all(token.encode() not in output for token in tokens.values()))

    async def test_erp_http_disabled_and_malformed_configuration(self):
        for overrides in ({'enabled': False}, {'SHENOLL_MCP_HTTP_HOSTS': '*'}, {'SHENOLL_MCP_HTTP_ADMIN_SHA256': 'invalid'}):
            with self.subTest(overrides=overrides):
                async with self.erp_http(**overrides) as (url, tokens), httpx2.AsyncClient(trust_env=False) as client:
                    result = await client.post(f'{url}/mcp', headers={'Authorization': f'Bearer {tokens["admin"]}'}, json={})
                    self.assertEqual(result.status_code, 404)
                    self.assertNotIn('list_records', result.text)

    async def test_http_auth_host_origin_and_request_limits(self):
        async with self.erp_http() as (url, tokens):
            authorization = {'Authorization': f'Bearer {tokens["operational"]}'}
            query = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}
            async with httpx2.AsyncClient(trust_env=False) as client:
                for extra, code in (
                    ({}, 401), ({'Authorization': f'Bearer {secrets.token_urlsafe(32)}'}, 401),
                    ({'Cookie': f'sessionid={tokens["operational"]}'}, 401),
                    ({**authorization, 'Origin': 'http://evil.invalid'}, 403),
                    ({**authorization, 'Host': 'example.test'}, 403),
                    ({**authorization, 'Host': url.replace('http://127.0.0.1:', 'example.test:'),
                      'X-Forwarded-Proto': 'https'}, 403),
                ):
                    with self.subTest(code=code, header_names=list(extra)):
                        result = await client.post(f'{url}/mcp', headers=extra, json=query)
                        self.assertEqual(result.status_code, code)
                        self.assertNotIn('list_datasets', result.text)
                        self.assertNotIn('access-control-allow-origin', result.headers)
                        self.assertEqual(result.headers['Cache-Control'], 'no-store')
                result = await client.get(f'{url}/mcp', headers=authorization)
                self.assertEqual(result.status_code, 405)
                result = await client.post(f'{url}/mcp', headers=authorization, json={'large': 'x' * 33000})
                self.assertEqual(result.status_code, 413)

    async def test_http_without_mcp_database_configuration_has_no_fallback(self):
        async with self.erp_http(SHENOLL_MCP_DB_NAME='') as (url, tokens):
            header = {'Authorization': f'Bearer {tokens["operational"]}'}
            async with httpx2.AsyncClient(trust_env=False) as client:
                result = await client.post(f'{url}/mcp', headers=header, json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})
                self.assertEqual(result.status_code, 503)

    async def test_revoked_admin_key_is_denied_without_disabling_operational_key(self):
        async with self.erp_http(SHENOLL_MCP_HTTP_ADMIN_SHA256='') as (url, tokens):
            async with httpx2.AsyncClient(trust_env=False) as client:
                for profile, expected in [('admin', 401), ('operational', 200)]:
                    headers = {'Authorization': f'Bearer {tokens[profile]}', 'Accept': 'application/json'}
                    request = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}
                    result = await client.post(f'{url}/mcp', headers=headers, json=request)
                    self.assertEqual(result.status_code, expected)

    async def test_sdk_streamable_http_on_daphne_and_gunicorn(self):
        for mode in ('asgi', 'wsgi'):
            with self.subTest(mode=mode):
                async with self.erp_http(mode=mode) as (url, tokens):
                    for profile, token in tokens.items():
                        headers = {'Authorization': f'Bearer {token}', 'X-MCP-Profile': 'admin', 'Origin': url}
                        async with httpx2.AsyncClient(headers=headers, trust_env=False) as http_client:
                            async with streamable_http_client(f'{url}/mcp', http_client=http_client) as (receiver, sender):
                                async with ClientSession(receiver, sender) as session:
                                    initialized = await session.initialize()
                                    self.assertEqual(initialized.server_info.name, 'shenoll-erp-readonly')
                                    tools = await session.list_tools()
                                    self.assertEqual({item.name for item in tools.tools}, {'list_datasets', 'list_records'})
                                    await self.check_http_profile(session, profile, token)

    async def check_http_profile(self, session, profile, token):
        directory = await session.call_tool('list_datasets')
        self.assertEqual(directory.structured_content['profile'], profile)
        self.assertEqual(len(directory.structured_content['datasets']), len(available_datasets(profile)))
        result = await session.call_tool('list_records', {'dataset': 'sales_products', 'limit': 1})
        self.assertIn('Синтетическое масло', result.structured_content['items'][0]['name'])
        self.assertEqual('price' in result.structured_content['items'][0], profile == 'admin')
        audit = await session.call_tool('list_records', {'dataset': 'operation_audit', **DAY})
        self.assertEqual(audit.is_error, profile == 'operational')
        if profile == 'admin':
            self.assertEqual(audit.structured_content['items'][0]['action'], 'synthetic_created')
        serialized = audit.model_dump_json()
        for forbidden in (PRIVATE_VALUE, 'changes', token):
            self.assertNotIn(forbidden, serialized)
        for arguments in ({'dataset': 'sales_products', 'profile': 'admin'}, {'dataset': 'auth_user'}):
            denied = await session.call_tool('list_records', arguments)
            self.assertTrue(denied.is_error)

    async def test_sdk_modern_http(self):
        async with self.erp_http() as (url, tokens):
            async with httpx2.AsyncClient(headers={'Authorization': f'Bearer {tokens["operational"]}'},
                                           trust_env=False) as http_client:
                async with Client(streamable_http_client(f'{url}/mcp', http_client=http_client), mode='2026-07-28') as client:
                    tools = await client.list_tools()
                    self.assertEqual({item.name for item in tools.tools}, {'list_datasets', 'list_records'})
                    await self.check_http_profile(client, 'operational', tokens['operational'])

    async def oauth_code(self, browser, url, *, scope='mcp:read', username='synthetic_oauth_admin'):
        verifier = secrets.token_urlsafe(48)
        state = secrets.token_urlsafe(24)
        challenge = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip('=')
        parameters = {'client_id': self.oauth_client_id, 'redirect_uri': self.oauth_redirect, 'response_type': 'code',
                      'scope': scope, 'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256',
                      'resource': url + '/mcp'}
        result = await self.approve_oauth_request(browser, url, parameters, username=username)
        return {'grant_type': 'authorization_code', 'code': result['code'][0], 'code_verifier': verifier,
                'redirect_uri': self.oauth_redirect, 'resource': url + '/mcp'}

    async def approve_oauth_request(self, browser, url, parameters, *, username='synthetic_oauth_admin'):
        authorization = await browser.get(url + '/mcp/oauth/authorize', params=parameters)
        if authorization.status_code == 302 and '/mcp/oauth/login' in authorization.headers['location']:
            login = await browser.get(url + authorization.headers['location']) if authorization.headers['location'].startswith('/') else await browser.get(authorization.headers['location'])
            self.assertEqual(login.status_code, 200)
            self.assertEqual(login.headers['Referrer-Policy'], 'same-origin')
            self.assertIn('name="csrfmiddlewaretoken"', login.text)
            csrf = browser.cookies.get('csrftoken')
            self.assertIsNotNone(csrf)
            logged_in = await browser.post(url + '/mcp/oauth/login', data={'username': username,
                                           'password': self.oauth_password, 'csrfmiddlewaretoken': csrf,
                                           'next': str(authorization.url).removeprefix(url)}, headers={'Origin': url})
            self.assertEqual(logged_in.status_code, 302)
            authorization = await browser.get(url + '/mcp/oauth/authorize', params=parameters)
        self.assertEqual(authorization.status_code, 200, authorization.text[:250])
        self.assertEqual(authorization.headers['Referrer-Policy'], 'same-origin')
        self.assertIn('name="csrfmiddlewaretoken"', authorization.text)
        csrf = browser.cookies.get('csrftoken')
        consent_parameters = {key: value for key, value in parameters.items() if key != 'ui_locales'}
        opaque_origin = await browser.post(url + '/mcp/oauth/authorize', data={**consent_parameters, 'allow': 'true',
                                           'csrfmiddlewaretoken': csrf}, headers={'Origin': 'null'})
        self.assertEqual(opaque_origin.status_code, 403)
        forged = await browser.post(url + '/mcp/oauth/authorize', data={**consent_parameters, 'allow': 'true'}, headers={'Origin': url})
        self.assertEqual(forged.status_code, 403)
        approved = await browser.post(url + '/mcp/oauth/authorize', data={**consent_parameters, 'allow': 'true', 'csrfmiddlewaretoken': csrf},
                                      headers={'Origin': url})
        self.assertEqual(approved.status_code, 302, approved.text[:250])
        callback = urlsplit(approved.headers['location'])
        self.assertEqual(callback._replace(query='').geturl(), self.oauth_redirect)
        result = parse_qs(callback.query)
        self.assertEqual(result['state'], [parameters['state']])
        self.assertEqual(result['iss'], [url])
        return result

    async def test_sdk_oauth_discovery_and_tool_call(self):
        async with self.erp_http(oauth=True, SHENOLL_MCP_HTTP_OPERATIONAL_SHA256='', SHENOLL_MCP_HTTP_ADMIN_SHA256='') as (url, _):
            metadata = OAuthClientMetadata(redirect_uris=[self.oauth_redirect], token_endpoint_auth_method='client_secret_post',
                                           scope='mcp:read', grant_types=['authorization_code', 'refresh_token'])
            client_info = OAuthClientInformationFull(**metadata.model_dump(), client_id=self.oauth_client_id,
                                                    client_secret=self.oauth_secret)

            class MemoryStorage:
                tokens = None

                async def get_tokens(self):
                    return self.tokens

                async def set_tokens(self, tokens):
                    self.tokens = tokens

                async def get_client_info(self):
                    return client_info

                async def set_client_info(self, information):
                    raise AssertionError('Unexpected client registration')

            storage = MemoryStorage()
            callback = None

            async def redirect_handler(authorization_url):
                nonlocal callback
                parsed = urlsplit(authorization_url)
                self.assertEqual(parsed._replace(query='').geturl(), url + '/mcp/oauth/authorize')
                parameters = {key: values[0] for key, values in parse_qs(parsed.query).items()}
                parameters['ui_locales'] = 'ru-RU'
                async with httpx2.AsyncClient(trust_env=False) as browser:
                    result = await self.approve_oauth_request(browser, url, parameters)
                callback = AuthorizationCodeResult(code=result['code'][0], state=result['state'][0], iss=result['iss'][0])

            async def callback_handler():
                self.assertIsNotNone(callback)
                return callback

            provider = OAuthClientProvider(url + '/mcp', metadata, storage, redirect_handler, callback_handler)
            async with httpx2.AsyncClient(auth=provider, trust_env=False) as client:
                async with streamable_http_client(url + '/mcp', http_client=client) as (receiver, sender):
                    async with ClientSession(receiver, sender) as session:
                        await session.initialize()
                        await self.check_http_profile(session, 'operational', storage.tokens.access_token)

    async def test_oauth_discovery_pkce_profiles_refresh_revocation(self):
        before = self.owner_query("SELECT count(*) FROM public.api_loginauditlog WHERE method='mcp' AND user_id=%s",
                                  (self.oauth_admin,))[0][0]
        async with self.erp_http(oauth=True, SHENOLL_MCP_HTTP_OPERATIONAL_SHA256='', SHENOLL_MCP_HTTP_ADMIN_SHA256='') as (url, _):
            endpoint = url + '/mcp'
            async with httpx2.AsyncClient(trust_env=False) as client:
                missing = await client.post(endpoint, json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})
                self.assertEqual(missing.status_code, 401)
                metadata_url = re.search(r'resource_metadata="([^"]+)"', missing.headers['WWW-Authenticate'])[1]
                metadata = (await client.get(metadata_url)).json()
                self.assertEqual(metadata['resource'], endpoint)
                self.assertEqual(metadata['authorization_servers'], [url])
                discovery = (await client.get(url + '/.well-known/oauth-authorization-server')).json()
                self.assertEqual(discovery['code_challenge_methods_supported'], ['S256'])
                self.assertEqual(discovery['issuer'], url)
                token_url = discovery['token_endpoint']
                auth = (self.oauth_client_id, self.oauth_secret)
                for scope, profile in [('mcp:read', 'operational'), ('mcp:admin', 'admin')]:
                    exchange = await self.oauth_code(client, url, scope=scope)
                    for invalid in ({'code_verifier': secrets.token_urlsafe(48)}, {'resource': 'https://wrong.invalid/mcp'}):
                        denied = await client.post(token_url, data={**exchange, **invalid}, auth=auth)
                        self.assertEqual(denied.status_code, 400)
                    denied = await client.post(token_url, data=exchange, auth=(self.oauth_client_id, 'wrong'))
                    self.assertIn(denied.status_code, (400, 401))
                    issued = await client.post(token_url, data=exchange, auth=auth)
                    self.assertEqual(issued.status_code, 200, issued.text[:250] if issued.status_code != 200 else '')
                    tokens = issued.json()
                    self.assertEqual(tokens['expires_in'], 900)
                    replay = await client.post(token_url, data=exchange, auth=auth)
                    self.assertEqual(replay.status_code, 400)
                    async with httpx2.AsyncClient(headers={'Authorization': 'Bearer ' + tokens['access_token']}, trust_env=False) as bearer:
                        async with streamable_http_client(endpoint, http_client=bearer) as (receiver, sender):
                            async with ClientSession(receiver, sender) as session:
                                await session.initialize()
                                tools = await session.list_tools()
                                self.assertTrue(all(tool.meta['securitySchemes'][0]['scopes'] == [scope] for tool in tools.tools))
                                await self.check_http_profile(session, profile, tokens['access_token'])
                    refresh = {'grant_type': 'refresh_token', 'refresh_token': tokens['refresh_token'], 'resource': endpoint}
                    if profile == 'operational':
                        escalation = await client.post(token_url, data={**refresh, 'scope': 'mcp:admin'}, auth=auth)
                        self.assertEqual(escalation.status_code, 400)
                    renewed = await client.post(token_url, data=refresh, auth=auth)
                    self.assertEqual(renewed.status_code, 200)
                    new_tokens = renewed.json()
                    self.assertNotEqual(new_tokens['refresh_token'], tokens['refresh_token'])
                    old = await client.post(endpoint, headers={'Authorization': 'Bearer ' + tokens['access_token']}, json={})
                    self.assertEqual(old.status_code, 401)
                    if profile == 'operational':
                        replayed_refresh = await client.post(token_url, data=refresh, auth=auth)
                        self.assertEqual(replayed_refresh.status_code, 400)
                    else:
                        revoked = await client.post(discovery['revocation_endpoint'], data={'token': new_tokens['refresh_token']}, auth=auth)
                        self.assertEqual(revoked.status_code, 200)
                    denied = await client.post(endpoint, headers={'Authorization': 'Bearer ' + new_tokens['access_token']}, json={})
                    self.assertEqual(denied.status_code, 401)
        after = self.owner_query("SELECT count(*) FROM public.api_loginauditlog WHERE method='mcp' AND user_id=%s",
                                 (self.oauth_admin,))[0][0]
        self.assertEqual(after, before + 1)

    async def test_oauth_is_disabled_without_opt_in(self):
        async with self.erp_http() as (url, _), httpx2.AsyncClient(trust_env=False) as client:
            for path in ('/.well-known/oauth-protected-resource/mcp', '/.well-known/oauth-authorization-server', '/mcp/oauth/authorize'):
                self.assertEqual((await client.get(url + path)).status_code, 404)
            self.assertEqual((await client.post(url + '/mcp/oauth/token', data={})).status_code, 404)
            result = await client.post(url + '/mcp', json={})
            self.assertEqual(result.headers['WWW-Authenticate'], 'Bearer')

    async def test_oauth_rejects_escalation_wrong_audience_and_disabled_user(self):
        async with self.erp_http(oauth=True) as (url, _), httpx2.AsyncClient(trust_env=False) as client:
            endpoint = url + '/mcp'
            auth = (self.oauth_client_id, self.oauth_secret)
            exchange = await self.oauth_code(client, url, username='synthetic_oauth_reader')
            issued = await client.post(url + '/mcp/oauth/token', data=exchange, auth=auth)
            self.assertEqual(issued.status_code, 200)
            tokens = issued.json()
            access_checksum = sha256(tokens['access_token'].encode()).hexdigest()
            refresh_checksum = sha256(tokens['refresh_token'].encode()).hexdigest()
            authorization = {'Authorization': 'Bearer ' + tokens['access_token']}
            query = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}
            parameters = {'client_id': self.oauth_client_id, 'redirect_uri': self.oauth_redirect, 'response_type': 'code',
                          'scope': 'mcp:admin', 'state': 'synthetic-state', 'code_challenge': 'a' * 43,
                          'code_challenge_method': 'S256', 'resource': endpoint}
            result = await client.get(url + '/mcp/oauth/authorize', params=parameters)
            self.assertEqual(result.status_code, 403)
            for invalid in ({'redirect_uri': 'https://evil.invalid/callback'}, {'code_challenge_method': 'plain'},
                            {'resource': 'https://evil.invalid/mcp'}, {'response_type': 'token'}, {'scope': 'write'}):
                result = await client.get(url + '/mcp/oauth/authorize', params={**parameters, **invalid})
                self.assertEqual(result.status_code, 400)
                self.assertNotIn('location', result.headers)
            with closing(self.connect('fixture_owner')) as owner:
                with owner, owner.cursor() as cursor:
                    cursor.execute('SELECT token, resource FROM oauth2_provider_accesstoken WHERE token_checksum=%s', (access_checksum,))
                    self.assertEqual(cursor.fetchone(), ('', [endpoint]))
                    cursor.execute('SELECT token FROM oauth2_provider_refreshtoken WHERE token_checksum=%s', (refresh_checksum,))
                    self.assertEqual(cursor.fetchone(), ('',))
                    cursor.execute("UPDATE oauth2_provider_accesstoken SET resource='[]' WHERE token_checksum=%s", (access_checksum,))
                try:
                    result = await client.post(endpoint, headers=authorization, json=query)
                    self.assertEqual(result.status_code, 401)
                    with owner, owner.cursor() as cursor:
                        cursor.execute('UPDATE oauth2_provider_accesstoken SET resource=%s WHERE token_checksum=%s',
                                       (json.dumps([endpoint]), access_checksum))
                        cursor.execute("UPDATE oauth2_provider_accesstoken SET expires=now() - interval '1 minute' WHERE token_checksum=%s",
                                       (access_checksum,))
                    expired = await client.post(endpoint, headers=authorization, json=query)
                    self.assertEqual(expired.status_code, 401)
                    with owner, owner.cursor() as cursor:
                        cursor.execute("UPDATE oauth2_provider_accesstoken SET expires=now() + interval '15 minutes' WHERE token_checksum=%s",
                                       (access_checksum,))
                        cursor.execute('UPDATE auth_user SET is_active=false WHERE id=%s', (self.oauth_reader,))
                    denied = await client.post(endpoint, headers=authorization, json=query)
                    self.assertEqual(denied.status_code, 401)
                    refresh = await client.post(url + '/mcp/oauth/token', data={'grant_type': 'refresh_token',
                                              'refresh_token': tokens['refresh_token'], 'resource': endpoint}, auth=auth)
                    self.assertEqual(refresh.status_code, 400)
                finally:
                    with owner, owner.cursor() as cursor:
                        cursor.execute('UPDATE auth_user SET is_active=true WHERE id=%s', (self.oauth_reader,))
                        cursor.execute('DELETE FROM oauth2_provider_refreshtoken WHERE token_checksum=%s', (refresh_checksum,))
                        cursor.execute('DELETE FROM oauth2_provider_accesstoken WHERE token_checksum=%s', (access_checksum,))

    async def test_codex_app_server_http(self):
        binary = os.environ.get('MCP_TEST_CODEX')
        if not binary or not Path(binary).is_file():
            self.skipTest('Укажите MCP_TEST_CODEX для проверки настоящим клиентом Codex.')
        async with self.erp_http() as (url, tokens):
            with TemporaryDirectory(prefix='shenoll-codex-client-', dir=self.workspace) as directory:
                home = Path(directory)
                (home / 'config.toml').write_text(f'''model = "local-test"
model_provider = "local-test"
[model_providers.local-test]
name = "Local test"
base_url = "http://127.0.0.1:1/v1"
wire_api = "responses"
[analytics]
enabled = false
[mcp_servers.shenoll_readonly]
url = "{url}/mcp"
bearer_token_env_var = "SHENOLL_MCP_CLIENT_TOKEN"
startup_timeout_sec = 10
''')
                environment = {'PATH': os.defpath, 'HOME': directory, 'CODEX_HOME': directory, 'TMPDIR': '/tmp',
                               'SHENOLL_MCP_CLIENT_TOKEN': tokens['admin']}
                with (home / 'client.log').open('w+b') as log:
                    process = await asyncio.create_subprocess_exec(
                        binary, 'app-server', '--listen', 'stdio://', cwd=directory, env=environment,
                        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=log,
                    )

                    async def request(number, method, params):
                        message = {'jsonrpc': '2.0', 'id': number, 'method': method, 'params': params}
                        process.stdin.write((json.dumps(message) + '\n').encode())
                        await process.stdin.drain()
                        async with asyncio.timeout(30):
                            while True:
                                line = await process.stdout.readline()
                                self.assertTrue(line, 'Codex app-server stopped')
                                reply = json.loads(line)
                                if reply.get('id') == number:
                                    self.assertNotIn('error', reply, f'Codex request failed: {method}')
                                    return reply['result']

                    try:
                        await request(1, 'initialize', {'clientInfo': {'name': 'shenoll-local-test', 'version': '1.0'}})
                        process.stdin.write(b'{"jsonrpc":"2.0","method":"initialized"}\n')
                        await process.stdin.drain()
                        status = await request(2, 'mcpServerStatus/list', {'serverName': 'shenoll_readonly'})
                        self.assertEqual(set(status['data'][0]['tools']), {'list_records', 'list_datasets'})
                        started = await request(3, 'thread/start', {'cwd': directory, 'ephemeral': True, 'model': 'local-test'})
                        reply = await request(4, 'mcpServer/tool/call', {
                            'threadId': started['thread']['id'], 'server': 'shenoll_readonly', 'tool': 'list_records',
                            'arguments': {'dataset': 'sales_products', 'limit': 1},
                        })
                        self.assertFalse(reply.get('isError'))
                        records = reply.get('structuredContent') or json.loads(reply['content'][0]['text'])
                        self.assertTrue(records['items'][0]['name'].startswith('Синтетическое масло'))
                        self.assertEqual(records['items'][0]['price'], '1234.56')
                    finally:
                        if process.returncode is None:
                            process.terminate()
                        try:
                            await asyncio.wait_for(process.wait(), 10)
                        except TimeoutError:
                            process.kill()
                            await process.wait()


if __name__ == '__main__':
    unittest.main()
