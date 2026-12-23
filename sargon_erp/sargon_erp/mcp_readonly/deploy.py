import re

from django.core.management import CommandError
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from psycopg2 import sql

from .registry import ROLES, SCHEMAS, available_datasets, grant_statements, view_statements
from .server import ACL_CHECK


def _reader_roles(cursor):
    cursor.execute('''
        SELECT rolname, rolcanlogin, has_database_privilege(oid, current_database(), 'CONNECT'),
               NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
               AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = pg_roles.oid)
               AND NOT has_database_privilege(oid, current_database(), 'CREATE,TEMP')
               AND NOT EXISTS (SELECT FROM pg_database WHERE datname = current_database() AND datdba = pg_roles.oid)
        FROM pg_roles WHERE rolname = ANY(%s)
    ''', (list(ROLES.values()),))
    roles = {}
    for name, can_login, can_connect, safe in cursor.fetchall():
        if not safe:
            raise CommandError(f'MCP reader role {name} has unsafe privileges.')
        roles[name] = can_login and can_connect
    return roles


def _managed_state(cursor):
    schemas = list(SCHEMAS.values())
    cursor.execute('''
        SELECT nspname, nspowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
        FROM pg_namespace WHERE nspname = ANY(%s)
    ''', (schemas,))
    if dict(cursor.fetchall()) != dict.fromkeys(schemas, True):
        raise CommandError('MCP schemas must already exist and belong to the migration database user.')

    roles = _reader_roles(cursor)
    usage = {role: set() for role in roles}
    cursor.execute('''
        SELECT nspname, pg_get_userbyid(grantee), privilege_type, is_grantable
        FROM pg_namespace CROSS JOIN LATERAL aclexplode(coalesce(nspacl, acldefault('n', nspowner)))
        WHERE nspname = ANY(%s) AND grantee <> nspowner
    ''', (schemas,))
    for schema, role, privilege, grantable in cursor.fetchall():
        if (role not in roles or privilege != 'USAGE' or grantable
                or (role == ROLES['operational'] and schema != SCHEMAS['operational'])):
            raise CommandError('Unexpected privilege on a managed MCP schema.')
        usage[role].add(schema)

    cursor.execute('''
        SELECT nspname, relname, relkind, relowner = nspowner,
               coalesce(reloptions @> ARRAY['security_barrier=true'], false),
               EXISTS (SELECT FROM pg_attribute WHERE attrelid = pg_class.oid AND attacl IS NOT NULL)
        FROM pg_class JOIN pg_namespace ON pg_namespace.oid = relnamespace
        WHERE nspname = ANY(%s) ORDER BY nspname, relname
    ''', (schemas,))
    views = []
    for schema, name, kind, owned, barrier, column_grants in cursor.fetchall():
        if kind != 'v' or not owned or not barrier or column_grants or not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', name):
            raise CommandError('Unexpected object or privilege in a managed MCP schema; refusing to drop it.')
        views.append((schema, name))
    cursor.execute('''
        SELECT EXISTS (SELECT FROM pg_proc JOIN pg_namespace ON pg_namespace.oid = pronamespace WHERE nspname = ANY(%s))
    ''', (schemas,))
    if cursor.fetchone()[0]:
        raise CommandError('Unexpected function in a managed MCP schema.')

    selected = {role: set() for role in roles}
    cursor.execute('''
        SELECT nspname, relname, pg_get_userbyid(grantee), privilege_type, is_grantable
        FROM pg_class JOIN pg_namespace ON pg_namespace.oid = relnamespace
        CROSS JOIN LATERAL aclexplode(coalesce(relacl, acldefault('r', relowner)))
        WHERE nspname = ANY(%s) AND grantee <> relowner
    ''', (schemas,))
    for schema, name, role, privilege, grantable in cursor.fetchall():
        if (role not in roles or privilege != 'SELECT' or grantable
                or (role == ROLES['operational'] and schema != SCHEMAS['operational'])):
            raise CommandError('Unexpected privilege on a managed MCP view.')
        selected[role].add(f'{schema}.{name}')

    enabled = []
    operational_names = {name for schema, name in views if schema == SCHEMAS['operational']}
    admin_names = {name for schema, name in views if schema == SCHEMAS['admin']}
    for profile, role in ROLES.items():
        if role not in roles:
            continue
        required_schemas = {dataset.schema(profile) for dataset in available_datasets(profile).values()}
        if roles[role] and required_schemas <= usage[role] and selected[role]:
            expected = ({f"{SCHEMAS['operational']}.{name}" for name in operational_names} if profile == 'operational'
                        else {f"{SCHEMAS['operational']}.{name}" for name in operational_names - admin_names}
                        | {f"{SCHEMAS['admin']}.{name}" for name in admin_names})
            if not expected <= selected[role]:
                raise CommandError(f'MCP profile {profile} has partially revoked view grants; review its access before deployment.')
            enabled.append(profile)
        cursor.execute(ACL_CHECK, {'role': role, 'views': list(selected[role])})
        if cursor.fetchone() != (True,):
            raise CommandError(f'MCP reader role {role} has permissions outside its managed views.')
    return views, enabled, roles


def migrate_with_mcp(migrate):
    if connection.vendor != 'postgresql':
        raise CommandError('Managed MCP views require PostgreSQL.')
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '10s'")
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', (684732150191,))
            views, enabled, roles = _managed_state(cursor)
            executor = MigrationExecutor(connection)
            pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
            if any(not migration.atomic for migration, _ in pending):
                raise CommandError('Non-atomic migrations require a separate reviewed MCP migration procedure.')
            if views:
                cursor.execute(sql.SQL('DROP VIEW {} RESTRICT').format(
                    sql.SQL(', ').join(sql.Identifier(schema, name) for schema, name in views),
                ))
        migrate()
        with connection.cursor() as cursor:
            for statement in view_statements():
                cursor.execute(statement)
            for profile in enabled:
                for statement in grant_statements(profile, include_schema_usage=False):
                    cursor.execute(statement)
            for role in roles:
                profile = next(profile for profile, name in ROLES.items() if name == role)
                allowed = [f'{dataset.schema(profile)}.{name}' for name, dataset in available_datasets(profile).items()] if profile in enabled else []
                cursor.execute(ACL_CHECK, {'role': role, 'views': allowed})
                if cursor.fetchone() != (True,):
                    raise CommandError(f'MCP reader role {role} has unexpected permissions after migration.')
            _, actual_profiles, _ = _managed_state(cursor)
            if actual_profiles != enabled:
                raise CommandError('MCP profile access changed during migration; review it separately.')
    return enabled
