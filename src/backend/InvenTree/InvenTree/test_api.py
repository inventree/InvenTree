"""Low level tests for the InvenTree API."""

import hashlib
import hmac
from base64 import b64encode
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import AppRegistryNotReady
from django.test import TestCase, override_settings
from django.urls import URLPattern, get_resolver, reverse

from oauth2_provider.models import Application
from rest_framework import status
from rest_framework.exceptions import ParseError, ValidationError
from rest_framework.test import APIRequestFactory, force_authenticate
from rest_framework.views import exception_handler as drf_exception_handler

from common.models import InvenTreeSetting
from common.settings import set_global_setting
from InvenTree.api import read_license_file
from InvenTree.api_version import INVENTREE_API_VERSION
from InvenTree.apps import DEFAULT_OIDC_APP_ID
from InvenTree.exceptions import exception_handler
from InvenTree.proof import calculate_proof
from InvenTree.unit_test import InvenTreeAPITestCase, InvenTreeTestCase, in_env_context
from InvenTree.version import inventreeApiText, parse_version_text
from part.models import Part
from users.models import ApiToken
from users.ruleset import RULESET_NAMES
from users.tasks import update_group_roles


class HTMLAPITests(InvenTreeTestCase):
    """Test that we can access the REST API endpoints via the HTML interface.

    History: Discovered on 2021-06-28 a bug in InvenTreeModelSerializer,
    which raised an AssertionError when using the HTML API interface,
    while the regular JSON interface continued to work as expected.
    """

    roles = 'all'

    def test_part_api(self):
        """Test that part list is working."""
        url = reverse('api-part-list')

        # Check JSON response
        response = self.client.get(url, headers={'accept': 'application/json'})
        self.assertEqual(response.status_code, 200)

    def test_build_api(self):
        """Test that build list is working."""
        url = reverse('api-build-list')

        # Check JSON response
        response = self.client.get(url, headers={'accept': 'application/json'})
        self.assertEqual(response.status_code, 200)

    def test_stock_api(self):
        """Test that stock list is working."""
        url = reverse('api-stock-list')

        # Check JSON response
        response = self.client.get(url, headers={'accept': 'application/json'})
        self.assertEqual(response.status_code, 200)

    def test_company_list(self):
        """Test that company list is working."""
        url = reverse('api-company-list')

        # Check JSON response
        response = self.client.get(url, headers={'accept': 'application/json'})
        self.assertEqual(response.status_code, 200)

    def test_not_found(self):
        """Test that the NotFoundView is working with all available methods."""
        methods = ['options', 'get', 'post', 'patch', 'put', 'delete']
        for method in methods:
            response = getattr(self.client, method)('/api/anc')
            self.assertEqual(response.status_code, 404)


class SearchOrderingFieldTests(InvenTreeAPITestCase):
    """Test that the search and ordering fields of each list endpoint are valid."""

    superuser = True

    def get_views(self, patterns):
        """Yield the view function for each registered URL."""
        for pattern in patterns:
            if isinstance(pattern, URLPattern):
                yield pattern.callback
            else:
                yield from self.get_views(pattern.url_patterns)

    def test_search_and_ordering(self):
        """Invalid fields raise a FieldError, and result in a server error."""
        checked = 0

        for view in set(self.get_views(get_resolver().url_patterns)):
            cls = getattr(view, 'cls', None)

            # Skip any view which does not provide a 'list' endpoint
            if (
                not hasattr(cls, 'list')
                or (getattr(view, 'actions', None) or {'get': 'list'}).get('get')
                != 'list'
            ):
                continue

            ordering_fields = getattr(cls, 'ordering_fields', [])

            # Fields may depend on the requesting user (all are returned without a request)
            if isinstance(ordering_fields, property):
                ordering_fields = cls().ordering_fields

            queries = [{'ordering': f} for f in ordering_fields]

            if getattr(cls, 'search_fields', None):
                queries.append({'search': "x'; SELECT 1;--"})

            for query in queries:
                with self.subTest(view=cls.__name__, **query):
                    request = APIRequestFactory().get('/api/', {**query, 'limit': 1})
                    force_authenticate(request, self.user)
                    self.assertEqual(view(request).status_code, 200)
                    checked += 1

        self.assertGreater(checked, 100)


class JSONNullCharacterTests(InvenTreeAPITestCase):
    """Test that NUL characters are rejected within JSON data.

    PostgreSQL cannot store a NUL character in a JSON field,
    so these values previously resulted in a server error.
    """

    superuser = True

    # NUL characters in list items and object keys are not removed by CleanMixin
    BAD_VALUES = (
        {'tags': ['abc\x00']},
        {'nested': {'items': [1, {'name': ['a\x00b']}]}},
        {'key\x00': 'value'},
        {'nested': [{'key\x00': 1}]},
    )

    def test_metadata(self):
        """Test NUL characters in the metadata API."""
        part = Part.objects.create(name='JSON Part', description='JSON test part')
        url = reverse('api-generic-metadata', kwargs={'model': 'part', 'pk': part.pk})

        for value in self.BAD_VALUES:
            for method in [self.patch, self.put]:
                with self.subTest(value=value, method=method.__name__):
                    response = method(url, {'metadata': value}, expected_code=400)
                    self.assertIn('Null characters', str(response.data['metadata']))

        part.refresh_from_db()
        self.assertFalse(part.metadata)

        # Valid data (including an escaped backslash sequence) is not affected
        valid = {'tags': ['abc', 1, None, True, '\\u0000'], 'nested': {'a': [1.5]}}
        self.patch(url, {'metadata': valid}, expected_code=200)

        part.refresh_from_db()
        self.assertEqual(part.metadata, valid)

    def test_model_json_field(self):
        """Test NUL characters in a JSON field which is generated from the model."""
        url = reverse('api-user-profile')

        for field in ['theme', 'widgets']:
            for value in self.BAD_VALUES:
                with self.subTest(field=field, value=value):
                    response = self.patch(url, {field: value}, expected_code=400)
                    self.assertIn('Null characters', str(response.data[field]))

        # Valid and null data is not affected
        for value in [{'widgets': ['a', 'b']}, None]:
            response = self.patch(url, {'widgets': value}, expected_code=200)
            self.assertEqual(response.data['widgets'], value)


