"""Tests for the recording of outgoing API calls (common.api_calls)."""

import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils.timezone import now

import requests_mock
from error_report.models import Error

import common.api_calls
from common.models import ApiCallRecord
from common.settings import set_global_setting
from InvenTree.context import current_request
from InvenTree.unit_test import InvenTreeAPITestCase
from plugin import InvenTreePlugin
from plugin.mixins import APICallMixin, SettingsMixin, api

BASE = 'https://api.example.com'


class RecordingPlugin(APICallMixin, SettingsMixin, InvenTreePlugin):
    """Plugin used for testing."""

    NAME = 'APICallRecorder'
    SLUG = 'apicallrecorder'

    API_AUTH = api.QueryParamAuth('apiKey', 'secret-key')

    def get_api_url(self):
        """Fixed URL."""
        return BASE


class ApiCallRecordTestBase(TestCase):
    """Common setup for API call recording tests."""

    def setUp(self):
        """Reset the cache (failure counts), and create the plugin."""
        super().setUp()
        cache.clear()
        self.plugin = RecordingPlugin()

    def last_record(self) -> ApiCallRecord:
        """Return the most recent record."""
        return ApiCallRecord.objects.order_by('-created').first()


@requests_mock.Mocker()
class ApiCallRecordTest(ApiCallRecordTestBase):
    """Tests for recording calls in the database."""

    def test_success(self, m):
        """A successful call is recorded, with secrets masked and no content by default."""
        m.get(
            f'{BASE}/items',
            json={'items': [1, 2]},
            headers={
                'Content-Type': 'application/json',
                'Set-Cookie': 'session=abc',
                'X-Request-Id': '42',
            },
        )

        self.plugin.api_call('items', url_args={'q': 'abc'}, key='items')

        self.assertEqual(ApiCallRecord.objects.count(), 1)
        record = self.last_record()

        self.assertEqual(record.plugin, 'apicallrecorder')
        self.assertEqual(record.key, 'items')
        self.assertEqual(record.method, 'GET')
        self.assertEqual(record.status, ApiCallRecord.Status.SUCCESS)
        self.assertTrue(record.ok)
        self.assertEqual(record.status_code, 200)
        self.assertEqual(record.attempts, 1)
        self.assertEqual(record.content_type, 'application/json')
        self.assertEqual(record.error, '')

        # Secret query parameter is masked
        self.assertEqual(record.url, f'{BASE}/items?q=abc&apiKey=********')
        self.assertNotIn('secret-key', json.dumps(record.request_headers))

        # Response headers are stored, cookies masked
        self.assertEqual(record.response_headers['X-Request-Id'], '42')
        self.assertEqual(record.response_headers['Set-Cookie'], '********')

        # Content is only stored for failed calls (default setting)
        self.assertEqual(record.request_body, '')
        self.assertEqual(
            record.response_body,
            '[content not recorded: content is only logged for failed calls]',
        )

        self.assertIsNone(record.user)
        self.assertIn('apicallrecorder', str(record))

    def test_failure_content(self, m):
        """Content of failed calls is recorded (masked)."""
        m.post(
            f'{BASE}/orders',
            status_code=400,
            json={'error': 'bad order', 'token': 'response-secret'},
        )

        self.plugin.api_call(
            'orders', method='POST', json={'part': 'abc', 'password': 'hunter2'}
        )

        record = self.last_record()

        self.assertEqual(record.status, ApiCallRecord.Status.HTTP_ERROR)
        self.assertEqual(record.status_code, 400)
        self.assertIn('HTTP 400', record.error)

        self.assertEqual(
            json.loads(record.request_body), {'part': 'abc', 'password': '********'}
        )
        self.assertEqual(
            json.loads(record.response_body),
            {'error': 'bad order', 'token': '********'},
        )

    def test_body_logging_setting(self, m):
        """API_CALL_BODY_LOGGING controls which content is stored."""
        m.get(f'{BASE}/items', json={'ok': True})
        m.get(f'{BASE}/fail', status_code=500, text='Server exploded')

        set_global_setting('API_CALL_BODY_LOGGING', 'all')
        self.plugin.api_call('items')
        self.assertEqual(json.loads(self.last_record().response_body), {'ok': True})

        set_global_setting('API_CALL_BODY_LOGGING', 'none')
        self.plugin.api_call('fail', simple_response=False)
        self.assertEqual(
            self.last_record().response_body,
            '[content not recorded: content logging is disabled]',
        )

        # Empty content is stored as empty, not as 'not recorded'
        m.get(f'{BASE}/empty', status_code=204)
        self.plugin.api_call('empty', simple_response=False)
        self.assertEqual(self.last_record().response_body, '')

        set_global_setting('API_CALL_BODY_LOGGING', 'errors')
        self.plugin.api_call('fail', simple_response=False)
        self.assertEqual(self.last_record().response_body, 'Server exploded')

    def test_form_content(self, m):
        """Form encoded content is masked."""
        set_global_setting('API_CALL_BODY_LOGGING', 'all')
        m.post(f'{BASE}/login', text='ok')

        self.plugin.api_call(
            'login',
            method='POST',
            data={'username': 'bob', 'password': 'pw'},
            simple_response=False,
        )

        self.assertEqual(
            json.loads(self.last_record().request_body),
            {'username': 'bob', 'password': '********'},
        )

        self.plugin.api_call(
            'login',
            method='POST',
            data='username=bob&client_secret=xyz',
            simple_response=False,
        )

        self.assertEqual(
            self.last_record().request_body, 'username=bob&client_secret=********'
        )

    def test_unrecorded_content(self, m):
        """File uploads and streamed responses are not read for the record."""
        set_global_setting('API_CALL_BODY_LOGGING', 'all')
        m.post(f'{BASE}/upload', json={})
        m.get(f'{BASE}/download', content=b'abc')

        self.plugin.api_call('upload', method='POST', files={'f': ('a.txt', b'abc')})
        self.assertEqual(
            self.last_record().request_body, '[multipart content not recorded]'
        )

        response = self.plugin.api_call('download', stream=True, simple_response=False)
        self.assertEqual(
            self.last_record().response_body, '[streamed content not recorded]'
        )

        # The plugin can still read the stream
        self.assertEqual(response.content, b'abc')

    def test_truncation(self, m):
        """Large content is truncated to API_CALL_MAX_BODY_SIZE."""
        set_global_setting('API_CALL_BODY_LOGGING', 'all')
        set_global_setting('API_CALL_MAX_BODY_SIZE', 1)

        m.get(f'{BASE}/big', text='x' * 5000)

        self.plugin.api_call('big', simple_response=False)

        body = self.last_record().response_body
        self.assertTrue(body.startswith('x' * 1024))
        self.assertIn('[truncated: 3976 more bytes]', body)

    def test_disabled(self, m):
        """Recording can be disabled globally, per plugin, and per call."""
        m.get(f'{BASE}/items', json={})

        self.plugin.api_call('items', log=False)
        self.assertEqual(ApiCallRecord.objects.count(), 0)

        self.plugin.API_LOG_CALLS = False
        self.plugin.api_call('items')
        self.assertEqual(ApiCallRecord.objects.count(), 0)

        self.plugin.API_LOG_CALLS = True
        set_global_setting('API_CALL_LOGGING', False)
        self.plugin.api_call('items')
        self.assertEqual(ApiCallRecord.objects.count(), 0)

        set_global_setting('API_CALL_LOGGING', True)
        self.plugin.api_call('items')
        self.assertEqual(ApiCallRecord.objects.count(), 1)

    def test_user(self, m):
        """The current user is recorded."""
        m.get(f'{BASE}/items', json={})

        user = User.objects.create_user('apicaller', password='pw')
        request = RequestFactory().get('/')
        request.user = user

        with current_request(request):
            self.plugin.api_call('items', key='pricing')

        record = self.last_record()
        self.assertEqual(record.user, user)

    def test_connection_failure(self, m):
        """Calls which receive no response are recorded."""
        m.get(f'{BASE}/down', exc=api.ApiConnectionError('refused'))

        with self.assertRaises(api.ApiConnectionError):
            self.plugin.api_call('down')

        record = self.last_record()
        self.assertEqual(record.status, ApiCallRecord.Status.CONNECTION_ERROR)
        self.assertIsNone(record.status_code)
        self.assertIn('refused', record.error)

    def test_recording_errors(self, m):
        """A call never fails because it could not be recorded."""
        m.get(f'{BASE}/items', json={'ok': True})

        with patch.object(
            common.api_calls, 'build_record', side_effect=RuntimeError('db gone')
        ):
            self.assertEqual(self.plugin.api_call('items'), {'ok': True})

        self.assertEqual(ApiCallRecord.objects.count(), 0)

        # Not recorded during data import / migrations
        with patch('InvenTree.ready.isImportingData', return_value=True):
            self.plugin.api_call('items')

        self.assertEqual(ApiCallRecord.objects.count(), 0)


