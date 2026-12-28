"""Test for built-in InvenTree well-known plugin."""

from unittest import mock

from django.http import JsonResponse
from django.test import override_settings
from django.urls import reverse, reverse_lazy

from common.models import InvenTreeSetting
from InvenTree.unit_test import InvenTreeAPITestCase
from plugin import PluginMixinEnum, registry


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


class ThirdPartyWellKnownTest(InvenTreeAPITestCase):
    """Tests for well-known entries provided by (potentially misbehaving) plugins."""

    @staticmethod
    def dummy_view(request, *args, **kwargs):
        """Simple view for testing."""
        return JsonResponse({'ok': True})

    def get_entries(self):
        """Return a set of unusual well-known entries."""
        return [
            ('', 'https://example.com/empty-name'),
            ('percent', 'https://example.com/a%20b'),
            ('percent-named', 'https://example.com/%(foo)s'),
            ('converter-<int:pk>', self.dummy_view),
            ('unresolvable', reverse_lazy('plugin:does-not-exist:view')),
            ('dupe', 'https://example.com/first'),
            ('dupe', 'https://example.com/second'),
            ('after', 'https://example.com/after'),
        ]

    @override_settings(
        SITE_URL='http://testserver', CSRF_TRUSTED_ORIGINS=['http://testserver']
    )
    def test_third_party_entries(self):
        """Unusual entries must not cause server errors or shadow other routes."""
        fake = mock.Mock(slug='fake')
        fake.get_well_known_urls.return_value = self.get_entries()

        real_with_mixin = registry.with_mixin

        def with_mixin(mixin, *args, **kwargs):
            result = list(real_with_mixin(mixin, *args, **kwargs))
            if mixin == PluginMixinEnum.WELLKNOWN:
                result.append(fake)
            return result

        with mock.patch.object(registry, 'with_mixin', side_effect=with_mixin):
            registry._update_urls()

            try:
                # Empty name does not shadow the index
                response = self.client.get('/.well-known/')
                self.assertEqual(response.status_code, 200)
                data = response.json()['well_known_urls']

                self.assertNotIn('', data)
                self.assertNotIn('unresolvable', data)
                # An unresolvable entry does not drop subsequent entries
                self.assertEqual(data['after'], 'https://example.com/after')
                # First entry wins (consistent with URL routing)
                self.assertEqual(data['dupe'], 'https://example.com/first')

                # Literal '%' characters are not interpolated
                for url, target in [
                    ('/.well-known/percent', 'https://example.com/a%20b'),
                    ('/.well-known/percent/x', 'https://example.com/a%20b'),
                    ('/.well-known/percent-named', 'https://example.com/%(foo)s'),
                    ('/.well-known/dupe', 'https://example.com/first'),
                ]:
                    response = self.client.head(url)
                    self.assertEqual(response.status_code, 302, url)
                    self.assertEqual(response.url, target, url)

                # Names are matched literally (not parsed as path converters)
                response = self.client.get('/.well-known/converter-<int:pk>')
                self.assertEqual(response.status_code, 200)
                self.assertNotEqual(
                    self.client.get('/.well-known/converter-1').status_code, 200
                )

                # Unresolvable target returns 404 (not 500)
                response = self.client.get('/.well-known/unresolvable')
                self.assertEqual(response.status_code, 404)
            finally:
                registry._update_urls()
