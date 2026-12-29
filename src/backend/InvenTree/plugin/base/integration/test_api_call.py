"""Tests for the APICallMixin request pipeline, authentication strategies and error handling."""

import base64
from unittest.mock import patch

from django.test import TestCase

import requests
import requests.auth
import requests_mock

from plugin import InvenTreePlugin
from plugin.base.integration.api import ratelimit
from plugin.builtin.integration.currency_exchange import InvenTreeCurrencyExchange
from plugin.mixins import APICallMixin, SettingsMixin, api

BASE = 'https://api.example.com'


class RecordingMixin:
    """Collect the results passed to record_api_call()."""

    def __init__(self, *args, **kwargs):
        """Initialize the result list."""
        super().__init__(*args, **kwargs)
        self.results: list[api.ApiCallResult] = []

    def record_api_call(self, result):
        """Keep the result, and run the default recording."""
        self.results.append(result)
        super().record_api_call(result)

    @property
    def last(self) -> api.ApiCallResult:
        """Return the last recorded result."""
        return self.results[-1]


class SamplePlugin(RecordingMixin, APICallMixin, SettingsMixin, InvenTreePlugin):
    """Plugin used for testing - configured via settings."""

    NAME = 'APICallTest'
    SLUG = 'apicalltest'

    SETTINGS = {
        'API_URL': {'name': 'URL', 'default': 'api.example.com'},
        'API_KEY': {'name': 'Key', 'protected': True, 'default': 'secret-key'},
        'API_USER': {'name': 'User', 'default': 'alice'},
    }

    API_URL_SETTING = 'API_URL'

    @classmethod
    def create(cls):
        """Create an instance, with its settings stored."""
        plugin = cls()

        for key, setting in cls.SETTINGS.items():
            plugin.set_setting(key, setting['default'])

        return plugin


class DynamicPlugin(RecordingMixin, APICallMixin, InvenTreePlugin):
    """Plugin used for testing - no settings at all, URL provided dynamically."""

    NAME = 'APICallDynamic'
    SLUG = 'apicalldynamic'

    def get_api_url(self):
        """Provide the URL dynamically."""
        return BASE


class CurrencyPlugin(RecordingMixin, InvenTreeCurrencyExchange):
    """The builtin currency exchange plugin, with recorded results."""