@requests_mock.Mocker()
class ApiCallFailureTrackingTest(ApiCallRecordTestBase):
    """Tests for adding error log entries after repeated failures."""

    def errors(self):
        """Return the API call entries in the error log."""
        return Error.objects.filter(kind='ApiCallFailed')

    def test_threshold(self, m):
        """One error log entry after API_CALL_ERROR_THRESHOLD consecutive failures."""
        set_global_setting('API_CALL_ERROR_THRESHOLD', 3)

        m.get(f'{BASE}/rates', status_code=503)

        for _ in range(2):
            self.plugin.api_call('rates', key='rates', simple_response=False)

        self.assertEqual(self.errors().count(), 0)

        # Third failure in a row: logged
        self.plugin.api_call('rates', key='rates', simple_response=False)
        self.assertEqual(self.errors().count(), 1)

        error = self.errors().first()
        self.assertIn('failed 3 times in a row', error.info)
        self.assertIn('plugin.apicallrecorder', error.path)
        self.assertIn('Status code: 503', error.data)
        self.assertNotIn('secret-key', error.data)

        # Further failures: not logged again
        for _ in range(5):
            self.plugin.api_call('rates', key='rates', simple_response=False)

        self.assertEqual(self.errors().count(), 1)

        # Success resets the count
        m.get(f'{BASE}/rates', json={})
        self.plugin.api_call('rates', key='rates')

        m.get(f'{BASE}/rates', status_code=503)

        for _ in range(3):
            self.plugin.api_call('rates', key='rates', simple_response=False)

        self.assertEqual(self.errors().count(), 2)

    def test_counted_failures(self, m):
        """Request-specific errors (e.g. 404) do not count; separate keys count separately."""
        set_global_setting('API_CALL_ERROR_THRESHOLD', 2)

        m.get(f'{BASE}/parts', status_code=404)
        m.get(f'{BASE}/auth', status_code=401)

        for _ in range(5):
            self.plugin.api_call('parts', key='parts', simple_response=False)

        self.assertEqual(self.errors().count(), 0)

        self.plugin.api_call('auth', key='a', simple_response=False)
        self.plugin.api_call('auth', key='b', simple_response=False)
        self.assertEqual(self.errors().count(), 0)

        self.plugin.api_call('auth', key='a', simple_response=False)
        self.assertEqual(self.errors().count(), 1)

    def test_threshold_disabled(self, m):
        """A threshold of 0 never logs repeated failures."""
        set_global_setting('API_CALL_ERROR_THRESHOLD', 0)
        m.get(f'{BASE}/rates', status_code=503)

        for _ in range(10):
            self.plugin.api_call('rates', simple_response=False)

        self.assertEqual(self.errors().count(), 0)

    def test_immediate(self, m):
        """log_error=True, and unexpected exceptions, are logged straight away."""
        m.get(f'{BASE}/orders', status_code=404)

        self.plugin.api_call('orders', simple_response=False, log_error=True)
        self.assertEqual(self.errors().count(), 1)

        # Unexpected exception (bug in the plugin): logged with its traceback
        with self.assertRaises(TypeError):
            self.plugin.api_call('orders', auth='not-an-auth')

        self.assertEqual(self.errors().count(), 2)
        self.assertIn('TypeError', self.errors().order_by('-when').first().data)


