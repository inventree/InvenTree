"""Test the sso and auth module functionality."""

from unittest.mock import patch

from django.conf import settings as django_settings
from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import RequestFactory, override_settings
from django.test.testcases import TransactionTestCase
from django.urls import reverse

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount, SocialLogin

from common.models import InvenTreeSetting
from InvenTree import sso
from InvenTree.auth_overrides import CustomSocialAccountAdapter, RegistrationMixin
from InvenTree.unit_test import InvenTreeAPITestCase
from users.models import ApiToken


class Dummy:
    """Simulate super class of RegistrationMixin."""

    def save_user(self, _request, user: User, *args) -> User:
        """This method is only used that the super() call of RegistrationMixin does not fail."""
        return user


class MockRegistrationMixin(RegistrationMixin, Dummy):
    """Mocked implementation of the RegistrationMixin."""


class TestSsoGroupSync(TransactionTestCase):
    """Tests for the SSO group sync feature."""

    def setUp(self):
        """Construct sociallogin object for test cases."""
        # configure SSO
        InvenTreeSetting.set_setting('LOGIN_ENABLE_SSO_GROUP_SYNC', True)
        InvenTreeSetting.set_setting('SSO_GROUP_KEY', 'groups')
        InvenTreeSetting.set_setting(
            'SSO_GROUP_MAP', '{"idp_group": "inventree_group"}'
        )
        # configure sociallogin
        extra_data = {'userinfo': {'groups': ['idp_group']}}
        self.group = Group(name='inventree_group')
        self.group.save()
        # ensure default group exists
        user = User(username='testuser', first_name='Test', last_name='User')
        user.save()
        account = SocialAccount(user=user, extra_data=extra_data)
        self.sociallogin = SocialLogin(account=account)

    def test_group_added_to_user(self):
        """Check that a new SSO group is added to the user."""
        user: User = self.sociallogin.account.user
        assert user is not None
        self.assertEqual(user.groups.count(), 0)
        sso.ensure_sso_groups(None, self.sociallogin)
        self.assertEqual(user.groups.count(), 1)
        group = user.groups.first()
        assert group is not None
        self.assertEqual(group.name, 'inventree_group')

    def test_group_already_exists(self):
        """Check that existing SSO group is not modified."""
        user: User = self.sociallogin.account.user
        assert user is not None
        user.groups.add(self.group)
        self.assertEqual(user.groups.count(), 1)
        group = user.groups.first()
        assert group is not None
        self.assertEqual(group.name, 'inventree_group')
        sso.ensure_sso_groups(None, self.sociallogin)
        self.assertEqual(user.groups.count(), 1)
        group = user.groups.first()
        assert group is not None
        self.assertEqual(group.name, 'inventree_group')

    @override_settings(SSO_REMOVE_GROUPS=True)
    def test_remove_non_sso_group(self):
        """Check that any group not provided by IDP is removed."""
        user: User = self.sociallogin.account.user
        assert user is not None
        # group must be saved to database first
        group = Group(name='local_group')
        group.save()
        user.groups.add(group)
        self.assertEqual(user.groups.count(), 1)
        user_group = user.groups.first()
        assert user_group is not None
        self.assertEqual(user_group.name, 'local_group')
        sso.ensure_sso_groups(None, self.sociallogin)
        self.assertEqual(user.groups.count(), 1)
        user_group = user.groups.first()
        assert user_group is not None
        self.assertEqual(user_group.name, 'inventree_group')

    def test_override_default_group_with_sso_group(self):
        """The default group should be overridden if SSO groups are available."""
        user: User = self.sociallogin.account.user
        assert user is not None
        self.assertEqual(user.groups.count(), 0)
        Group(id=42, name='default_group').save()
        InvenTreeSetting.set_setting('SIGNUP_GROUP', 42)
        sso.ensure_sso_groups(None, self.sociallogin)
        MockRegistrationMixin().save_user(None, user, None)
        self.assertEqual(user.groups.count(), 1)
        group = user.groups.first()
        assert group is not None
        self.assertEqual(group.name, 'inventree_group')

    def test_default_group_without_sso_group(self):
        """If no SSO group is specified, the default group should be applied."""
        self.sociallogin.account.extra_data = {}
        user: User = self.sociallogin.account.user
        assert user is not None
        self.assertEqual(user.groups.count(), 0)
        Group(id=42, name='default_group').save()
        InvenTreeSetting.set_setting('SIGNUP_GROUP', 42)
        sso.ensure_sso_groups(None, self.sociallogin)
        MockRegistrationMixin().save_user(None, user, None)
        self.assertEqual(user.groups.count(), 1)
        group = user.groups.first()
        assert group is not None
        self.assertEqual(group.name, 'default_group')

    @override_settings(SSO_REMOVE_GROUPS=True)
    def test_remove_groups_overrides_default_group(self):
        """If no SSO group is specified, the default group should not be added if SSO_REMOVE_GROUPS=True."""
        user: User = self.sociallogin.account.user
        self.sociallogin.account.extra_data = {}
        self.assertEqual(user.groups.count(), 0)
        Group(id=42, name='default_group').save()
        InvenTreeSetting.set_setting('SIGNUP_GROUP', 42)
        sso.ensure_sso_groups(None, self.sociallogin)
        MockRegistrationMixin().save_user(None, user, None)
        # second ensure_sso_groups will be called by signal if social account changes
        sso.ensure_sso_groups(None, self.sociallogin)
        self.assertEqual(user.groups.count(), 0)

    def test_sso_group_created_if_not_exists(self):
        """If the mapped group does not exist, a new group with the same name should be created."""
        self.group.delete()
        self.assertEqual(Group.objects.filter(name='inventree_group').count(), 0)
        sso.ensure_sso_groups(None, self.sociallogin)
        self.assertEqual(Group.objects.filter(name='inventree_group').count(), 1)