class ExceptionHandlerTests(TestCase):
    """Tests for the custom DRF exception handler."""

    def test_app_registry_not_ready(self):
        """AppRegistryNotReady should be reported as a transient 503, not a 500.

        Regression test: this can be raised on a request served by one thread while
        the plugin registry is mid-reload on another (see
        plugin.registry.PluginsRegistry._reload_apps, which briefly clears Django's
        app registry) - it is not a genuine server error, so the client should be
        told to retry rather than seeing a hard failure.
        """
        response = exception_handler(AppRegistryNotReady(), {})

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data['error'], 'AppRegistryNotReady')
        self.assertEqual(response['Retry-After'], '1')

    def test_parse_error(self):
        """A ParseError should be handled as a validation error, and not reported to sentry."""
        with (
            mock.patch('InvenTree.sentry.report_exception') as mock_report,
            mock.patch(
                'rest_framework.views.exception_handler', wraps=drf_exception_handler
            ) as mock_handler,
        ):
            response = exception_handler(ParseError('JSON parse error'), {})

        mock_report.assert_not_called()
        self.assertIsInstance(mock_handler.call_args.args[0], ValidationError)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data, {'detail': 'JSON parse error'})


class MalformedJSONTests(InvenTreeAPITestCase):
    """Regression tests for API requests which contain malformed JSON data."""

    superuser = True

    def test_malformed_json(self):
        """Malformed JSON data should return a 400 error, without reporting to sentry."""
        # Note: The request data is parsed before the (non-existent) object is looked up
        urls = [
            reverse('api-stock-item-uninstall', kwargs={'pk': 999999999}),
            reverse('api-part-bom-copy', kwargs={'pk': 999999999}),
            reverse('api-part-list'),
        ]

        for url in urls:
            for data in ['{"quantity":}', '{', 'not json']:
                with (
                    self.subTest(url=url, data=data),
                    mock.patch('InvenTree.sentry.report_exception') as mock_report,
                ):
                    response = self.client.post(
                        url, data=data, content_type='application/json'
                    )

                    self.assertEqual(response.status_code, 400)
                    self.assertIn('JSON parse error', response.json()['detail'])
                    mock_report.assert_not_called()


@override_settings(
    SITE_URL='http://testserver', CSRF_TRUSTED_ORIGINS=['http://testserver']
)
class OAuth2ApplicationAPITests(InvenTreeAPITestCase):
    """Tests for the built-in OIDC application metadata and deletion guard."""

    superuser = True

    def test_builtin_client_metadata_and_delete_block(self):
        """The built-in default OIDC client should be flagged and protected from deletion."""
        Application.objects.filter(client_id=DEFAULT_OIDC_APP_ID).delete()
        built_in = Application.objects.create(
            name='Built-In OIDC Client',
            client_id=DEFAULT_OIDC_APP_ID,
            client_secret='secret',
            redirect_uris='https://example.com/callback',
            client_type=Application.CLIENT_PUBLIC,
            authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
            algorithm=Application.RS256_ALGORITHM,
        )

        response = self.get(reverse('api-oauth2-list'))
        payload = response.json()
        self.assertTrue(
            any(
                item['client_id'] == DEFAULT_OIDC_APP_ID and item['is_builtin']
                for item in payload
            )
        )

        # no delete
        response = self.delete(
            reverse('api-oauth2-detail', kwargs={'pk': built_in.pk}), expected_code=403
        )
        self.assertTrue(Application.objects.filter(pk=built_in.pk).exists())

        # no secret regeneration
        self.post(
            reverse('api-oauth2-regenerate', kwargs={'pk': built_in.pk}),
            expected_code=403,
        )

        # no modification of the built-in client
        url = reverse('api-oauth2-detail', kwargs={'pk': built_in.pk})

        for payload in [
            {'redirect_uris': 'https://evil.example.com/callback'},
            {'skip_authorization': True},
            {'authorization_grant_type': Application.GRANT_CLIENT_CREDENTIALS},
            {'name': 'Renamed'},
        ]:
            self.patch(url, payload, expected_code=403)

        self.put(
            url,
            {
                'name': 'Built-In OIDC Client',
                'client_type': Application.CLIENT_PUBLIC,
                'authorization_grant_type': Application.GRANT_AUTHORIZATION_CODE,
                'redirect_uris': 'https://evil.example.com/callback',
                'skip_authorization': True,
                'algorithm': Application.RS256_ALGORITHM,
            },
            expected_code=403,
        )

        built_in.refresh_from_db()
        self.assertEqual(built_in.name, 'Built-In OIDC Client')
        self.assertEqual(built_in.redirect_uris, 'https://example.com/callback')
        self.assertFalse(built_in.skip_authorization)

    def test_create_application(self):
        """An admin should be able to create a custom OAuth2 application."""
        payload = {
            'name': 'Custom OAuth App',
            'client_type': Application.CLIENT_PUBLIC,
            'authorization_grant_type': Application.GRANT_AUTHORIZATION_CODE,
            'redirect_uris': 'https://example.com/callback',
            'post_logout_redirect_uris': 'https://example.com/logout',
            'skip_authorization': False,
            'algorithm': Application.RS256_ALGORITHM,
        }
        response = self.post(
            reverse('api-oauth2-list'), payload, expected_code=201, format='json'
        )

        self.assertTrue(Application.objects.filter(name='Custom OAuth App').exists())
        payload = response.json()
        self.assertIn('client_id', payload)
        secret_1 = payload['client_secret']
        assert secret_1 is not None
        self.assertNotEqual(secret_1, '')
        self.assertFalse(secret_1.startswith('pbkdf2_sha256$'))

        # repeated GET should not return the plaintext secret
        response = self.get(reverse('api-oauth2-detail', kwargs={'pk': payload['id']}))
        payload = response.json()
        self.assertIn('client_id', payload)
        self.assertNotIn('client_secret', payload)

        # regenerating the secret should return a new plaintext secret
        response = self.post(
            reverse('api-oauth2-regenerate', kwargs={'pk': payload['id']}),
            expected_code=200,
        )
        result = response.json()
        secret_2 = result['client_secret']
        assert secret_2 is not None
        self.assertFalse(secret_2.startswith('pbkdf2_sha256$'))
        self.assertNotEqual(secret_1, secret_2)

    def test_oauth2_application_token_can_access_profile(self):
        """A custom OAuth2 client should be able to use a valid token to read the current profile."""
        payload = {
            'name': 'Profile OAuth App',
            'client_type': Application.CLIENT_CONFIDENTIAL,
            'authorization_grant_type': Application.GRANT_AUTHORIZATION_CODE,
            'redirect_uris': 'https://example.com/callback',
            'post_logout_redirect_uris': 'https://example.com/logout',
            'skip_authorization': False,
            'algorithm': Application.RS256_ALGORITHM,
        }
        response = self.post(
            reverse('api-oauth2-list'), payload, expected_code=201, format='json'
        )

        app = response.json()
        client_id = app['client_id']
        client_secret = app['client_secret']
        challenge_verifier = 'dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'
        code_challenge = (
            __import__('base64')
            .urlsafe_b64encode(
                hashlib.sha256(challenge_verifier.encode('utf-8')).digest()
            )
            .rstrip(b'=')
            .decode('ascii')
        )
        auth_params = {
            'client_id': client_id,
            'redirect_uri': 'https://example.com/callback',
            'response_type': 'code',
            'scope': 'openid g:read',
            'state': 'abc123',
            'code_challenge': code_challenge,
            'code_challenge_method': 'S256',
        }

        self.logout()
        response = self.get(reverse('api-user-profile'), expected_code=401)

        self.login()
        response = self.get(reverse('oauth2_provider:authorize'), auth_params)

        response = self.post(
            reverse('oauth2_provider:authorize'),
            {**auth_params, 'allow': 'true'},
            format=None,
            expected_code=302,
        )
        self.assertIn('code=', response['Location'])
        code = parse_qs(urlsplit(response['Location']).query)['code'][0]

        response = self.post(
            reverse('oauth2_provider:token'),
            urlencode({
                'grant_type': 'authorization_code',
                'client_id': client_id,
                'client_secret': client_secret,
                'code': code,
                'redirect_uri': 'https://example.com/callback',
                'code_verifier': challenge_verifier,
            }),
            format=None,
            content_type='application/x-www-form-urlencoded',
            expected_code=200,
        )
        token_data = response.json()
        self.assertIn('access_token', token_data)
        access_token = token_data['access_token']

        self.logout()
        response = self.get(
            reverse('api-user-profile'), HTTP_AUTHORIZATION=f'Bearer {access_token}'
        )
        profile = response.json()
        self.assertIn('language', profile)
        self.assertIn('theme', profile)
        self.assertIn('widgets', profile)

        # The token is limited to its (read) scope - even with a matching CSRF cookie / header
        self.client.cookies['csrftoken'] = 'A' * 32
        response = self.patch(
            reverse('api-user-detail', kwargs={'pk': self.user.pk}),
            {'first_name': 'Changed'},
            HTTP_AUTHORIZATION=f'Bearer {access_token}',
            HTTP_X_CSRFTOKEN='A' * 32,
            expected_code=403,
        )


