from datetime import datetime, timezone

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils.crypto import get_random_string

from .auth import create_access_token
from .models import AccessGroup, GroupModuleAccess, LoginAuditLog, Module, Permission


class LoginAuditTests(TestCase):
    journal_url = '/api/access/login-journal/'
    login_url = '/api/auth/login/'

    @classmethod
    def setUpTestData(cls):
        cls.password = get_random_string(32)
        cls.employee = get_user_model().objects.create_user(
            username='journal_employee', password=cls.password, first_name='Иван', last_name='Тестов',
        )
        cls.admin = get_user_model().objects.create_user(username='journal_admin', is_staff=True)
        cls.group = AccessGroup.objects.create(name='Тестовая смена')
        cls.employee.access_profile.group = cls.group
        cls.employee.access_profile.save()
        access = GroupModuleAccess.objects.create(group=cls.group, module=Module.objects.get(code='access'))
        access.permissions.add(Permission.objects.get(code='view'))

    def authorization(self, user):
        return {'HTTP_AUTHORIZATION': 'Bearer ' + create_access_token(user)}

    def login(self, password=None, **headers):
        return self.client.post(self.login_url, {
            'username': self.employee.username, 'password': self.password if password is None else password,
        }, content_type='application/json', **headers)

    @override_settings(LOGIN_AUDIT_TRUST_PROXY_IP=False)
    def test_successful_logins_and_historical_snapshot(self):
        response = self.login(REMOTE_ADDR='192.0.2.10', HTTP_X_REAL_IP='192.0.2.99',
                              HTTP_USER_AGENT='Mozilla/5.0 (Windows NT 10.0) Chrome/130.0.0.0 Safari/537.36')
        self.assertEqual(response.status_code, 200)
        entry = LoginAuditLog.objects.get()
        self.assertEqual((entry.user_id, entry.username, entry.full_name),
                         (self.employee.pk, 'journal_employee', 'Тестов Иван'))
        self.assertEqual((entry.group_id, entry.group_name), (self.group.pk, 'Тестовая смена'))
        self.assertEqual((entry.ip_address, entry.browser, entry.operating_system, entry.method),
                         ('192.0.2.10', 'Chrome', 'Windows', 'erp'))
        self.assertEqual(self.client.get('/api/auth/me/', **self.authorization(self.employee)).status_code, 200)
        self.assertEqual(self.client.get('/api/auth/login-options/').status_code, 200)
        self.assertEqual(LoginAuditLog.objects.count(), 1)
        self.assertEqual(self.login().status_code, 200)
        self.assertEqual(LoginAuditLog.objects.count(), 2)
        self.employee.username = 'renamed_employee'
        self.employee.save()
        self.group.name = 'Переименованная смена'
        self.group.save()
        self.employee.delete()
        self.group.delete()
        entry.refresh_from_db()
        self.assertEqual(entry.username, 'journal_employee')
        self.assertEqual(entry.group_name, 'Тестовая смена')
        self.assertEqual(LoginAuditLog.objects.count(), 2)

    def test_failed_and_disabled_logins_are_not_recorded(self):
        self.assertEqual(self.login(password='incorrect').status_code, 401)
        self.assertEqual(self.login(password='').status_code, 400)
        self.employee.is_active = False
        self.employee.save()
        self.assertEqual(self.login().status_code, 401)
        self.assertFalse(LoginAuditLog.objects.exists())

    @override_settings(LOGIN_AUDIT_TRUST_PROXY_IP=True)
    def test_proxy_ip_and_browser_detection(self):
        cases = [
            ('127.0.0.1', '2001:db8::10', '2001:db8::10'),
            ('192.0.2.10', '192.0.2.99', '192.0.2.10'),
            ('::1', '192.0.2.99, 192.0.2.10', '::1'),
            ('::ffff:192.0.2.10', '192.0.2.99', '192.0.2.10'),
            ('invalid', '192.0.2.99', None),
        ]
        for peer, forwarded, expected in cases:
            with self.subTest(peer=peer, forwarded=forwarded):
                self.assertEqual(self.login(REMOTE_ADDR=peer, HTTP_X_REAL_IP=forwarded,
                                            HTTP_USER_AGENT='Mozilla/5.0 (iPad) Version/18.0 Safari/604.1').status_code, 200)
                entry = LoginAuditLog.objects.first()
                self.assertEqual(entry.ip_address, expected)
                self.assertEqual((entry.browser, entry.operating_system), ('Safari', 'iPadOS'))

    def test_journal_permissions_and_read_only_methods(self):
        self.assertEqual(self.client.get(self.journal_url).status_code, 401)
        self.assertEqual(self.client.get(self.journal_url, **self.authorization(self.employee)).status_code, 403)
        credentials = self.authorization(self.admin)
        response = self.client.get(self.journal_url, **credentials)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        for method in ('post', 'put', 'patch', 'delete'):
            self.assertEqual(getattr(self.client, method)(self.journal_url, **credentials).status_code, 405)
        self.admin.is_active = False
        self.admin.save()
        self.assertEqual(self.client.get(self.journal_url, **credentials).status_code, 401)

    def test_journal_filters_pagination_and_fields(self):
        entries = LoginAuditLog.objects.bulk_create([
            LoginAuditLog(user_id=self.employee.pk, username='journal_employee', full_name='Тестов Иван',
                          group_id=self.group.pk, group_name='Тестовая смена', method='erp')
            for _ in range(21)
        ])
        LoginAuditLog.objects.filter(pk__in=[entry.pk for entry in entries]).update(
            created_at=datetime(2026, 12, 16, 19, tzinfo=timezone.utc),
        )
        other = LoginAuditLog.objects.create(user_id=self.admin.pk, username='journal_admin', method='mcp')
        LoginAuditLog.objects.filter(pk=other.pk).update(created_at=datetime(2026, 12, 17, 19, tzinfo=timezone.utc))
        credentials = self.authorization(self.admin)
        filters = {'query': 'Тестов', 'group': 'смена', 'date_from': '2026-12-17', 'date_to': '2026-12-17'}
        data = self.client.get(self.journal_url, filters, **credentials).json()
        self.assertEqual((data['total_count'], data['filtered_count'], data['page_count']), (22, 21, 2))
        self.assertEqual(len(data['items']), 20)
        self.assertEqual(data['items'][0]['id'], entries[-1].pk)
        self.assertEqual(set(data['items'][0]), {'id', 'user_id', 'username', 'full_name', 'group_id', 'group_name',
                                                'ip_address', 'browser', 'operating_system', 'method', 'created_at'})
        data = self.client.get(self.journal_url, {**filters, 'page': 2}, **credentials).json()
        self.assertEqual([entry['id'] for entry in data['items']], [entries[0].pk])
        for invalid in ({'date_from': 'invalid'}, {'date_from': '2026-12-18', 'date_to': '2026-12-17'}, {'page': 0}):
            self.assertEqual(self.client.get(self.journal_url, invalid, **credentials).status_code, 400)