class TestSocialAccountAdapter(TransactionTestCase):
    """Tests for CustomSocialAccountAdapter, used for all SSO logins."""

    def setUp(self):
        """Construct a fresh adapter for each test."""
        self.adapter = CustomSocialAccountAdapter()

    def test_pre_social_login_blocked_when_sso_disabled(self):
        """SSO logins (new or existing accounts) must be rejected outright when SSO is disabled."""
        InvenTreeSetting.set_setting('LOGIN_ENABLE_SSO', False)
        with self.assertRaises(PermissionDenied):
            self.adapter.pre_social_login(None, None)

    def test_pre_social_login_allowed_when_sso_enabled(self):
        """A normal SSO login attempt should pass through untouched when SSO is enabled."""
        InvenTreeSetting.set_setting('LOGIN_ENABLE_SSO', True)
        # Should not raise - the default super() implementation is a no-op
        self.adapter.pre_social_login(None, None)

    def test_is_auto_signup_allowed(self):
        """Auto-signup must be blockable independently of whether SSO registration is open."""
        InvenTreeSetting.set_setting('LOGIN_SIGNUP_SSO_AUTO', False)
        self.assertFalse(self.adapter.is_auto_signup_allowed(None, None))

        # When enabled, defers to allauth's own default (SOCIALACCOUNT_AUTO_SIGNUP)
        InvenTreeSetting.set_setting('LOGIN_SIGNUP_SSO_AUTO', True)
        self.assertTrue(self.adapter.is_auto_signup_allowed(None, None))

    def test_is_open_for_signup(self):
        """SSO self-registration is gated by LOGIN_ENABLE_SSO_REG (and a configured mail backend)."""
        InvenTreeSetting.set_setting('LOGIN_ENABLE_SSO_REG', False)
        self.assertFalse(self.adapter.is_open_for_signup(None, None))

        with self.settings(EMAIL_HOST='localhost', TESTING_BYPASS_MAILCHECK=True):
            InvenTreeSetting.set_setting('LOGIN_ENABLE_SSO_REG', True)
            self.assertTrue(self.adapter.is_open_for_signup(None, None))

    def test_get_connect_redirect_url(self):
        """Connecting an SSO account should redirect back to the frontend root."""
        request = RequestFactory().get('/')
        url = self.adapter.get_connect_redirect_url(request, None)
        self.assertTrue(url.endswith(f'/{django_settings.FRONTEND_URL_BASE}/'))

    def test_authentication_error_does_not_raise(self):
        """A provider-side authentication error should be logged, not raised further."""
        request = RequestFactory().get(
            '/', data={'error': 'access_denied', 'error_description': 'Cancelled'}
        )
        # Should not raise, regardless of whether error/exception are passed explicitly
        self.adapter.authentication_error(request, 'mock')
        self.adapter.authentication_error(
            request, 'mock', error='denied', exception='User cancelled'
        )
        # new form
        self.adapter.authentication_error(request, {'id': 'mock'})