@override_settings(BASIC_AUTH_ENABLED=True)
class ApiAccessTests(InvenTreeAPITestCase):
    """Tests for various access scenarios with the InvenTree API."""

    fixtures = ['location', 'category', 'part', 'stock']
    roles = ['part.view']
    token = None
    auto_login = False

    def basicAuth(self):
        """Helper function to use basic auth."""
        # Use basic authentication

        authstring = bytes(f'{self.username}:{self.password}', 'ascii')

        # Use "basic" auth by default
        auth = b64encode(authstring).decode('ascii')
        self.client.credentials(HTTP_AUTHORIZATION=f'Basic {auth}')

    def tokenAuth(self):
        """Helper function to use token auth."""
        self.basicAuth()
        token_url = reverse('api-token')
        response = self.client.get(token_url, format='json', data={})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('token', response.data)

        token = response.data['token']
        self.token = token

    def test_token_failure(self):
        """Test token resolve endpoint does not work without basic auth."""
        # Test token endpoint without basic auth
        url = reverse('api-token')
        self.get(url, expected_code=401)
        self.assertIsNone(self.token)

    @override_settings(BASIC_AUTH_ENABLED=False)
    def test_basic_auth_disabled(self):
        """Test that basic auth is rejected if it is disabled."""
        self.basicAuth()
        response = self.get(reverse('api-token'), expected_code=401)
        self.assertNotIn('Basic', response.get('WWW-Authenticate', ''))
        self.get(reverse('api-user-roles'), expected_code=401)

    def test_basic_auth_invalid_credentials(self):
        """Invalid basic auth credentials are rejected with a 401 (never a server error).

        Regression test: a misconfigured authentication backend (one which accepts any
        credentials in its signature) caused failed logins to raise a TypeError.
        """
        get_user_model().objects.create_user(
            username='inactive-user', password='inactive-pass', is_active=False
        )

        for username, password in [
            (self.username, 'wrong-password'),
            ('no-such-user', 'any-password'),
            ('inactive-user', 'inactive-pass'),
        ]:
            with self.subTest(username=username):
                auth = b64encode(f'{username}:{password}'.encode()).decode()
                self.client.credentials(HTTP_AUTHORIZATION=f'Basic {auth}')

                response = self.get(reverse('api-token'), expected_code=401)
                self.assertEqual(
                    str(response.data['detail']), 'Invalid username/password.'
                )

        self.client.credentials()

    def test_token_success(self):
        """Test token auth works."""
        self.tokenAuth()
        self.assertIsNotNone(self.token)

        # Run explicit test with token auth
        url = reverse('api-license')
        response = self.get(
            url, headers={'Authorization': f'Token {self.token}'}, expected_code=200
        )
        self.assertIn('backend', response.json())

    def test_role_view(self):
        """Test that we can access the 'roles' view for the logged in user.

        Also tests that it is *not* accessible if the client is not logged in.
        """
        url = reverse('api-user-roles')

        # Delete all rules
        self.group.rule_sets.all().delete()
        update_group_roles(self.group)

        response = self.get(url, expected_code=401)

        # Not logged in, so cannot access user role data
        self.assertIn(response.status_code, [401, 403])

        # Now log in!
        self.basicAuth()
        self.assignRole('part.view')

        response = self.get(url)

        data = response.data

        self.assertIn('user', data)
        self.assertIn('username', data)
        self.assertIn('is_staff', data)
        self.assertIn('is_superuser', data)
        self.assertIn('roles', data)

        roles = data['roles']

        role_names = roles.keys()

        # By default, no permissions are provided
        for rule in RULESET_NAMES:
            self.assertIn(rule, role_names)

            if roles[rule] is None:
                continue

            if rule == 'part':
                self.assertIn('view', roles[rule])
            else:
                self.assertNotIn('view', roles[rule])
            self.assertNotIn('add', roles[rule])
            self.assertNotIn('change', roles[rule])
            self.assertNotIn('delete', roles[rule])

    def test_with_superuser(self):
        """Superuser should have *all* roles assigned."""
        self.user.is_superuser = True
        self.user.save()

        self.basicAuth()

        response = self.get(reverse('api-user-roles'))

        roles = response.data['roles']

        for rule in RULESET_NAMES:
            self.assertIn(rule, roles.keys())

            for perm in ['view', 'add', 'change', 'delete']:
                self.assertIn(perm, roles[rule])

    def test_with_roles(self):
        """Assign some roles to the user."""
        self.basicAuth()

        url = reverse('api-user-roles')

        response = self.get(url)

        self.assignRole('part.delete')
        self.assignRole('build.change')

        response = self.get(url)

        roles = response.data['roles']

        # New role permissions should have been added now
        self.assertIn('delete', roles['part'])
        self.assertIn('change', roles['build'])

    def test_list_endpoint_actions(self):
        """Tests for the OPTIONS method for API endpoints."""
        self.basicAuth()

        # Without any 'part' permissions, we should not see any available actions
        url = reverse('api-part-list')

        actions = self.getActions(url)

        # Even without permissions, GET action is available
        self.assertEqual(len(actions), 1)

        # Assign a new role
        self.assignRole('part.view')
        actions = self.getActions(url)

        # As we don't have "add" permission, there should be only the GET API action
        self.assertEqual(len(actions), 1)

        # But let's make things interesting...
        # Why don't we treat ourselves to some "add" permissions
        self.assignRole('part.add')

        actions = self.getActions(url)

        self.assertEqual(len(actions), 3)

        self.assertIn('POST', actions)
        self.assertIn('GET', actions)
        self.assertIn('PUT', actions)  # Fancy bulk-update action

    def test_detail_endpoint_actions(self):
        """Tests for detail API endpoint actions."""
        self.basicAuth()

        url = reverse('api-part-detail', kwargs={'pk': 1})

        actions = self.getActions(url)

        # No actions, as we do not have any permissions!
        self.assertEqual(len(actions), 1)
        self.assertIn('GET', actions.keys())

        # Add a 'add' permission
        # Note: 'add' permission automatically implies 'change' also
        self.assignRole('part.add')

        actions = self.getActions(url)

        self.assertEqual(len(actions), 2)
        self.assertIn('PUT', actions.keys())
        self.assertIn('GET', actions.keys())

        # Add some other permissions
        self.assignRole('part.change')
        self.assignRole('part.delete')

        actions = self.getActions(url)

        self.assertEqual(len(actions), 3)
        self.assertIn('GET', actions.keys())
        self.assertIn('PUT', actions.keys())
        self.assertIn('DELETE', actions.keys())


