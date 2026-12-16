"""Test for built-in InvenTree well-known plugin."""

from django.test import override_settings
from django.urls import reverse

from common.models import InvenTreeSetting
from InvenTree.unit_test import InvenTreeAPITestCase
from plugin import registry


class InvenTreeWellKnownTest(InvenTreeAPITestCase):
    """Tests for the InvenTreeWellKnown plugin."""

    def setUp(self):
        """Setup some testing drivers/machines."""
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_URL', True, None)
        registry.reload_plugins()

    @override_settings(
        SITE_URL='http://testserver', CSRF_TRUSTED_ORIGINS=['http://testserver']
    )
    def test_well_known_urls(self):
        """Test that the well-known URLs are returned correctly from the index view."""
        url = reverse('well-known:index')

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn('well_known_urls', data)

        # passkey URLs should be present
        self.assertIn('passkey-endpoints', data['well_known_urls'])

    @override_settings(
        SITE_URL='http://testserver', CSRF_TRUSTED_ORIGINS=['http://testserver']
    )
    def test_passkey_view(self):
        """Test that the passkey view returns the correct JSON response."""
        response = self.client.get(
            '/.well-known/passkey-endpoints/', follow=True, accept='application/json'
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn('enroll', data)
        self.assertIn('manage', data)


class InvenTreeWellKnownNoPluginUrlsTest(InvenTreeAPITestCase):
    """Tests for built-in well-known URLs when custom plugin URLs are disabled.

    The built-in well-known entries must not depend on plugin URLs being mounted.
    """

    def setUp(self):
        """Disable custom plugin URLs."""
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_URL', False, None)
        registry.reload_plugins()

    def tearDown(self):
        """Re-enable custom plugin URLs."""
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_URL', True, None)
        registry.reload_plugins()
        super().tearDown()

    @override_settings(
        PLUGIN_TESTING_SETUP=False,
        SITE_URL='http://testserver',
        CSRF_TRUSTED_ORIGINS=['http://testserver'],
    )
    def test_builtin_entries(self):
        """Test that the built-in well-known entries resolve correctly."""
        registry.reload_plugins(full_reload=True)

        # Index lists the built-in entries
        data = self.client.get(reverse('well-known:index')).json()['well_known_urls']

        self.assertEqual(
            data['passkey-endpoints'], 'http://testserver/.well-known/passkey-endpoints'
        )

        # Passkey endpoint
        for url in [
            '/.well-known/passkey-endpoints',
            '/.well-known/passkey-endpoints/',
        ]:
            response = self.client.get(url, accept='application/json')
            self.assertEqual(response.status_code, 200, url)
            self.assertIn('enroll', response.json())

        # Change password redirect (HEAD is commonly used by password managers)
        for method in [self.client.get, self.client.head]:
            response = method('/.well-known/change-password')
            self.assertEqual(response.status_code, 302)
            self.assertIn('change-password', response.url)

        # Dead URL must return 404 (not 500)
        response = self.client.get(
            '/.well-known/resource-that-should-not-exist-whose-status-code-should-not-be-200'
        )
        self.assertEqual(response.status_code, 404)