class EmailSettingsContext:
    """Context manager to enable email settings for tests."""

    def __enter__(self):
        """Enable stuff."""
        InvenTreeSetting.set_setting('LOGIN_ENABLE_REG', True)

    def __exit__(self, type, value, traceback):
        """Exit stuff."""
        InvenTreeSetting.set_setting('LOGIN_ENABLE_REG', False)


class TestAuth(InvenTreeAPITestCase):
    """Test authentication functionality."""

    reg_url = '/api/auth/v1/auth/signup'
    login_url = '/api/auth/v1/auth/login'
    test_email = 'tester@example.com'

    def test_buildin_token(self):
        """Test the built-in token authentication."""
        self.logout()

        response = self.post(
            self.login_url,
            {'username': self.username, 'password': self.password},
            expected_code=200,
        )
        data = response.json()
        self.assertIn('meta', data)
        self.assertTrue(data['meta']['is_authenticated'])

        # Test for conflicting login
        self.post(
            self.login_url,
            {'username': self.username, 'password': self.password},
            expected_code=409,
        )

    def test_login_invalid_credentials(self):
        """Invalid credentials at the login endpoint are rejected with a 400 (never a server error).

        Regression test: a misconfigured authentication backend (one which accepts any
        credentials in its signature) caused failed logins to raise a TypeError.
        """
        User.objects.create_user(
            username='inactive-user', password='inactive-pass', is_active=False
        )

        self.logout()

        mismatch = 'The username and/or password you specified are not correct'

        for username, password, expected_code in [
            (self.username, 'wrong-password', 400),
            ('no-such-user', 'any-password', 400),
            ('inactive-user', 'wrong-password', 400),
            # Correct password for an inactive account: allauth refuses the login
            ('inactive-user', 'inactive-pass', 401),
        ]:
            with self.subTest(username=username, password=password):
                response = self.post(
                    self.login_url,
                    {'username': username, 'password': password},
                    expected_code=expected_code,
                )

                if expected_code == 400:
                    self.assertIn(mismatch, str(response.json()))
                else:
                    self.assertFalse(response.json()['meta']['is_authenticated'])

                self.get(reverse('api-user-me'), expected_code=401)

        # The valid credentials still work afterwards
        self.post(
            self.login_url,
            {'username': self.username, 'password': self.password},
            expected_code=200,
        )

    def test_backends_reject_password_credentials(self):
        """Every configured backend which accepts username/password fails cleanly on bad input.

        django.contrib.auth.authenticate() calls each backend whose authenticate()
        signature accepts the supplied credentials. A backend which accepts them (e.g.
        via **kwargs) but cannot handle them raises an exception, which turns every
        failed login into a server error. Each such backend must return None instead.
        """
        import inspect

        from django.contrib.auth import get_backends

        credentials = {'username': self.username, 'password': 'wrong-password'}
        checked = 0

        for backend in get_backends():
            name = f'{type(backend).__module__}.{type(backend).__name__}'

            try:
                inspect.signature(backend.authenticate).bind(None, **credentials)
            except TypeError:
                # Django skips this backend for username/password logins
                continue

            with self.subTest(backend=name):
                try:
                    result = backend.authenticate(None, **credentials)
                except Exception as exc:
                    self.fail(
                        f'{name}.authenticate() raised {type(exc).__name__} for '
                        f'invalid username/password credentials: {exc}'
                    )
                self.assertIsNone(result)
                checked += 1

        # At least the standard ModelBackend must have been checked
        self.assertGreater(checked, 0)

    def email_args(self, user=None, email=None):
        """Generate registration arguments."""
        return {
            'username': user or 'user2',
            'email': email or self.test_email,
            'password': '#asdf1234',
        }

    def test_registration(self):
        """Test the registration process."""
        self.logout()

        # Duplicate username
        resp = self.post(
            self.reg_url, self.email_args(user='testuser'), expected_code=400
        )
        self.assertIn('A user with that username already exists.', str(resp.json()))

        # Registration is disabled
        self.post(self.reg_url, self.email_args(), expected_code=403)

        # Enable registration - now it should work
        with (
            self.settings(EMAIL_HOST='localhost', TESTING_BYPASS_MAILCHECK=True) as _,
            EmailSettingsContext() as _,
        ):
            resp = self.post(self.reg_url, self.email_args(), expected_code=200)
            self.assertEqual(resp.json()['data']['user']['email'], self.test_email)

    def test_registration_email(self):
        """Test that LOGIN_SIGNUP_MAIL_RESTRICTION works."""
        self.logout()

        # Check the setting validation is working
        with self.assertRaises(ValidationError):
            InvenTreeSetting.set_setting(
                'LOGIN_SIGNUP_MAIL_RESTRICTION', 'example.com,inventree.org'
            )

        # Setting setting correctly
        correct_setting = '@example.com,@inventree.org'
        InvenTreeSetting.set_setting('LOGIN_SIGNUP_MAIL_RESTRICTION', correct_setting)
        self.assertEqual(
            InvenTreeSetting.get_setting('LOGIN_SIGNUP_MAIL_RESTRICTION'),
            correct_setting,
        )

        # Wrong email format
        resp = self.post(
            self.reg_url,
            self.email_args(email='admin@invenhost.com'),
            expected_code=400,
        )
        self.assertIn('The provided email domain is not approved.', str(resp.json()))

        # Right format should work
        with (
            self.settings(EMAIL_HOST='localhost', TESTING_BYPASS_MAILCHECK=True) as _,
            EmailSettingsContext() as _,
        ):
            resp = self.post(self.reg_url, self.email_args(), expected_code=200)
            self.assertEqual(resp.json()['data']['user']['email'], self.test_email)

    def test_auth_request(self):
        """Test the auth_request view."""
        url = reverse('auth-check')

        # Logged in user
        self.get(url)

        # Inactive user
        # TODO @matmair - this part of auth_request is not triggering currently
        # self.user.is_active = False
        # self.user.save()
        # self.get(url, expected_code=403)
        # self.user.is_active = True
        # self.user.save()

        # Logged out user
        self.client.logout()
        self.get(url, expected_code=401)

    def test_server_info_sso_enabled(self):
        """The server info endpoint should reflect the LOGIN_ENABLE_SSO setting."""
        url = reverse('api-inventree-info')

        InvenTreeSetting.set_setting('LOGIN_ENABLE_SSO', True)
        resp = self.get(url, expected_code=200)
        self.assertTrue(resp.json()['settings']['sso_enabled'])

        InvenTreeSetting.set_setting('LOGIN_ENABLE_SSO', False)
        resp = self.get(url, expected_code=200)
        self.assertFalse(resp.json()['settings']['sso_enabled'])


