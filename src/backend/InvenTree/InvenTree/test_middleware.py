"""Tests for middleware functions."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.http import Http404, HttpRequest
from django.urls import reverse

from error_report.models import Error

from InvenTree.exceptions import log_error
from InvenTree.helpers_mfa import get_codes
from InvenTree.unit_test import InvenTreeTestCase
from users.models import ApiToken


class MiddlewareTests(InvenTreeTestCase):
    """Test for middleware functions."""

    def check_path(self, url, code=200, auth_header=None, **kwargs):
        """Helper function to run a request."""
        headers = {'accept': 'application/json'}
        if auth_header:
            headers['Authorization'] = auth_header
        response = self.client.get(url, headers=headers, **kwargs)
        self.assertEqual(response.status_code, code)
        return response

    def test_AuthRequiredMiddleware(self):
        """Test the auth middleware."""
        # test that /api/ routes go through
        self.check_path(reverse('api-inventree-info'))

        # logout
        self.client.logout()

        # check that account things are rereouted
        self.check_path(reverse('account_login'), 302)

        # check that frontend code is redirected to login
        response = self.check_path(reverse('index'), 302)
        self.assertEqual(response.url, '/accounts/login/?next=/')

    def test_Check2FAMiddleware(self):
        """Test the 2FA middleware."""
        url = reverse('api-part-list')

        self.assignRole(role='part.view', group=self.group)
        # Ensure that normal access works with mfa enabled
        with self.settings(MFA_ENABLED=True):
            self.check_path(url)
        # Ensure that normal access works with mfa disabled
        with self.settings(MFA_ENABLED=False):
            self.check_path(url)

        # Now enforce MFA for the user
        with self.settings(MFA_ENABLED=True) and patch.dict(
            'os.environ', {'INVENTREE_LOGIN_ENFORCE_MFA': 'True'}
        ):
            # Enforced but not logged in via mfa -> should give 403
            response = self.check_path(url, 401)
            self.assertContains(
                response,
                'You must enable two-factor authentication before doing anything else.',
                status_code=401,
            )

            # Register a token and try again
            rc_codes = get_codes(self.user)[1]
            self.client.logout()
            # Login step 1
            self.client.post(
                reverse('browser:account:login'),
                {'username': self.username, 'password': self.password},
                content_type='application/json',
            )
            # Login step 2
            self.client.post(
                reverse('browser:mfa:authenticate'),
                {'code': rc_codes[0]},
                expected_code=401,
                content_type='application/json',
            )
            rsp3 = self.client.post(
                reverse('browser:mfa:trust'),
                {'trust': False},
                expected_code=200,
                content_type='application/json',
            )
            self.assertEqual(rsp3.status_code, 200)
            self.check_path(url)

    def mfa_login(self, user, password, secret, trust):
        """Log in through the headless flow, completing TOTP and the trust stage."""
        import time

        from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value

        self.client.post(
            reverse('browser:account:login'),
            {'username': user.username, 'password': password},
            content_type='application/json',
        )
        code = format_hotp_value(hotp_value(secret, int(time.time()) // 30))
        self.client.post(
            reverse('browser:mfa:authenticate'),
            {'code': code},
            content_type='application/json',
        )
        response = self.client.post(
            reverse('browser:mfa:trust'),
            {'trust': trust},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200, response.content)

    def logout_keep_trust(self):
        """Log out, but keep the trust cookie - as a real browser does."""
        trusted = self.client.cookies['mfa_trusted'].value
        self.client.logout()
        self.client.cookies['mfa_trusted'] = trusted
        return trusted

    def test_Check2FAMiddleware_trusted_browser(self):
        """A login from a trusted browser satisfies enforced MFA (#13480)."""
        from allauth.mfa.models import Authenticator
        from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret

        url = reverse('api-part-list')
        self.assignRole(role='part.view', group=self.group)

        secret = generate_totp_secret()
        TOTP.activate(self.user, secret)

        # Trust this browser while MFA is not enforced
        self.client.logout()
        self.mfa_login(self.user, self.password, secret, trust=True)
        self.check_path(url)
        trusted = self.logout_keep_trust()

        with patch.dict('os.environ', {'INVENTREE_LOGIN_ENFORCE_MFA': 'True'}):
            # Password login - allauth skips the MFA stage for the trusted browser
            response = self.client.post(
                reverse('browser:account:login'),
                {'username': self.username, 'password': self.password},
                content_type='application/json',
            )
            self.assertEqual(response.status_code, 200, response.content)
            self.check_path(url)

            # Without the trust cookie, the session no longer counts as MFA
            del self.client.cookies['mfa_trusted']
            response = self.check_path(url, 401)
            self.assertContains(response, 'mfa_register', status_code=401)

            # A trust cookie issued for an older authenticator setup is not accepted
            self.client.cookies['mfa_trusted'] = trusted
            self.check_path(url)
            Authenticator.objects.filter(user=self.user).delete()
            TOTP.activate(self.user, generate_totp_secret())
            response = self.check_path(url, 401)
            self.assertContains(response, 'mfa_register', status_code=401)

        # A trust cookie belonging to another user is not accepted
        other = User.objects.create_user(username='other', password='password')
        other_secret = generate_totp_secret()
        TOTP.activate(other, other_secret)
        self.client.logout()
        self.mfa_login(other, 'password', other_secret, trust=True)
        other_trusted = self.logout_keep_trust()

        new_secret = generate_totp_secret()
        Authenticator.objects.filter(user=self.user).delete()
        TOTP.activate(self.user, new_secret)
        self.mfa_login(self.user, self.password, new_secret, trust=False)

        with patch.dict('os.environ', {'INVENTREE_LOGIN_ENFORCE_MFA': 'True'}):
            self.check_path(url)  # logged in via MFA

            # Drop the MFA record from the session, leaving only the foreign cookie
            session = self.client.session
            session['account_authentication_methods'] = [
                r
                for r in session.get('account_authentication_methods', [])
                if r.get('method') != 'mfa'
            ]
            session.save()
            self.client.cookies['mfa_trusted'] = other_trusted
            response = self.check_path(url, 401)
            self.assertContains(response, 'mfa_register', status_code=401)

    def test_Check2FAMiddleware_token(self):
        """Test that no API token can be generated before MFA is set up, if MFA is enforced."""
        url = reverse('api-token')

        with patch.dict('os.environ', {'INVENTREE_LOGIN_ENFORCE_MFA': 'True'}):
            response = self.check_path(url, 401)
            self.assertContains(
                response,
                'You must enable two-factor authentication before doing anything else.',
                status_code=401,
            )

        # Not enforced - token can be generated
        self.check_path(url)

    def test_Check2FAMiddleware_token_header(self):
        """Test that a token header only bypasses MFA if it validly authenticates the same user."""
        target = reverse('api-license')
        token_url = reverse('api-token')

        other_user = User.objects.create_user(username='other', password='password')
        other_token = ApiToken.objects.create(user=other_user, name='other').token

        with patch.dict('os.environ', {'INVENTREE_LOGIN_ENFORCE_MFA': 'True'}):
            for header in [
                'Bearer junk',
                'token: junk',
                'Token junk',
                f'Token {other_token}',
                f'Bearer {other_token}',
            ]:
                response = self.check_path(target, 401, auth_header=header)
                self.assertContains(response, 'mfa_register', status_code=401)

                # Token issuance must not be reachable either
                response = self.check_path(token_url, 401, auth_header=header)
                self.assertContains(response, 'mfa_register', status_code=401)

            self.assertFalse(ApiToken.objects.filter(user=self.user).exists())

    def test_token_auth_mfa_enforced(self):
        """Test that tokens of users without MFA are refused while MFA is enforced."""
        api_target = reverse('api-license')
        target = reverse('auth-check')

        raw_token = ApiToken.objects.create(user=self.user, name='mfa-test').token
        self.client.logout()

        self.check_path(api_target, auth_header=f'Token {raw_token}')
        self.check_path(target, auth_header=f'Token {raw_token}')

        with patch.dict('os.environ', {'INVENTREE_LOGIN_ENFORCE_MFA': 'True'}):
            # User has no MFA set up - token is refused
            response = self.check_path(
                api_target, 401, auth_header=f'Token {raw_token}'
            )
            self.assertContains(
                response,
                'Multi-factor authentication must be enabled for this account',
                status_code=401,
            )
            self.check_path(target, 401, auth_header=f'Token {raw_token}')

            # User sets up MFA - token works again
            get_codes(self.user)
            self.check_path(api_target, auth_header=f'Token {raw_token}')
            self.check_path(target, auth_header=f'Token {raw_token}')

    def test_token_auth(self):
        """Test auth with token auth."""
        target = reverse('api-license')

        # get token
        response = self.client.get(reverse('api-token'), format='json', data={})
        token = response.data['token']

        # logout
        self.client.logout()
        # this should raise a 401

        self.check_path(target, 401)

        # Request with broken token
        self.check_path(target, 401, auth_header='Token abcd123')

        # should still fail without token
        self.check_path(target, 401)

        # request with token - should work
        self.check_path(target, auth_header=f'Token {token}')

        # Request something that is not on the API - should still work
        self.check_path(reverse('auth-check'), auth_header=f'Token {token}')

    def test_token_auth_inactive_user(self):
        """Tokens for inactive users, or revoked tokens, must be rejected outside the API."""
        target = reverse('auth-check')

        token = ApiToken.objects.create(user=self.user, name='middleware-test')
        raw_token = token.token
        self.client.logout()

        self.check_path(target, auth_header=f'Token {raw_token}')

        # Inactive users are rejected
        self.user.is_active = False
        self.user.save()
        self.check_path(target, 401, auth_header=f'Token {raw_token}')
        self.user.is_active = True
        self.user.save()

        # Revoked tokens are rejected
        token.revoked = True
        token.save()
        self.check_path(target, 401, auth_header=f'Token {raw_token}')

    def test_token_auth_rejection_logged(self):
        """Rejected tokens are logged (sanitized) along with the reason."""
        target = reverse('auth-check')

        token = ApiToken.objects.create(user=self.user, name='log-test')
        raw_token = token.token
        token.revoked = True
        token.save()
        self.client.logout()

        with self.assertLogs('inventree', level='WARNING') as captured:
            self.check_path(target, 401, auth_header=f'Token {raw_token}')

        output = '\n'.join(captured.output)
        self.assertIn('Access denied for token', output)
        self.assertIn('Token has been revoked', output)
        # The secret must not appear in the logs
        self.assertNotIn(raw_token, output)

        with self.assertLogs('inventree', level='WARNING') as captured:
            self.check_path(
                target, 401, auth_header='Token inv-unknown-token-value-0123456789'
            )

        self.assertIn('Invalid token', '\n'.join(captured.output))

    def test_token_auth_case(self):
        """The auth scheme is case-insensitive, but the token value is not."""
        target = reverse('auth-check')

        raw_token = ApiToken.objects.create(user=self.user, name='case-test').token
        self.client.logout()

        for scheme in ['Token', 'TOKEN', 'token', 'bearer', 'Bearer:']:
            self.check_path(target, auth_header=f'{scheme} {raw_token}')

        self.check_path(target, 401, auth_header=f'Token {raw_token.upper()}')

        # A (legacy) mixed-case key must not be lowercased before lookup
        key = 'inv-' + 'AbCdEf0123456789' * 2
        ApiToken.objects.create(user=self.user, name='legacy', key=key)
        self.check_path(target, auth_header=f'Token {key}')

    def test_info_view_inactive_staff(self):
        """InfoView must not treat a token for an inactive staff user as staff."""
        self.user.is_staff = True
        self.user.save()

        raw_token = ApiToken.objects.create(user=self.user, name='info-test').token
        self.client.logout()

        # Use the 'Bearer' scheme, so that DRF token auth does not handle the request,
        # and InfoView falls back to its own token check
        url = reverse('api-inventree-info')
        response = self.check_path(url, auth_header=f'Bearer {raw_token}')
        self.assertIsNotNone(response.json()['database'])

        self.user.is_active = False
        self.user.save()
        response = self.check_path(url, auth_header=f'Bearer {raw_token}')
        self.assertIsNone(response.json()['database'])

    def test_error_exceptions(self):
        """Test that ignored errors are not logged."""
        self.assignRole('part.view')

        def check(excpected_nbr=0):
            # Check that errors are empty
            errors = Error.objects.all()
            self.assertEqual(len(errors), excpected_nbr)

        # Test normal setup
        check()
        response = self.client.get(reverse('api-part-detail', kwargs={'pk': 9999}))
        self.assertEqual(response.status_code, 404)
        check()

        # Test manual logging
        try:
            raise Http404
        except Http404:
            log_error('testpath')

        # Test setup without ignored errors
        with self.settings(IGNORED_ERRORS=[]):
            try:
                raise Http404
            except Http404:
                log_error('testpath')
            check(1)

    def do_positive_test(self, response):
        """Helper function to check for positive test results."""
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'INVE-E7')
        self.assertContains(response, 'window.INVENTREE_SETTINGS')

    def test_log_error_null_bytes(self):
        """NUL bytes must be escaped by log_error, as PostgreSQL cannot store them."""
        Error.objects.all().delete()

        try:
            raise ValueError('bad\x00value')
        except ValueError:
            log_error('test\x00path')

        # Explicitly provided values must also be escaped
        log_error(
            'test', error_name='na\x00me', error_info='in\x00fo', error_data='da\x00ta'
        )

        errors = list(Error.objects.order_by('pk'))
        self.assertEqual(len(errors), 2)

        self.assertEqual(errors[0].path, 'test\\x00path')
        self.assertEqual(errors[0].kind, 'ValueError')
        self.assertEqual(errors[0].info, 'bad\\x00value')
        self.assertIn('Traceback', errors[0].data)
        self.assertNotIn('\x00', errors[0].data)

        self.assertEqual(errors[1].kind, 'na\\x00me')
        self.assertEqual(errors[1].info, 'in\\x00fo')
        self.assertEqual(errors[1].data, 'da\\x00ta')

    def test_null_byte_in_path(self):
        """Any request with a NUL byte in the URL path must be rejected with a 400 error."""
        task_id = 'd51fea6314974bb6877ba47b52839c27'
        task_url = reverse('api-task-detail', kwargs={'task_id': task_id})

        # Without the NUL byte, the request reaches the view
        self.check_path(task_url, 404)

        for url in [
            task_url.replace(task_id, f'{task_id}%00'),
            '/api/metadata/part/name/abc%00/',
            '/api/part/%00/',
            '/web/%00',
        ]:
            with self.subTest(url=url):
                response = self.check_path(url, 400)
                self.assertIn('Null characters', response.json()['detail'])

        # The check also applies to other methods, and unauthenticated requests
        self.client.logout()
        response = self.client.post(task_url.replace(task_id, '%00'))
        self.assertEqual(response.status_code, 400)

    def test_site_url_checks(self):
        """Test that the site URL check is correctly working."""
        # simple setup
        with self.settings(
            SITE_URL='http://testserver', CSRF_TRUSTED_ORIGINS=['http://testserver']
        ):
            response = self.client.get(reverse('web'))
            self.do_positive_test(response)

        # simple setup with wildcard
        with self.settings(
            SITE_URL='http://testserver', CSRF_TRUSTED_ORIGINS=['http://*.testserver']
        ):
            response = self.client.get(reverse('web'))
            self.do_positive_test(response)

    def test_site_lax_protocol(self):
        """Test that the site URL check is correctly working with/without lax protocol check."""
        # Test that a completely different host fails
        # (host must pass ALLOWED_HOSTS to reach the site URL check)
        with self.settings(
            SITE_URL='https://testserver',
            CSRF_TRUSTED_ORIGINS=['https://testserver'],
            ALLOWED_HOSTS=['testserver', 'otherhost.example.com'],
        ):
            response = self.client.get(
                reverse('web'), headers={'host': 'otherhost.example.com'}
            )
            self.assertContains(response, 'INVE-E7: The visited path', status_code=500)

        # A host not in ALLOWED_HOSTS is rejected by Django before the site URL check
        with self.settings(
            SITE_URL='https://testserver',
            CSRF_TRUSTED_ORIGINS=['https://testserver'],
            ALLOWED_HOSTS=['testserver'],
        ):
            response = self.client.get(
                reverse('web'), headers={'host': 'otherhost.example.com'}
            )
            self.assertEqual(response.status_code, 400)

        # Simple setup with proxy
        with self.settings(
            SITE_URL='https://testserver', CSRF_TRUSTED_ORIGINS=['https://testserver']
        ):
            response = self.client.get(reverse('web'))
            self.do_positive_test(response)

        # No worky if strong security
        with self.settings(
            SITE_URL='https://testserver',
            CSRF_TRUSTED_ORIGINS=['https://testserver'],
            SITE_LAX_PROTOCOL_CHECK=False,
        ):
            response = self.client.get(reverse('web'))
            self.assertContains(response, 'INVE-E7: The visited path', status_code=500)

    def test_site_url_port(self):
        """URL checks with different ports."""
        with self.settings(
            SITE_URL='https://testserver:8000',
            CSRF_TRUSTED_ORIGINS=['https://testserver:8000'],
        ):
            response = self.client.get(
                reverse('web'), headers={'host': 'testserver:8008'}
            )
            self.do_positive_test(response)

        # Try again with strict protocol check
        with self.settings(
            SITE_URL='https://testserver:8000',
            CSRF_TRUSTED_ORIGINS=['https://testserver:8000'],
            SITE_LAX_PROTOCOL_CHECK=False,
        ):
            response = self.client.get(
                reverse('web'), headers={'host': 'testserver:8008'}
            )
            self.assertContains(response, 'INVE-E7: The visited path', status_code=500)

    def test_site_url_checks_multi(self):
        """Test that the site URL check is correctly working in a multi-site setup."""
        # multi-site setup with trusted origins
        with self.settings(
            SITE_URL='https://testserver.example.com',
            CSRF_TRUSTED_ORIGINS=[
                'http://testserver',
                'https://testserver.example.com',
            ],
            # Hosts must pass ALLOWED_HOSTS to reach the site URL check
            ALLOWED_HOSTS=['testserver', '.example.com'],
        ):
            # this will run with testserver as host by default
            response = self.client.get(reverse('web'))
            self.do_positive_test(response)

            # Now test with the "outside" url name
            response = self.client.get(
                'https://testserver.example.com/web/',
                SERVER_NAME='testserver.example.com',
            )
            self.do_positive_test(response)

            # A non-trusted origin must still fail in multi - origin setup
            response = self.client.get(
                'https://not-my-testserver.example.com/web/',
                SERVER_NAME='not-my-testserver.example.com',
            )
            self.assertEqual(response.status_code, 500)

            # Even if it is a subdomain
            response = self.client.get(
                'https://not-my.testserver.example.com/web/',
                SERVER_NAME='not-my.testserver.example.com',
            )
            self.assertEqual(response.status_code, 500)

    def test_site_url_checks_fails(self):
        """Test that the site URL check is correctly failing.

        Important for security.
        """
        # wrongly set but in debug -> is ignored
        with self.settings(SITE_URL='https://example.com', DEBUG=True):
            response = self.client.get(reverse('web'))
            self.do_positive_test(response)

        # wrongly set cors
        with self.settings(
            SITE_URL='http://testserver',
            CORS_ORIGIN_ALLOW_ALL=False,
            CSRF_TRUSTED_ORIGINS=['https://example.com'],
        ):
            response = self.client.get(reverse('web'))
            self.assertContains(
                response, 'is not in the TRUSTED_ORIGINS', status_code=500
            )
            self.assertNotContains(
                response, 'window.INVENTREE_SETTINGS', status_code=500
            )

        # wrongly set site URL
        with self.settings(
            SITE_URL='https://example.com',
            CSRF_TRUSTED_ORIGINS=['http://localhost:8000'],
        ):
            response = self.client.get(reverse('web'))
            self.assertContains(
                response,
                'INVE-E7: The visited path `http://testserver` ',
                status_code=500,
            )
            self.assertNotContains(
                response, 'window.INVENTREE_SETTINGS', status_code=500
            )

            # Check that the correct step triggers the error message
            self.assertContains(
                response,
                'INVE-E7: The visited path `http://testserver` does not match',
                status_code=500,
            )

    def test_csrf_failure(self):
        """Test the custom CSRF failure handler."""
        from InvenTree.middleware import csrf_failure

        EXPECTED_DETAIL = 'CSRF verification failed. Ensure INVENTREE_SITE_URL and INVENTREE_TRUSTED_ORIGINS are configured correctly.'

        def make_request(path, headers=None):
            request = HttpRequest()
            request.path = path
            request.META['SERVER_NAME'] = 'testserver'
            request.META['SERVER_PORT'] = '80'
            for key, value in (headers or {}).items():
                request.META[f'HTTP_{key.upper().replace("-", "_")}'] = value
            return request

        # API path -> JSON 403 with meaningful message, plus Django's own reason
        response = csrf_failure(
            make_request('/api/part/'), reason='origin check failed'
        )
        self.assertEqual(response.status_code, 403)
        import json

        data = json.loads(response.content)
        self.assertEqual(data['detail'], f'{EXPECTED_DETAIL} (origin check failed)')

        # allauth headless path -> JSON 403 (no reason supplied -> generic message only)
        response = csrf_failure(make_request('/_allauth/browser/v1/auth/login'))
        self.assertEqual(response.status_code, 403)
        data = json.loads(response.content)
        self.assertEqual(data['detail'], EXPECTED_DETAIL)

        # Accept: application/json header -> JSON 403
        response = csrf_failure(
            make_request('/some/other/path/', {'Accept': 'application/json'}),
            reason='origin check failed',
        )
        self.assertEqual(response.status_code, 403)
        data = json.loads(response.content)
        self.assertEqual(data['detail'], f'{EXPECTED_DETAIL} (origin check failed)')

        # Content-Type: application/json header -> JSON 403
        response = csrf_failure(
            make_request('/some/other/path/', {'Content-Type': 'application/json'}),
            reason='CSRF cookie not set.',
        )
        self.assertEqual(response.status_code, 403)
        data = json.loads(response.content)
        self.assertEqual(data['detail'], f'{EXPECTED_DETAIL} (CSRF cookie not set.)')

        # Plain browser request -> falls back to Django default CSRF page (403 HTML, not JSON)
        response = csrf_failure(make_request('/web/'), reason='origin check failed')
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(b'application/json', response.get('Content-Type', '').encode())