class BulkDeleteTests(InvenTreeAPITestCase):
    """Unit tests for the BulkDelete endpoints."""

    superuser = True

    def test_errors(self):
        """Test that the correct errors are thrown."""
        url = reverse('api-stock-test-result-list')

        # DELETE without any of the required fields
        response = self.delete(url, {}, expected_code=400)

        self.assertIn(
            'List of items must be provided for bulk operation', str(response.data)
        )

        # DELETE with invalid 'items'
        response = self.delete(url, {'items': {'hello': 'world'}}, expected_code=400)

        self.assertIn('Items must be provided as a list', str(response.data))


class RegexFilterTests(InvenTreeAPITestCase):
    """Test that an invalid regular expression is rejected with a 400 error."""

    superuser = True

    def test_invalid_regex(self):
        """Test regex filters, and regex search."""
        part_url = reverse('api-part-list')
        stock_url = reverse('api-stock-list')

        for pattern in ['(', ')^R_100K($', "^ZZZ$'));", '[a', '*']:
            for url, field in [
                (part_url, 'name_regex'),
                (part_url, 'IPN_regex'),
                (stock_url, 'name_regex'),
                (stock_url, 'IPN_regex'),
                (stock_url, 'batch_regex'),
                (part_url, 'search'),
            ]:
                with self.subTest(pattern=pattern, url=url, field=field):
                    params = {field: pattern, 'limit': 1}

                    if field == 'search':
                        params['search_regex'] = True

                    response = self.get(url, params, expected_code=400)
                    self.assertIn(
                        'Invalid regular expression', str(response.data[field])
                    )

        # The same characters are valid for a non-regex search
        self.get(part_url, {'search': '(', 'limit': 1}, expected_code=200)

    def test_valid_regex(self):
        """Valid patterns are accepted, and applied to the results."""
        part = Part.objects.create(name='R_100K_0402', description='Resistor')
        url = reverse('api-part-list')

        for pattern in ['^r_100k', '0402$', '^R_(10|100)K', '[0-9]{4}$']:
            with self.subTest(pattern=pattern):
                response = self.get(url, {'name_regex': pattern}, expected_code=200)
                self.assertEqual([item['pk'] for item in response.data], [part.pk])