class ApiCallRetentionTest(TestCase):
    """Tests for deleting old records."""

    def create(self, days_old: int) -> ApiCallRecord:
        """Create a record of the given age."""
        return ApiCallRecord.objects.create(
            plugin='test',
            method='GET',
            url='https://api.example.com/',
            created=now() - timedelta(days=days_old),
        )

    def test_delete_old_records(self):
        """Records older than API_CALL_RETENTION_DAYS are deleted."""
        old = [self.create(20) for _ in range(3)]
        recent = self.create(1)

        set_global_setting('API_CALL_RETENTION_DAYS', 10)

        with patch.object(common.api_calls, 'DELETE_BATCH_SIZE', 2):
            self.assertEqual(common.api_calls.delete_old_records(), 3)

        self.assertFalse(
            ApiCallRecord.objects.filter(pk__in=[r.pk for r in old]).exists()
        )
        self.assertTrue(ApiCallRecord.objects.filter(pk=recent.pk).exists())

        # 0 = keep forever
        self.create(1000)
        set_global_setting('API_CALL_RETENTION_DAYS', 0)
        self.assertEqual(common.api_calls.delete_old_records(), 0)

    def test_task(self):
        """The scheduled task deletes old records."""
        from common.tasks import delete_old_api_calls

        self.create(100)
        delete_old_api_calls()
        self.assertEqual(ApiCallRecord.objects.count(), 0)