class CurrentRequestMiddlewareTests(InvenTreeTestCase):
    """Tests for the InvenTreeCurrentRequestMiddleware class."""

    def test_middleware_context(self):
        """The current request is tracked for the duration of the request only."""
        from django.test import RequestFactory

        from InvenTree.context import get_current_request, get_current_user
        from InvenTree.middleware import InvenTreeCurrentRequestMiddleware

        request = RequestFactory().get('/')
        request.user = self.user

        seen = {}

        def get_response(req):
            seen['request'] = get_current_request()
            seen['user'] = get_current_user()
            return 'response'

        middleware = InvenTreeCurrentRequestMiddleware(get_response)

        self.assertIsNone(get_current_request())
        self.assertEqual(middleware(request), 'response')
        self.assertIs(seen['request'], request)
        self.assertEqual(seen['user'], self.user)
        self.assertIsNone(get_current_request())

        # The context is cleared even if the view raises an exception
        def raise_error(req):
            raise ValueError('error')

        middleware = InvenTreeCurrentRequestMiddleware(raise_error)

        with self.assertRaises(ValueError):
            middleware(request)

        self.assertIsNone(get_current_request())

    def test_drf_authentication(self):
        """Users authenticated by DRF (e.g. API token) are resolved lazily."""
        from rest_framework.permissions import IsAuthenticated
        from rest_framework.response import Response
        from rest_framework.test import APIRequestFactory
        from rest_framework.views import APIView

        from InvenTree.context import get_current_user
        from InvenTree.middleware import InvenTreeCurrentRequestMiddleware

        class UserView(APIView):
            permission_classes = [IsAuthenticated]

            def get(self, request):
                user = get_current_user()
                return Response({'user': user.pk if user else None})

        token = ApiToken.objects.create(user=self.user, name='context-test').token
        request = APIRequestFactory().get('/', HTTP_AUTHORIZATION=f'Token {token}')

        middleware = InvenTreeCurrentRequestMiddleware(UserView.as_view())
        response = middleware(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['user'], self.user.pk)