class SearchTests(InvenTreeAPITestCase):
    """Unit tests for global search endpoint."""

    fixtures = [
        'category',
        'part',
        'company',
        'location',
        'supplier_part',
        'stock',
        'order',
        'sales_order',
        'build',
    ]
    roles = ['build.view', 'part.view']

    def test_empty(self):
        """Test empty request."""
        data = ['', None, {}]

        for d in data:
            response = self.post(reverse('api-search'), d, expected_code=400)
            self.assertIn('Search term must be provided', str(response.data))

    def test_viewset_pagination(self):
        """Test that a paginated 'next' link can be constructed for viewset-backed result types.

        Regression test: the search endpoint dispatches to viewset-based result types
        (e.g. PurchaseOrderViewSet) using a synthetic request object. If that request
        is missing WSGI environ data (e.g. SERVER_NAME), pagination raises a KeyError
        when building the 'next' link.
        """
        self.assignRole('purchase_order.view')

        response = self.post(
            reverse('api-search'),
            {'search': 'PO', 'limit': 2, 'purchaseorder': {}},
            expected_code=200,
        )

        result = response.data['purchaseorder']
        self.assertGreater(result['count'], 2)
        self.assertIsNotNone(result['next'])

    def test_results(self):
        """Test individual result types."""
        response = self.post(
            reverse('api-search'),
            {'search': 'chair', 'limit': 3, 'part': {}, 'build': {}},
            expected_code=200,
        )

        # No build results
        self.assertEqual(response.data['build']['count'], 0)

        # 3 (of 5) part results
        self.assertEqual(response.data['part']['count'], 5)
        self.assertEqual(len(response.data['part']['results']), 3)

        # Other results not included
        self.assertNotIn('purchaseorder', response.data)
        self.assertNotIn('salesorder', response.data)

        # Search for orders
        response = self.post(
            reverse('api-search'),
            {'search': '01', 'limit': 2, 'purchaseorder': {}, 'salesorder': {}},
            expected_code=200,
        )
        self.assertEqual(
            response.data['purchaseorder'],
            {'error': 'User does not have permission to view this model'},
        )

        # Add permissions and try again
        self.assignRole('purchase_order.view')
        self.assignRole('sales_order.view')
        response = self.post(
            reverse('api-search'),
            {'search': '01', 'limit': 2, 'purchaseorder': {}, 'salesorder': {}},
            expected_code=200,
        )

        self.assertEqual(response.data['purchaseorder']['count'], 1)
        self.assertEqual(response.data['salesorder']['count'], 0)

        self.assertNotIn('stockitem', response.data)
        self.assertNotIn('build', response.data)

    def test_search_filters(self):
        """Test that the regex, whole word, and notes filters are handled correctly."""
        from build.models import Build
        from common.models import Note

        SEARCH_TERM = 'some note'
        RE_SEARCH_TERM = 'some (.*) note'

        response = self.post(
            reverse('api-search'),
            {'search': SEARCH_TERM, 'limit': 10, 'part': {}, 'build': {}},
            expected_code=200,
        )

        # No build or part results
        self.assertEqual(response.data['build']['count'], 0)
        self.assertEqual(response.data['part']['count'], 0)

        # Add a "note" to a build
        build = Build.objects.first()

        _note = Note.objects.create(
            content='<html><body>some note</body></html>',
            model_id=build.id,
            model_type=build.get_content_type(),
        )

        # add the search_notes param
        response = self.post(
            reverse('api-search'),
            {
                'search': SEARCH_TERM,
                'limit': 10,
                'search_notes': True,
                'part': {},
                'build': {},
            },
            expected_code=200,
        )

        # now should have some build results
        self.assertEqual(response.data['build']['count'], 1)

        # use the regex term
        response = self.post(
            reverse('api-search'),
            {
                'search': RE_SEARCH_TERM,
                'limit': 10,
                'search_notes': True,
                'part': {},
                'build': {},
            },
            expected_code=200,
        )
        # No results again
        self.assertEqual(response.data['build']['count'], 0)

        # add the regex_search param
        response = self.post(
            reverse('api-search'),
            {
                'search': RE_SEARCH_TERM,
                'limit': 10,
                'search_notes': True,
                'search_regex': True,
                'part': {},
                'build': {},
            },
            expected_code=200,
        )
        # we get our results back!
        self.assertEqual(response.data['build']['count'], 1)

        # add the search_whole param
        response = self.post(
            reverse('api-search'),
            {
                'search': RE_SEARCH_TERM,
                'limit': 10,
                'search_notes': True,
                'search_whole': True,
                'part': {},
                'build': {},
            },
            expected_code=200,
        )
        # No results again
        self.assertEqual(response.data['build']['count'], 0)

    def test_search_fields(self):
        """Test that a search can be limited to a subset of fields via 'search_fields'."""
        from part.models import Part, PartCategory

        TERM = 'zzqxsearchfieldszz'

        category = PartCategory.objects.first()

        by_name = Part.objects.create(
            name=f'{TERM} name', description='Nothing to see', category=category
        )
        by_desc = Part.objects.create(
            name='Unremarkable part', description=f'{TERM} desc', category=category
        )

        url = reverse('api-part-list')

        def search(**kwargs):
            response = self.get(url, {'search': TERM, **kwargs}, expected_code=200)
            return {part['pk'] for part in response.data}

        # Default behavior: all searchable fields are used
        self.assertEqual(search(), {by_name.pk, by_desc.pk})

        # Limit to a single field
        self.assertEqual(search(search_fields='name'), {by_name.pk})
        self.assertEqual(search(search_fields='description'), {by_desc.pk})

        # Multiple fields (with whitespace)
        self.assertEqual(
            search(search_fields='name, description'), {by_name.pk, by_desc.pk}
        )

        # Unknown fields are ignored
        self.assertEqual(search(search_fields='name,not_a_field'), {by_name.pk})

        # A field which is not searchable cannot be selected:
        # falls back to the default search fields
        self.assertEqual(
            search(search_fields='creation_user__password'), {by_name.pk, by_desc.pk}
        )

        # Combines with the other search options
        self.assertEqual(
            search(search_fields='description', search_regex=True), {by_desc.pk}
        )

    def test_search_fields_restricted(self):
        """Test that 'search_fields' cannot be used to search fields which are not exposed for searching.

        The parameter can only narrow the set of searchable fields, never expand it.
        """
        from part.api import PartList
        from part.models import Part, PartCategory

        TERM = 'zzqxrestrictedzz'

        searchable = {name.lstrip('^=@$') for name in PartList.search_fields}

        # Fields which hold the search term below, none of which are searchable
        hidden_fields = [
            'link',
            'units',
            'category__description',
            'creation_user__username',
            'creation_user__email',
        ]

        for field in hidden_fields:
            self.assertNotIn(field, searchable)

        user = get_user_model().objects.create_user(
            username=f'{TERM}user', email=f'{TERM}@example.com', password='abc123'
        )

        category = PartCategory.objects.create(
            name='Hidden category', description=f'{TERM} category'
        )

        hidden = Part.objects.create(
            name='Hidden part',
            description='Nothing to see',
            link=f'https://example.com/{TERM}',
            units='m',
            category=category,
            creation_user=user,
        )

        url = reverse('api-part-list')

        def search(term=TERM, **kwargs):
            response = self.get(url, {'search': term, **kwargs}, expected_code=200)
            return {part['pk'] for part in response.data}

        # The term is not found via the default search fields
        self.assertNotIn(hidden.pk, search())

        # Explicitly requesting a non-searchable field does not search it
        for field in hidden_fields:
            self.assertNotIn(hidden.pk, search(search_fields=field))

        # Combined with a valid field: the non-searchable field is ignored
        self.assertNotIn(hidden.pk, search(search_fields='name,link'))

        # Lookup prefixes cannot be used to alter the type of lookup performed
        for field in ['^name', '=name', '$name', '@name']:
            self.assertNotIn(hidden.pk, search(search_fields=f'{field},link'))

    def test_search_fields_metadata(self):
        """Test that the searchable fields are exposed via the OPTIONS endpoint."""
        from part.api import PartList

        response = self.options(reverse('api-part-list'), expected_code=200)

        fields = response.data['search_fields']
        names = [field['name'] for field in fields]

        # Lookup prefixes are not exposed
        self.assertEqual(
            names, [name.lstrip('^=@$') for name in PartList.search_fields]
        )

        labels = {field['name']: field['label'] for field in fields}

        self.assertEqual(labels['name'], 'Name')
        self.assertEqual(labels['description'], 'Description')
        self.assertEqual(labels['category__name'], 'Category / Name')

        # Labels are translated based on the language of the request
        response = self.options(
            reverse('api-part-list'),
            headers={'Accept-Language': 'de'},
            expected_code=200,
        )

        labels = {
            field['name']: field['label'] for field in response.data['search_fields']
        }

        self.assertEqual(labels['description'], 'Beschreibung')
        self.assertEqual(labels['category__name'], 'Kategorie / Name')

        # A distant related field, spanning multiple models
        labels = {
            field['name']: field['label']
            for field in self.options(reverse('api-bom-list'), expected_code=200).data[
                'search_fields'
            ]
        }

        self.assertEqual(
            labels['sub_part__category__name'], 'Sub part / Category / Name'
        )

        response = self.options(
            reverse('api-bom-list'),
            headers={'Accept-Language': 'de'},
            expected_code=200,
        )

        labels = {
            field['name']: field['label'] for field in response.data['search_fields']
        }

        self.assertEqual(
            labels['sub_part__category__name'],
            'Untergeordnetes Teil / Kategorie / Name',
        )

        # A detail endpoint does not provide search information
        response = self.options(
            reverse('api-part-detail', kwargs={'pk': 1}), expected_code=200
        )
        self.assertNotIn('search_fields', response.data)

    def test_search_notes_distinct(self):
        """Test that search_notes does not return duplicate results for multi-note instances.

        notes_list__content traverses a reverse one-to-many relation (an instance can have
        multiple notes) - without deduplicating the queryset, an instance with 2+ matching
        notes is returned once per matching note instead of once overall.
        """
        from build.models import Build
        from common.models import Note

        SEARCH_TERM = 'multi note match'

        build = Build.objects.first()
        content_type = build.get_content_type()

        # Two separate notes on the same build, both matching the search term
        Note.objects.create(
            content=f'<p>first {SEARCH_TERM}</p>',
            model_id=build.id,
            model_type=content_type,
        )
        Note.objects.create(
            content=f'<p>second {SEARCH_TERM}</p>',
            model_id=build.id,
            model_type=content_type,
        )

        response = self.post(
            reverse('api-search'),
            {'search': SEARCH_TERM, 'limit': 10, 'search_notes': True, 'build': {}},
            expected_code=200,
        )

        # The build must be returned exactly once, not once per matching note
        self.assertEqual(response.data['build']['count'], 1)
        self.assertEqual(len(response.data['build']['results']), 1)

    def test_permissions(self):
        """Test that users with insufficient permissions are handled correctly."""
        # First, remove all roles
        for ruleset in self.group.rule_sets.all():
            ruleset.can_view = False
            ruleset.can_change = False
            ruleset.can_delete = False
            ruleset.can_add = False
            ruleset.save()

        models = [
            'build',
            'company',
            'manufacturerpart',
            'supplierpart',
            'part',
            'partcategory',
            'purchaseorder',
            'stockitem',
            'stocklocation',
            'salesorder',
        ]

        query = {'search': 'c', 'limit': 3}

        for mdl in models:
            query[mdl] = {}

        response = self.post(reverse('api-search'), query, expected_code=200)

        # Check for 'permission denied' error
        for mdl in models:
            self.assertEqual(
                response.data[mdl]['error'],
                'User does not have permission to view this model',
            )

        # Assign view roles for some parts
        self.assignRole('build.view')
        self.assignRole('part.view')

        response = self.post(reverse('api-search'), query, expected_code=200)

        # Check for expected results, based on permissions
        # We expect results to be returned for the following model types
        has_permission = [
            'build',
            'manufacturerpart',
            'supplierpart',
            'part',
            'partcategory',
            'stocklocation',
            'stockitem',
        ]

        for mdl in models:
            result = response.data[mdl]
            if mdl in has_permission:
                self.assertIn('count', result)
            else:
                self.assertIn('error', result)
                self.assertEqual(
                    result['error'], 'User does not have permission to view this model'
                )