# Disable rate limiting, as each test may send multiple requests
@override_settings(ACCOUNT_RATE_LIMITS=False)
class ManageEmailTest(InvenTreeAPITestCase):
    """Tests for the (allauth) endpoint which manages the email addresses of a user."""

    url = '/api/auth/v1/account/email'
    victim_email = 'victim@example.com'

    def setUp(self):
        """Create another user, whose email address must not be claimed."""
        super().setUp()

        self.victim = User.objects.create_user(
            username='victim', email=self.victim_email, password='password'
        )
        EmailAddress.objects.update_or_create(
            user=self.victim, email=self.victim_email, defaults={'primary': True}
        )

        # Start with a single verified address
        EmailAddress.objects.filter(user=self.user).delete()
        EmailAddress.objects.create(
            user=self.user, email=self.user.email, verified=True, primary=True
        )

    def assert_email_taken(self, response):
        """Check that the request was rejected as the address is in use."""
        self.assertEqual(response.json()['errors'][0]['code'], 'email_taken')

    def assert_not_claimed(self):
        """Check that only the victim is associated with the address."""
        self.user.refresh_from_db()
        self.assertNotEqual(self.user.email, self.victim_email)
        self.assertFalse(
            EmailAddress.objects.filter(
                user=self.user, email__iexact=self.victim_email
            ).exists()
        )

    def test_add_duplicate(self):
        """An address which is in use by another user cannot be added."""
        # A secondary address, which is not stored against the user directly
        EmailAddress.objects.create(user=self.victim, email='victim.alt@example.com')

        for verified in [False, True]:
            EmailAddress.objects.filter(
                user=self.victim, email=self.victim_email
            ).update(verified=verified)

            for email in [
                self.victim_email,
                'VICTIM@Example.com',
                'victim.alt@example.com',
            ]:
                with self.subTest(email=email, verified=verified):
                    response = self.post(self.url, {'email': email}, expected_code=400)
                    self.assert_email_taken(response)

        self.assert_not_claimed()
        self.assertEqual(EmailAddress.objects.filter(user=self.user).count(), 1)

        # An address which is only stored against the user (no allauth record)
        EmailAddress.objects.filter(user=self.victim).delete()
        response = self.post(self.url, {'email': self.victim_email}, expected_code=400)
        self.assert_email_taken(response)

    def test_add_duplicate_without_verified_address(self):
        """Removing the verified address must not allow another address to be claimed."""
        self.delete(self.url, {'email': self.user.email}, expected_code=200)

        response = self.post(self.url, {'email': self.victim_email}, expected_code=400)
        self.assert_email_taken(response)
        self.patch(
            self.url, {'email': self.victim_email, 'primary': True}, expected_code=400
        )
        self.assert_not_claimed()

    def test_unique_address(self):
        """A user can still add, promote and remove their own addresses."""
        email = 'new@example.com'

        self.post(self.url, {'email': email}, expected_code=200)
        address = EmailAddress.objects.get(user=self.user, email=email)
        self.assertFalse(address.verified)

        # Address is already associated with this user
        response = self.post(self.url, {'email': email}, expected_code=400)
        self.assertEqual(response.json()['errors'][0]['code'], 'duplicate_email')

        address.verified = True
        address.save()

        self.patch(self.url, {'email': email, 'primary': True}, expected_code=200)
        original_email = self.user.email
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, email)

        self.delete(self.url, {'email': original_email}, expected_code=200)
        self.assertEqual(EmailAddress.objects.filter(user=self.user).count(), 1)

    def test_requires_authentication(self):
        """Anonymous users cannot manage email addresses."""
        self.logout()
        self.get(self.url, expected_code=401)