@requests_mock.Mocker()
class ApiCallCompatibilityTest(TestCase):
    """Existing plugins must keep working without changes."""

    def test_currency_exchange(self, m):
        """The builtin currency exchange plugin works through the default request pipeline."""
        plugin = CurrencyPlugin()

        self.assertTrue(plugin.has_api_call)

        url = 'https://api.frankfurter.dev/v2/rates'

        m.get(
            url,
            json=[
                {'date': '2026-12-24', 'base': 'AUD', 'quote': 'USD', 'rate': 0.65},
                {'date': '2026-12-24', 'base': 'AUD', 'quote': 'EUR', 'rate': 0.6},
            ],
        )

        rates = plugin.update_exchange_rates('AUD', ['USD', 'EUR'])

        self.assertEqual(rates, {'USD': 0.65, 'EUR': 0.6, 'AUD': 1.0})
        self.assertEqual(
            m.last_request.url, f'{url}?base=AUD&quotes=USD,EUR&providers=ECB'
        )
        self.assertEqual(m.last_request.headers['Content-Type'], 'application/json')
        self.assertNotIn('Authorization', m.last_request.headers)
        self.assertEqual(plugin.last.status, api.ApiCallStatus.SUCCESS)

        # Server error: no exception, an empty result, and a recorded failure
        m.get(url, status_code=500)
        self.assertEqual(plugin.update_exchange_rates('AUD', ['USD']), {})
        self.assertEqual(plugin.last.status, api.ApiCallStatus.HTTP_ERROR)
        self.assertEqual(plugin.last.status_code, 500)

    def test_legacy_token(self, m):
        """Legacy token settings still send both headers, and are masked."""

        class LegacyPlugin(SamplePlugin):
            API_TOKEN_SETTING = 'API_KEY'
            API_TOKEN = 'x-api-key'

        plugin = LegacyPlugin.create()
        m.get(f'{BASE}/items', json={})

        plugin.api_call('items')

        headers = m.last_request.headers
        self.assertEqual(headers['x-api-key'], 'secret-key')
        self.assertEqual(headers['Authorization'], 'x-api-key secret-key')

        safe = plugin.last.request.safe_headers()
        self.assertEqual(safe['x-api-key'], api.request.MASK)
        self.assertEqual(safe['Authorization'], api.request.MASK)

        # extra_headers are added to (not replacing) the defaults
        plugin.api_call('items', extra_headers={'X-Extra': '1'})
        self.assertEqual(m.last_request.headers['X-Extra'], '1')
        self.assertEqual(m.last_request.headers['x-api-key'], 'secret-key')

    def test_url_args(self, m):
        """url_args are encoded, but commas and already-encoded values are kept."""
        plugin = SamplePlugin.create()
        m.get(f'{BASE}/search', json={})

        plugin.api_call(
            'search',
            url_args={'q': 'a&b c', 'ids': [1, 2], 'tz': '+10:00', 'pre': 'x%20y'},
        )

        self.assertEqual(
            m.last_request.url,
            f'{BASE}/search?q=a%26b%20c&ids=1,2&tz=%2B10:00&pre=x%20y',
        )

    def test_files(self, m):
        """Uploading files does not send the JSON content type."""
        plugin = SamplePlugin.create()
        m.post(f'{BASE}/upload', json={})

        plugin.api_call('upload', method='POST', files={'file': ('a.txt', b'abc')})

        self.assertTrue(
            m.last_request.headers['Content-Type'].startswith('multipart/form-data')
        )

    def test_form_data(self, m):
        """Form data is not sent with the default JSON content type."""
        plugin = SamplePlugin.create()
        m.post(f'{BASE}/hook', json={})

        def content_type():
            return m.last_request.headers.get('Content-Type')

        # Form data (dict, or list of pairs): requests sets the form content type
        for data in [{'a': '1', 'b': 'x y'}, [('a', '1'), ('a', '2')]]:
            plugin.api_call('hook', method='POST', data=data)
            self.assertEqual(content_type(), 'application/x-www-form-urlencoded')

        self.assertEqual(m.last_request.text, 'a=1&a=2')

        # JSON body: unchanged
        plugin.api_call('hook', method='POST', json={'a': 1})
        self.assertEqual(content_type(), 'application/json')

        # A string body keeps the default content type (e.g. a JSON string)
        plugin.api_call('hook', method='POST', data='{"a": 1}')
        self.assertEqual(content_type(), 'application/json')

        # A content type provided by the caller is never changed
        plugin.api_call(
            'hook',
            method='POST',
            data={'a': '1'},
            headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(content_type(), 'application/json')

        plugin.api_call(
            'hook',
            method='POST',
            data={'a': '1'},
            extra_headers={'Content-Type': 'text/plain'},
        )
        self.assertEqual(content_type(), 'text/plain')

    def test_header_case(self, m):
        """Header names are case insensitive: extra headers replace the defaults."""
        plugin = SamplePlugin.create()
        m.post(f'{BASE}/hook', json={})

        plugin.api_call(
            'hook',
            method='POST',
            data='a=1',
            extra_headers={'content-type': 'text/plain', 'x-trace': '1'},
        )

        self.assertEqual(m.last_request.headers['Content-Type'], 'text/plain')
        self.assertEqual(m.last_request.headers['X-Trace'], '1')

        # Only one content type is recorded
        recorded = plugin.last.request.safe_headers()
        self.assertEqual(
            [name for name in recorded if name.lower() == 'content-type'],
            ['content-type'],
        )

        # A content type provided by the caller is kept, whatever its case
        plugin.api_call(
            'hook',
            method='POST',
            data={'a': '1'},
            headers={'content-type': 'application/json'},
        )
        self.assertEqual(m.last_request.headers['Content-Type'], 'application/json')

    def test_dynamic_plugin(self, m):
        """A plugin without any settings can provide the URL (and auth) dynamically."""
        plugin = DynamicPlugin()
        m.get(f'{BASE}/ping', json={'pong': True})

        self.assertTrue(plugin.has_api_call)
        self.assertEqual(plugin.api_call('ping'), {'pong': True})

    def test_missing_url(self, m):
        """A call without a URL fails with a configuration error, and is recorded."""
        plugin = SamplePlugin.create()
        plugin.set_setting('API_URL', '')

        with self.assertRaises(api.ApiConfigError):
            plugin.api_call('ping')

        self.assertEqual(plugin.last.status, api.ApiCallStatus.CONFIG_ERROR)
        self.assertEqual(plugin.last.attempts, 0)


@requests_mock.Mocker()
class ApiCallAuthTest(TestCase):
    """Tests for authentication strategies."""

    def make_plugin(self, auth) -> SamplePlugin:
        """Return a plugin using the given authentication strategy."""

        class AuthPlugin(SamplePlugin):
            API_AUTH = auth

        return AuthPlugin.create()

    def test_header_auth(self, m):
        """HeaderAuth sends a header read from a setting at call time."""
        plugin = self.make_plugin(api.HeaderAuth('X-Api-Key', api.Setting('API_KEY')))
        m.get(f'{BASE}/items', json={})

        plugin.api_call('items')
        self.assertEqual(m.last_request.headers['X-Api-Key'], 'secret-key')
        self.assertEqual(
            plugin.last.request.safe_headers()['X-Api-Key'], api.request.MASK
        )

        # Setting changed: the new value is used
        plugin.set_setting('API_KEY', 'other-key')
        plugin.api_call('items')
        self.assertEqual(m.last_request.headers['X-Api-Key'], 'other-key')

        # No value: no header
        plugin.set_setting('API_KEY', '')
        plugin.api_call('items')
        self.assertNotIn('X-Api-Key', m.last_request.headers)

    def test_token_auth(self, m):
        """TokenAuth sends an Authorization header, from a callable."""
        plugin = self.make_plugin(api.TokenAuth(lambda p: f'tok-{p.slug}'))
        m.get(f'{BASE}/items', json={})

        plugin.api_call('items')
        self.assertEqual(
            m.last_request.headers['Authorization'], 'Bearer tok-apicalltest'
        )

        # The authentication strategy replaces a header of the same name, whatever its case
        plugin.api_call('items', extra_headers={'authorization': 'Bearer other'})
        self.assertEqual(
            m.last_request.headers['Authorization'], 'Bearer tok-apicalltest'
        )
        recorded = plugin.last.request.safe_headers()
        self.assertEqual(
            [name for name in recorded if name.lower() == 'authorization'],
            ['Authorization'],
        )
        self.assertEqual(recorded['Authorization'], '********')

    def test_query_param_auth(self, m):
        """QueryParamAuth sends the secret in the query string, masked in the log."""
        plugin = self.make_plugin(api.QueryParamAuth('apiKey', api.Setting('API_KEY')))
        m.get(f'{BASE}/items', json={})

        plugin.api_call('items', url_args={'q': 'abc'})

        self.assertEqual(m.last_request.qs, {'q': ['abc'], 'apikey': ['secret-key']})

        safe_url = plugin.last.request.safe_url()
        self.assertNotIn('secret-key', safe_url)
        self.assertIn('apiKey=********', safe_url)
        self.assertIn('q=abc', safe_url)

    def test_basic_auth(self, m):
        """BasicAuth sends HTTP basic credentials."""
        plugin = self.make_plugin(
            api.BasicAuth(api.Setting('API_USER'), api.Setting('API_KEY'))
        )
        m.get(f'{BASE}/items', json={})

        plugin.api_call('items')

        expected = base64.b64encode(b'alice:secret-key').decode()
        self.assertEqual(m.last_request.headers['Authorization'], f'Basic {expected}')

    def test_callable_auth(self, m):
        """CallableAuth lets the plugin add anything, and masks what it declares."""

        def sign(plugin, request):
            request.headers['X-Signature'] = f'signed:{request.method}'

        plugin = self.make_plugin(
            api.CallableAuth(sign, masked_headers=['X-Signature'])
        )
        m.post(f'{BASE}/items', json={})

        plugin.api_call('items', method='post', json={'a': 1})

        self.assertEqual(m.last_request.headers['X-Signature'], 'signed:POST')
        self.assertEqual(
            plugin.last.request.safe_headers()['X-Signature'], api.request.MASK
        )

    def test_override_auth(self, m):
        """Per-call auth, requests auth objects, auth=None and get_api_auth() overrides."""
        plugin = self.make_plugin(api.TokenAuth('default-token'))
        m.get(f'{BASE}/items', json={})

        # requests auth object
        plugin.api_call('items', auth=requests.auth.HTTPBasicAuth('bob', 'pw'))
        self.assertTrue(m.last_request.headers['Authorization'].startswith('Basic '))

        # No authentication
        plugin.api_call('items', auth=None)
        self.assertNotIn('Authorization', m.last_request.headers)

        # Plugin selects credentials dynamically
        class DynamicAuthPlugin(SamplePlugin):
            def get_api_auth(self, request):
                return api.TokenAuth(f'token-for-{request.key}')

        dynamic = DynamicAuthPlugin.create()
        dynamic.api_call('items', key='pricing')
        self.assertEqual(
            m.last_request.headers['Authorization'], 'Bearer token-for-pricing'
        )

        # Unsupported value
        with self.assertRaises(TypeError):
            plugin.api_call('items', auth='not-an-auth')

        self.assertEqual(plugin.last.status, api.ApiCallStatus.EXCEPTION)

    def test_oauth2(self, m):
        """OAuth2 client credentials: token fetched, cached, and refreshed after a 401."""
        token_url = 'https://auth.example.com/token'

        auth = api.OAuth2ClientCredentials(
            token_url, api.Setting('API_USER'), api.Setting('API_KEY'), scope='read'
        )
        plugin = self.make_plugin(auth)

        m.post(
            token_url,
            [
                {'json': {'access_token': 'token-1', 'expires_in': 3600}},
                {'json': {'access_token': 'token-2', 'expires_in': 3600}},
            ],
        )
        m.get(f'{BASE}/items', json={})

        plugin.api_call('items')
        plugin.api_call('items')

        token_requests = [r for r in m.request_history if r.url == token_url]
        self.assertEqual(len(token_requests), 1)
        self.assertEqual(
            token_requests[0].text,
            'grant_type=client_credentials&scope=read&client_id=alice&client_secret=secret-key',
        )
        self.assertEqual(m.last_request.headers['Authorization'], 'Bearer token-1')

        # Token rejected: fetched again, and the call is repeated once
        m.get(f'{BASE}/items', [{'status_code': 401}, {'json': {'ok': True}}])

        self.assertEqual(plugin.api_call('items'), {'ok': True})
        self.assertEqual(m.last_request.headers['Authorization'], 'Bearer token-2')
        self.assertEqual(plugin.last.attempts, 2)
        self.assertEqual(plugin.last.status, api.ApiCallStatus.SUCCESS)

    def test_oauth2_errors(self, m):
        """OAuth2 errors are reported as authentication / configuration errors."""
        token_url = 'https://auth.example.com/token'

        plugin = self.make_plugin(
            api.OAuth2ClientCredentials(
                token_url, 'client', api.Setting('API_KEY'), client_auth='basic'
            )
        )

        m.post(token_url, status_code=400, json={'error': 'invalid_client'})

        with self.assertRaises(api.ApiAuthError):
            plugin.api_call('items')

        self.assertEqual(plugin.last.status, api.ApiCallStatus.HTTP_ERROR)
        self.assertEqual(plugin.last.attempts, 0)
        self.assertTrue(m.last_request.headers['Authorization'].startswith('Basic '))

        # Token response without a token
        m.post(token_url, json={'something': 'else'})

        with self.assertRaises(api.ApiAuthError):
            plugin.api_call('items')

        # Missing secret
        plugin.set_setting('API_KEY', '')

        with self.assertRaises(api.ApiConfigError):
            plugin.api_call('items')

        self.assertEqual(plugin.last.status, api.ApiCallStatus.CONFIG_ERROR)

        with self.assertRaises(ValueError):
            api.OAuth2ClientCredentials(token_url, 'a', 'b', client_auth='other')


@requests_mock.Mocker()
class ApiCallResponseTest(TestCase):
    """Tests for response handling, errors and hooks."""

    def test_raise_for_status(self, m):
        """raise_for_status raises a matching error class (all subclass requests.HTTPError)."""
        plugin = SamplePlugin.create()

        cases = [
            (401, api.ApiAuthError),
            (403, api.ApiAuthError),
            (404, api.ApiNotFoundError),
            (418, api.ApiHttpError),
            (429, api.ApiRateLimitedError),
            (503, api.ApiServerError),
        ]

        for status_code, error_class in cases:
            m.get(
                f'{BASE}/items', status_code=status_code, headers={'Retry-After': '30'}
            )

            # Default: no exception
            response = plugin.api_call('items', simple_response=False)
            self.assertEqual(response.status_code, status_code)
            self.assertEqual(plugin.last.status, api.ApiCallStatus.HTTP_ERROR)

            # A 429 with Retry-After pauses the plugin's calls (see test_api_rate_limit)
            ratelimit.reset(plugin)

            with self.assertRaises(error_class) as context:
                plugin.api_call('items', raise_for_status=True)

            ratelimit.reset(plugin)

            self.assertIsInstance(context.exception, requests.HTTPError)
            self.assertEqual(context.exception.status_code, status_code)
            self.assertEqual(type(context.exception), error_class)

            if status_code == 429:
                self.assertEqual(context.exception.retry_after, 30)

    def test_decode_error(self, m):
        """A response which is not JSON raises a requests-compatible decode error."""
        plugin = SamplePlugin.create()

        m.get(f'{BASE}/page', text='<html></html>')

        with self.assertRaises(requests.JSONDecodeError):
            plugin.api_call('page')

        self.assertEqual(plugin.last.status, api.ApiCallStatus.DECODE_ERROR)
        self.assertIsInstance(plugin.last.exception, api.ApiDecodeError)

        # An error page: still recorded as an HTTP error
        m.get(f'{BASE}/page', text='<html></html>', status_code=404)

        with self.assertRaises(api.ApiDecodeError):
            plugin.api_call('page')

        self.assertEqual(plugin.last.status, api.ApiCallStatus.HTTP_ERROR)
        self.assertIn('HTTP 404', plugin.last.error)
        self.assertIn('not valid JSON', plugin.last.error)

    def test_network_errors(self, m):
        """Timeouts and connection errors raise requests-compatible errors, and are recorded."""
        plugin = SamplePlugin.create()

        m.get(f'{BASE}/slow', exc=requests.ConnectTimeout('too slow'))

        with self.assertRaises(requests.Timeout):
            plugin.api_call('slow')

        self.assertEqual(plugin.last.status, api.ApiCallStatus.TIMEOUT)
        self.assertIsInstance(plugin.last.exception, api.ApiTimeoutError)

        m.get(f'{BASE}/down', exc=requests.ConnectionError('refused'))

        with self.assertRaises(requests.ConnectionError):
            plugin.api_call('down')

        self.assertEqual(plugin.last.status, api.ApiCallStatus.CONNECTION_ERROR)
        self.assertIsInstance(plugin.last.exception, api.ApiConnectionError)
        self.assertNotIsInstance(plugin.last.exception, api.ApiBlockedError)

    def test_hooks(self, m):
        """prepare_api_request() and check_api_response() hooks."""

        class HookPlugin(SamplePlugin):
            def prepare_api_request(self, request):
                request.headers['X-Request-Key'] = request.key or ''
                request.params['locale'] = 'en'
                return request

            def check_api_response(self, response, request):
                errors = response.json().get('Errors')
                return '; '.join(errors) if errors else None

        plugin = HookPlugin.create()

        m.get(f'{BASE}/search', json={'Errors': ['Invalid key']})

        # Error reported in a 200 response: recorded, but returned by default
        result = plugin.api_call('search', key='pricing')

        self.assertEqual(result, {'Errors': ['Invalid key']})
        self.assertEqual(m.last_request.headers['X-Request-Key'], 'pricing')
        self.assertEqual(m.last_request.qs, {'locale': ['en']})
        self.assertEqual(plugin.last.status, api.ApiCallStatus.API_ERROR)
        self.assertEqual(plugin.last.error, 'Invalid key')
        self.assertEqual(plugin.last.request.key, 'pricing')

        with self.assertRaises(api.ApiResponseError):
            plugin.api_call('search', raise_for_status=True)

        m.get(f'{BASE}/search', json={'Errors': []})
        plugin.api_call('search')
        self.assertTrue(plugin.last.ok)

    def test_context(self, m):
        """The call context is passed through to the recorded result."""
        plugin = SamplePlugin.create()
        m.get(f'{BASE}/items', json={})

        marker = object()
        plugin.api_call('items', key='availability', context=marker)

        self.assertIs(plugin.last.request.context, marker)
        self.assertEqual(plugin.last.request.key, 'availability')
        self.assertGreaterEqual(plugin.last.duration_ms, 0)


class ApiCallNetworkGuardTest(TestCase):
    """Tests for the SSRF guard (real connections, no mocked transport)."""

    def test_private_address_blocked(self):
        """Calls to private addresses are refused before connecting."""
        plugin = DynamicPlugin()

        for url in ('http://127.0.0.1:9/', 'http://localhost:9/'):
            with self.assertRaises(api.ApiBlockedError):
                plugin.api_call(url, endpoint_is_url=True, timeout=2)

            self.assertEqual(plugin.last.status, api.ApiCallStatus.BLOCKED)

            # Still a requests.ConnectionError, for existing error handling
            self.assertIsInstance(plugin.last.exception, requests.ConnectionError)

    def test_private_address_allowed(self):
        """Plugins can opt in to calls on the local network."""
        plugin = DynamicPlugin()

        # Per call: the connection is attempted (and refused - nothing listens on port 9)
        with self.assertRaises(api.ApiConnectionError) as context:
            plugin.api_call(
                'http://127.0.0.1:9/',
                endpoint_is_url=True,
                allow_private=True,
                timeout=2,
            )

        self.assertNotIsInstance(context.exception, api.ApiBlockedError)

        # Per plugin
        plugin.API_ALLOW_PRIVATE_NETWORK = True

        with self.assertRaises(api.ApiConnectionError) as context:
            plugin.api_call('http://127.0.0.1:9/', endpoint_is_url=True, timeout=2)

        self.assertNotIsInstance(context.exception, api.ApiBlockedError)

    def test_proxy(self):
        """With a proxy, the destination hostname is checked before sending."""
        plugin = DynamicPlugin()

        with (
            patch(
                'requests.utils.get_environ_proxies',
                return_value={'http': 'http://proxy.example.com:3128'},
            ),
            self.assertRaises(api.ApiBlockedError),
        ):
            plugin.api_call('http://localhost:9/', endpoint_is_url=True, timeout=2)

    def test_oauth2_token_url_guarded(self):
        """The OAuth2 token request is subject to the same guard."""

        class OAuthPlugin(DynamicPlugin):
            API_AUTH = api.OAuth2ClientCredentials(
                'http://127.0.0.1:9/token', 'client', 'secret'
            )

        plugin = OAuthPlugin()

        with self.assertRaises(api.ApiBlockedError):
            plugin.api_call('items', timeout=2)

        self.assertEqual(plugin.last.status, api.ApiCallStatus.BLOCKED)


class ApiMaskingTest(TestCase):
    """Tests for the masking helpers."""

    def test_mask_url(self):
        """Secrets in query strings and URL credentials are masked."""
        self.assertEqual(api.mask_url('https://a.com/x'), 'https://a.com/x')
        self.assertEqual(
            api.mask_url('https://user:pw@a.com/x?token=abc&q=1,2'),
            'https://user:********@a.com/x?token=********&q=1,2',
        )
        self.assertEqual(
            api.mask_url('https://a.com/x?Custom=abc', ['custom']),
            'https://a.com/x?Custom=********',
        )

    def test_mask_headers(self):
        """Sensitive headers are masked (case insensitive)."""
        self.assertEqual(
            api.mask_headers(
                {'authorization': 'x', 'X-Key': 'y', 'Accept': 'z'}, ['x-key']
            ),
            {'authorization': '********', 'X-Key': '********', 'Accept': 'z'},
        )