class GeneralApiTests(InvenTreeAPITestCase):
    """Tests for various api endpoints."""

    def test_api_version(self):
        """Test that the API text is correct."""
        url = reverse('api-version-text')
        response = self.get(url, format='json')
        data = response.json()

        self.assertEqual(len(data), 10)

        response = self.get(reverse('api-version')).json()
        self.assertIn('version', response)
        self.assertIn('dev', response)
        self.assertIn('up_to_date', response)

    def test_inventree_api_text_fnc(self):
        """Test that the inventreeApiText function works expected."""
        latest_version = f'v{INVENTREE_API_VERSION}'

        # Normal run
        resp = inventreeApiText()
        self.assertEqual(len(resp), 10)
        self.assertIn(latest_version, resp)

        # More responses
        resp = inventreeApiText(20)
        self.assertEqual(len(resp), 20)
        self.assertIn(latest_version, resp)

        # Specific version
        resp = inventreeApiText(start_version=5)
        self.assertEqual(list(resp)[0], 'v5')
        self.assertEqual(list(resp)[-1], 'v14')

    def test_parse_version_text_fnc(self):
        """Test that api version text is correctly parsed."""
        resp = parse_version_text()

        latest_version = INVENTREE_API_VERSION
        self.assertTrue(resp[f'v{latest_version}']['latest'])

        # All fields except github link should exist for every version
        latest_count = 0
        for k, v in resp.items():
            self.assertEqual('v', k[0], f'Version should start with v: {k}')
            self.assertEqual(k, v['version'])
            self.assertGreater(len(v['date']), 0, f'Date is missing from {v}')
            self.assertGreater(len(v['text']), 0, f'Text is missing from {v}')
            self.assertIsNotNone(v['latest'])
            latest_count = latest_count + (1 if v['latest'] else 0)
        self.assertEqual(1, latest_count, 'Should have a single version marked latest')

        # Check that all texts are parsed: v1 and v2 are missing
        self.assertEqual(len(resp), INVENTREE_API_VERSION - 2)

    def test_api_license(self):
        """Test that the license endpoint is working."""
        response = self.get(reverse('api-license')).json()
        self.assertIn('backend', response)
        self.assertIn('frontend', response)

        # Various problem cases
        # File does not exist
        with self.assertLogs(logger='inventree', level='ERROR') as log:
            respo = read_license_file(Path('does not exsist'))
            self.assertEqual(respo, [])

            self.assertIn('License file not found at', str(log.output))

        with TemporaryDirectory() as tmp:
            sample_file = Path(tmp, 'temp.txt')
            sample_file.write_text('abc', 'utf-8')

            # File is not a json
            with self.assertLogs(logger='inventree', level='ERROR') as log:
                respo = read_license_file(sample_file)
                self.assertEqual(respo, [])

                self.assertIn('Failed to parse license file', str(log.output))

    @override_settings(LANGUAGE_CODE='en')
    def test_regional_locale_info(self):
        """Anonymous clients can discover formatting independently of language."""
        from common.settings import set_global_setting

        set_global_setting('REGIONAL_LOCALE', 'en-NL')
        self.client.logout()
        data = self.client.get(reverse('api-inventree-info')).json()
        self.assertEqual(data['default_locale'], 'en')
        self.assertEqual(data['default_regional_locale'], 'en-NL')
        self.assertEqual(data['regional_locale_info']['first_day'], 1)

    def test_info_view(self):
        """Test that we can read the 'info-view' endpoint."""
        from plugin import PluginMixinEnum, registry
        from plugin.models import PluginConfig

        self.ensurePluginsLoaded()

        url = reverse('api-inventree-info')

        response = self.get(url, max_query_count=20, expected_code=200)

        data = response.json()
        self.assertIn('server', data)
        self.assertIn('version', data)
        self.assertIn('instance', data)

        self.assertEqual('InvenTree', data['server'])
        self.assertFalse(data['system_state']['basic_auth_enabled'])

        with override_settings(BASIC_AUTH_ENABLED=True):
            data = self.get(url, max_query_count=20).json()
            self.assertTrue(data['system_state']['basic_auth_enabled'])

        # Test with token
        token = self.get(url=reverse('api-token'), max_query_count=40).data['token']
        self.client.logout()

        # Anon
        response = self.get(url, max_query_count=20)
        data = response.json()
        self.assertEqual(data['database'], None)
        self.assertIsNotNone(data.get('active_plugins'))

        # Staff
        response = self.get(
            url, headers={'Authorization': f'Token {token}'}, max_query_count=40
        )
        self.assertIsNotNone(data.get('active_plugins'))
        self.assertGreater(len(response.json()['database']), 4)

        data = response.json()

        # Check for active plugin list
        self.assertIn('active_plugins', data)
        plugins = data['active_plugins']

        # Check that all active plugins are listed
        N = len(plugins)
        self.assertGreater(N, 0, 'No active plugins found')
        self.assertLess(N, PluginConfig.objects.count(), 'Too many plugins found')
        self.assertEqual(
            N,
            len(registry.with_mixin(PluginMixinEnum.BASE, active=True)),
            'Incorrect number of active plugins found',
        )

        keys = [plugin['slug'] for plugin in plugins]

        self.assertIn('bom-exporter', keys)
        self.assertIn('inventree-ui-notification', keys)
        self.assertIn('inventreelabel', keys)

    def test_info_view_link(self):
        """Test the link proof in the 'info-view' endpoint."""
        instance_id = 'c0ffee00-1234-4abc-8def-0123456789ab'
        set_global_setting('INVENTREE_INSTANCE_ID', instance_id)
        self.client.logout()
        url = reverse('api-inventree-info')

        prk = hmac.new(b'\x00' * 32, instance_id.encode(), hashlib.sha256).digest()
        key = hmac.new(prk, b'inventree-link-v1\x01', hashlib.sha256).digest()
        expected = hmac.new(key, b'2026-10abc_DEF-123', hashlib.sha256).hexdigest()
        self.assertEqual(expected[:32], '301acdcf01baec22a4f2f5391a55d002')

        # overwrite time
        with mock.patch('InvenTree.proof.dt', wraps=datetime) as mock_dt:
            mock_dt.now.return_value = datetime(2026, 10, 14, tzinfo=timezone.utc)
            response = self.client.get(url, {'link_nonce': 'abc_DEF-123'})

        data = response.json()
        self.assertEqual(data['link'], expected[:32])
        self.assertIsNone(data['id'])
        self.assertNotIn(instance_id, response.content.decode())

        self.assertNotIn('link', self.client.get(url).json())

        set_global_setting('INVENTREE_LINK_PROOF', False)
        response_data = self.client.get(url, {'link_nonce': 'abc'}).json()
        self.assertIsNone(response_data['link'])

    def test_magic_link_enabled(self):
        """Test that the magic link state is available to the (unauthenticated) login page."""
        self.client.logout()
        url = reverse('api-inventree-info')

        for enabled in [True, False]:
            with override_settings(MAGIC_LINK_ENABLED=enabled):
                data = self.client.get(url).json()
                self.assertIs(data['settings']['magic_link_enabled'], enabled)

    def test_link_proof(self):
        """Test the link proof helper."""
        set_global_setting('INVENTREE_INSTANCE_ID', 'abc')

        # overwrite time
        with mock.patch('InvenTree.proof.dt', wraps=datetime) as mock_dt:
            mock_dt.now.return_value = datetime(2026, 10, 1, tzinfo=timezone.utc)
            link = calculate_proof('nonce')
            self.assertEqual(len(link), 32)
            self.assertEqual(link, calculate_proof('nonce'))
            self.assertNotEqual(link, calculate_proof('other'))
            self.assertIsNotNone(calculate_proof('a' * 64))

            # broken data scenarios
            for nonce in [None, '', 'a' * 65, 'a.b', 'a b', 'abc\n', '\u00e4']:
                self.assertIsNone(calculate_proof(nonce), nonce)

            with in_env_context({'INVENTREE_LINK_PROOF': 'False'}):
                self.assertIsNone(calculate_proof('nonce'))

            mock_dt.now.return_value = datetime(2026, 11, 1, tzinfo=timezone.utc)
            self.assertNotEqual(link, calculate_proof('nonce'))

        # missing id is not created; proof is not provided
        InvenTreeSetting.objects.filter(key='INVENTREE_INSTANCE_ID').delete()
        cache.clear()
        self.assertIsNone(calculate_proof('nonce'))
        self.assertFalse(
            InvenTreeSetting.objects.filter(key='INVENTREE_INSTANCE_ID').exists()
        )

    def test_generic_metadata_lookup_field_injection(self):
        """The generic metadata endpoint must not accept arbitrary lookup expressions.

        Regression test for a vulnerability where 'lookup_field' was passed
        straight from the URL into the ORM (e.g. 'key__regex'), letting an
        unprivileged user turn distinguishable 403 / 404 / 500 responses into
        an oracle to recover another user's raw API token, byte by byte.
        """
        victim = get_user_model().objects.create_user(
            username='metadata_victim', password='hunter2', email='victim@example.org'
        )
        token = ApiToken.objects.create(user=victim)

        def lookup_url(model, lookup_field, lookup_value):
            return reverse(
                'api-generic-metadata',
                kwargs={
                    'model': model,
                    'lookup_field': lookup_field,
                    'lookup_value': lookup_value,
                },
            )

        # A pattern which *would* match the victim's token if 'key__regex'
        # were actually applied as a regex filter against ApiToken.key
        matching_pattern = f'^{token.key}$'
        non_matching_pattern = '^this-will-never-match-anything$'

        responses = set()

        for pattern in (matching_pattern, non_matching_pattern):
            for lookup_field in ('key__regex', 'key__contains', 'key__startswith'):
                response = self.get(
                    lookup_url('apitoken', lookup_field, pattern), expected_code=400
                )
                self.assertIn('Invalid lookup field', str(response.data))
                responses.add(response.status_code)

        # Matching and non-matching patterns must be indistinguishable
        self.assertEqual(len(responses), 1)

        # The exact-match 'key' lookup stays permitted (used elsewhere, e.g.
        # by plugin config lookups) - a non-admin still can't read another
        # user's token metadata through it, since object permissions apply.
        self.get(lookup_url('apitoken', 'key', token.key), expected_code=403)

        # Not apitoken-specific: any model/lookup-type combination outside
        # the allow-list is rejected the same way.
        response = self.get(
            lookup_url('user', 'password__startswith', 'x'), expected_code=400
        )
        self.assertIn('Invalid lookup field', str(response.data))