class LoginViewTest(InvenTreeAPITestCase):
    """Test that the stock (password only) login views cannot be used to log in.

    The login views provided by the Django admin site and DRF do not support MFA,
    so they must never process user credentials.
    """

    VICTIM_PASSWORD = 'victim-password'

    def setUp(self):
        """Create a superuser account which is protected by MFA."""
        from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret

        super().setUp()

        self.victim = User.objects.create_superuser(
            username='victim', email='victim@example.com', password=self.VICTIM_PASSWORD
        )
        TOTP.activate(self.victim, generate_totp_secret())

        self.login_urls = [reverse('admin:login'), reverse('rest_framework:login')]

    def submit_login(self, url, **kwargs):
        """Submit valid credentials for the MFA protected account."""
        return self.client.post(
            url,
            {'username': self.victim.username, 'password': self.VICTIM_PASSWORD},
            format='multipart',
            **kwargs,
        )

    def test_session(self):
        """An existing session cannot be exchanged for that of another user."""
        for url in self.login_urls:
            with self.subTest(url=url):
                self.client.force_login(self.user)

                # Submitting valid credentials must not change the active user
                response = self.submit_login(url)
                self.assertEqual(
                    self.client.session['_auth_user_id'], str(self.user.pk)
                )
                self.assertRedirects(
                    response,
                    f'/{django_settings.FRONTEND_URL_BASE}',
                    fetch_redirect_response=False,
                )

                # The login form is not displayed
                response = self.client.get(url)
                self.assertRedirects(
                    response,
                    f'/{django_settings.FRONTEND_URL_BASE}',
                    fetch_redirect_response=False,
                )

    def test_token(self):
        """An API token cannot be used to obtain a session for another user."""
        # With MFA enforced, tokens are only accepted for users with MFA enabled
        from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret

        TOTP.activate(self.user, generate_totp_secret())
        token = ApiToken.objects.create(user=self.user, name='login-test').token

        for enforced in ['False', 'True']:
            for url in self.login_urls:
                with (
                    self.subTest(url=url, enforced=enforced),
                    patch.dict('os.environ', {'INVENTREE_LOGIN_ENFORCE_MFA': enforced}),
                ):
                    self.client.logout()

                    response = self.submit_login(
                        url, headers={'Authorization': f'Token {token}'}
                    )

                    # The request is redirected, and no session is created
                    self.assertEqual(response.status_code, 302)
                    self.assertNotIn('_auth_user_id', self.client.session)

    def test_anonymous(self):
        """Anonymous users are redirected to the regular login page."""
        self.client.logout()

        for url in self.login_urls:
            with self.subTest(url=url):
                for response in [self.client.get(url), self.submit_login(url)]:
                    self.assertRedirects(
                        response,
                        f'/{django_settings.FRONTEND_URL_BASE}',
                        fetch_redirect_response=False,
                    )
                    self.assertNotIn('_auth_user_id', self.client.session)
