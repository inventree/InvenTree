"""Unit tests for action plugins."""

from django.core.exceptions import ValidationError
from django.test import Client, override_settings

from InvenTree.unit_test import InvenTreeTestCase
from plugin import registry
from users.models import ApiToken


class SampleIntegrationPluginTests(InvenTreeTestCase):
    """Tests for SampleIntegrationPlugin."""

    @override_settings(
        SITE_URL='http://testserver', CSRF_TRUSTED_ORIGINS=['http://testserver']
    )
    def test_view(self):
        """Check the function of the custom  sample plugin."""
        from common.models import InvenTreeSetting

        url = '/plugin/sample/ho/he/'

        # First, check with custom URLs disabled
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_URL', False, None)

        # Requires a full reload of the registry
        registry.reload_plugins()

        # URL is not mounted, so the plugin catch-all returns 404
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json()['detail'],
            'Plugin URL not found - custom plugin URLs are not enabled',
        )

        # Now, check with custom URLs enabled
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_URL', True, None)

        # Requires a full reload of the registry
        registry.reload_plugins()

        # And ensure that the plugin is enabled
        registry.set_plugin_state('sample', True)

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

        self.assertEqual(response.content, b'Hi there testuser this works')

    @override_settings(
        SITE_URL='http://testserver', CSRF_TRUSTED_ORIGINS=['http://testserver']
    )
    def test_unmatched_url_not_found(self):
        """Unmatched URLs under /plugin/ return 404 for any method, without CSRF failure.

        Regression test: the catch-all was previously a RedirectView (not CSRF exempt),
        so a token-authenticated POST to a plugin URL which was not mounted
        (e.g. ENABLE_PLUGINS_URL disabled) failed with a misleading 403 CSRF error.
        """
        from common.models import InvenTreeSetting

        token = ApiToken.objects.create(user=self.user, name='plugin-404').token
        client = Client(enforce_csrf_checks=True)
        auth = {'HTTP_AUTHORIZATION': f'Token {token}'}

        def check(url, detail):
            for method in ['get', 'post', 'put', 'patch', 'delete']:
                response = getattr(client, method)(
                    url, data={}, content_type='application/json', **auth
                )
                self.assertEqual(response.status_code, 404, f'{method} {url}')
                self.assertEqual(response.json()['detail'], detail)

        # Plugin URLs disabled: a real plugin route is not mounted
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_URL', False, None)
        registry.reload_plugins()

        disabled_msg = 'Plugin URL not found - custom plugin URLs are not enabled'

        check('/plugin/sample/ho/he/', disabled_msg)
        check('/plugin/does-not-exist/', disabled_msg)
        check('/plugin/', disabled_msg)

        # Plugin URLs enabled: unknown paths (inside and outside a plugin) are still 404
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_URL', True, None)
        registry.reload_plugins()
        registry.set_plugin_state('sample', True)

        check('/plugin/sample/not-a-route/', 'Plugin URL not found')
        check('/plugin/does-not-exist/', 'Plugin URL not found')

        # A mounted plugin route is still served
        response = client.get('/plugin/sample/ho/he/', **auth)
        self.assertEqual(response.status_code, 200)

    def test_settings(self):
        """Check the SettingsMixin.check_settings function."""
        registry.set_plugin_state('sample', True)
        plugin = registry.get_plugin('sample')
        self.assertIsNotNone(plugin)

        # check settings
        self.assertEqual(plugin.check_settings(), (False, ['API_KEY']))
        plugin.set_setting('API_KEY', 'dsfiodsfjsfdjsf')
        self.assertEqual(plugin.check_settings(), (True, []))

    @override_settings(PLUGIN_SETTING_OVERRIDES={})
    def test_settings_dict(self):
        """Check the SettingsMixin.get_settings_dict function."""
        registry.set_plugin_state('sample', True)
        plugin = registry.get_plugin('sample')
        self.assertIsNotNone(plugin)

        plugin.set_setting('API_KEY', 'my-secret-key')
        plugin.set_setting('PO_FUNCTION_ENABLE', False)
        plugin.set_setting('NUMERICAL_SETTING', 456)

        # Values are returned as native types
        settings = plugin.get_settings_dict()
        self.assertFalse(settings['PO_FUNCTION_ENABLE'])
        self.assertEqual(settings['NUMERICAL_SETTING'], 456)
        self.assertEqual(settings['CHOICE_SETTING'], 'A')

        # Protected settings are not included by default
        self.assertNotIn('API_KEY', settings)
        self.assertNotIn('PROTECTED_SETTING', settings)

        # Protected settings must be explicitly requested
        settings = plugin.get_settings_dict(include_protected=True)
        self.assertEqual(settings['API_KEY'], 'my-secret-key')
        self.assertEqual(settings['PROTECTED_SETTING'], 'ABC-123')
        self.assertEqual(set(settings.keys()), set(plugin.settings.keys()))

        # Override values take priority over stored values
        with self.settings(
            PLUGIN_SETTING_OVERRIDES={
                'sample': {'PO_FUNCTION_ENABLE': 'True', 'NUMERICAL_SETTING': '99'}
            }
        ):
            settings = plugin.get_settings_dict()
            self.assertTrue(settings['PO_FUNCTION_ENABLE'])
            self.assertEqual(settings['NUMERICAL_SETTING'], 99)

        # validator

    def test_settings_validator(self):
        """Test settings validator for plugins."""
        registry.set_plugin_state('sample', False)
        self.assertIsNone(registry.get_plugin('sample'))

        registry.set_plugin_state('sample', True)
        plugin = registry.get_plugin('sample')
        self.assertIsNotNone(plugin)

        valid_json = '{"ts": 13}'
        not_valid_json = '{"ts""13"}'

        # no error, should pass validator
        plugin.set_setting('VALIDATOR_SETTING', valid_json)

        # This should throw an error
        with self.assertRaises(ValidationError):
            plugin.set_setting('VALIDATOR_SETTING', not_valid_json)