class RolePermissionCoverageTests(TestCase):
    """Ensure that API endpoints do not bypass the RolePermission check."""

    def test_views_have_role(self):
        """Every view using RolePermission must resolve a model or role.

        Views whose serializer has no Meta.model (e.g. action endpoints backed by
        a plain Serializer) cannot be mapped to a role. RolePermission denies
        access to such views (for non-superusers), so they must declare
        'role_required' explicitly.

        This applies to read-only views as well as write views.
        """
        from django.urls import URLPattern, URLResolver, get_resolver

        from rest_framework.views import APIView

        from InvenTree.permissions import RolePermission, get_model_for_view

        offenders = set()

        def walk(patterns):
            for entry in patterns:
                if isinstance(entry, URLResolver):
                    walk(entry.url_patterns)
                    continue

                if not isinstance(entry, URLPattern):
                    continue

                cls = getattr(entry.callback, 'view_class', None) or getattr(
                    entry.callback, 'cls', None
                )

                if not cls or not issubclass(cls, APIView):
                    continue

                # ViewSet actions may override class attributes (e.g. serializer_class)
                initkwargs = getattr(entry.callback, 'initkwargs', {})

                permission_classes = initkwargs.get(
                    'permission_classes', cls.permission_classes
                )

                if not any(issubclass(pc, RolePermission) for pc in permission_classes):
                    continue

                if initkwargs.get('role_required', getattr(cls, 'role_required', None)):
                    continue

                view = cls(**initkwargs)
                view.request = None
                view.kwargs = {}
                view.format_kwarg = None

                try:
                    if get_model_for_view(view) is not None:
                        continue
                except AttributeError:
                    pass
                except Exception:
                    # Model cannot be determined without a real request
                    continue

                name = f'{cls.__module__}.{cls.__name__}'

                if actions := getattr(entry.callback, 'actions', None):
                    name += f' ({", ".join(sorted(actions.values()))})'

                offenders.add(name)

        walk(get_resolver().url_patterns)

        self.assertEqual(
            sorted(offenders),
            [],
            'API views must define role_required when no model can be determined',
        )