class ApiCallRecordApiTest(InvenTreeAPITestCase):
    """Tests for the /api/admin/api-calls/ endpoint."""

    roles = ['admin.view', 'admin.delete']

    @classmethod
    def setUpTestData(cls):
        """Create some records."""
        super().setUpTestData()

        Status = ApiCallRecord.Status

        def create(plugin, key, status, hours_old=1, **kwargs):
            return ApiCallRecord.objects.create(
                plugin=plugin,
                key=key,
                method='GET',
                url=f'https://api.example.com/{key}',
                status=status,
                created=now() - timedelta(hours=hours_old),
                request_body='{"q": 1}',
                response_body='{"price": 2}',
                **kwargs,
            )

        cls.records = [
            create('supplier', 'pricing', Status.SUCCESS, hours_old=2, status_code=200),
            create('supplier', 'pricing', Status.HTTP_ERROR, status_code=503),
            create('supplier', 'stock', Status.TIMEOUT, hours_old=48),
            create('currency', 'rates', Status.SUCCESS, hours_old=3, status_code=200),
        ]

    def test_list(self):
        """List and filter records - without headers and content."""
        url = reverse('api-call-record-list')

        response = self.get(url)
        self.assertEqual(len(response.data), 4)

        # Newest first
        self.assertEqual(response.data[0]['key'], 'pricing')
        self.assertNotIn('response_body', response.data[0])
        self.assertNotIn('request_headers', response.data[0])

        def count(**params):
            return len(self.get(url, params).data)

        self.assertEqual(count(plugin='SUPPLIER'), 3)
        self.assertEqual(count(key='pricing'), 2)
        self.assertEqual(count(status='timeout'), 1)
        self.assertEqual(count(status_code=503), 1)
        self.assertEqual(count(failed=True), 2)
        self.assertEqual(count(failed=False), 2)
        self.assertEqual(count(search='stock'), 1)
        self.assertEqual(
            count(created_after=(now() - timedelta(hours=24)).isoformat()), 3
        )

    def test_detail(self):
        """The detail view includes headers and content."""
        record = self.records[1]

        response = self.get(reverse('api-call-record-detail', kwargs={'pk': record.pk}))

        self.assertEqual(response.data['status'], 'http_error')
        self.assertEqual(response.data['status_code'], 503)
        self.assertEqual(response.data['response_body'], '{"price": 2}')
        self.assertIn('request_headers', response.data)

    def test_summary(self):
        """Summary of (filtered) records."""
        url = reverse('api-call-record-summary')

        data = self.get(url, {'plugin': 'supplier'}).data

        self.assertEqual(data['total'], 3)
        self.assertEqual(data['failed'], 2)
        self.assertEqual(data['recent_total'], 2)
        self.assertEqual(data['recent_failed'], 1)
        self.assertIsNotNone(data['last_success'])
        self.assertIsNotNone(data['last_failure'])

        data = self.get(url, {'plugin': 'unknown'}).data
        self.assertEqual(data['total'], 0)
        self.assertIsNone(data['last_call'])

    def test_delete(self):
        """Records can be deleted, singly or in bulk."""
        url = reverse('api-call-record-list')

        self.delete(
            reverse('api-call-record-detail', kwargs={'pk': self.records[0].pk})
        )
        self.assertEqual(ApiCallRecord.objects.count(), 3)

        self.delete(
            url, {'items': [self.records[1].pk, self.records[2].pk]}, expected_code=200
        )
        self.assertEqual(ApiCallRecord.objects.count(), 1)

        # Records can not be created or edited (even with every admin permission)
        self.assignRole('admin', assign_all=True)
        detail = reverse('api-call-record-detail', kwargs={'pk': self.records[3].pk})

        for method, target in [('patch', detail), ('put', detail), ('post', url)]:
            response = getattr(self.client, method)(target, {'plugin': 'x'})
            self.assertIn(response.status_code, [403, 405], f'{method} {target}')

        self.assertEqual(
            ApiCallRecord.objects.get(pk=self.records[3].pk).plugin, 'currency'
        )

    def test_permissions(self):
        """Every action requires a staff user with the admin role."""
        list_url = reverse('api-call-record-list')
        detail_url = reverse(
            'api-call-record-detail', kwargs={'pk': self.records[0].pk}
        )
        summary_url = reverse('api-call-record-summary')

        urls = [list_url, detail_url, summary_url]

        for url in urls:
            self.get(url, expected_code=200)

        # Staff user without the admin role
        self.clearRoles()

        for url in urls:
            self.get(url, expected_code=403)

        self.delete(detail_url, expected_code=403)

        # Admin role, but not staff
        self.assignRole('admin.view')
        self.assignRole('admin.delete')
        self.user.is_staff = False
        self.user.save()

        for url in urls:
            self.get(url, expected_code=403)

        self.delete(detail_url, expected_code=403)

        # Staff with view (but not delete) permission
        self.user.is_staff = True
        self.user.save()
        self.clearRoles()
        self.assignRole('admin.view')

        self.get(list_url, expected_code=200)
        self.delete(detail_url, expected_code=403)

        self.logout()

        for url in urls:
            self.get(url, expected_code=401)