class RolePermissionFailClosedTests(InvenTreeTestCase):
    """RolePermission denies access when the required role cannot be determined."""

    roles = []

    def check(self, view_class, user=None, method='get'):
        """Return the result of RolePermission.has_permission for the given view."""
        from rest_framework.request import Request
        from rest_framework.test import APIRequestFactory

        from InvenTree.permissions import RolePermission

        request = Request(getattr(APIRequestFactory(), method)('/api/test/'))

        # Mark the request as authenticated (session-style) for the given user
        request.user = user or self.user
        request._authenticator = None

        view = view_class()
        view.kwargs = {}

        return RolePermission().has_permission(request, view)

    def test_fail_closed(self):
        """A view without a model or role_required is denied for normal users."""
        from rest_framework import serializers
        from rest_framework.generics import GenericAPIView

        from part.models import Part

        class PlainSerializer(serializers.Serializer):
            """Serializer without a Meta.model."""

            value = serializers.IntegerField()

        class ModelSerializer(serializers.ModelSerializer):
            """Serializer with a Meta.model."""

            class Meta:
                model = Part
                fields = ['pk']

        class PlainView(GenericAPIView):
            serializer_class = PlainSerializer

        class NoneModelView(GenericAPIView):
            serializer_class = PlainSerializer

            def get_permission_model(self):
                return None

        class RoleView(GenericAPIView):
            serializer_class = PlainSerializer
            role_required = 'part'

        class ModelView(GenericAPIView):
            serializer_class = ModelSerializer

        # Ensure the test user is a normal (non-superuser) account
        self.user.is_superuser = False
        self.user.is_staff = False
        self.user.save()

        # No model can be determined: denied for all request methods
        for view_class in [PlainView, NoneModelView]:
            for method in ['get', 'post', 'patch', 'delete']:
                self.assertFalse(self.check(view_class, method=method))

        # Without roles, explicit role and model views are also denied
        self.assertFalse(self.check(RoleView))
        self.assertFalse(self.check(ModelView))

        # With the 'part.view' role, explicit role and model views are allowed
        self.assignRole('part.view')

        self.assertTrue(self.check(RoleView))
        self.assertTrue(self.check(ModelView))

        # ... but a view without a model is still denied
        self.assertFalse(self.check(PlainView))

        # Superusers bypass the role check entirely
        superuser = get_user_model().objects.create_user(
            username='fail_closed_admin', password='password', is_superuser=True
        )

        self.assertTrue(self.check(PlainView, user=superuser))
