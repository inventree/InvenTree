"""Unit tests for action caller sample."""

from django.test import TestCase

import requests
import requests_mock

from common.models import ApiCallRecord
from plugin import registry
from plugin.mixins import api


class SampleApiCallerPluginTests(TestCase):
    """Tests for SampleApiCallerPluginTests."""

    def get_plugin(self):
        """Return the registered sample plugin."""
        self.assertIn('sample-api-caller', registry.plugins)
        plg = registry.plugins['sample-api-caller']
        self.assertTrue(plg)
        return plg

    @requests_mock.Mocker()
    def test_return(self, m):
        """Check if the external api call works."""
        # Set up mock responses
        m.get('https://api.example.com/api/users/2', json={'data': 'sample'})

        plg = self.get_plugin()

        # do an api call
        result = plg.get_external_url()

        self.assertTrue(result)
        self.assertIn('data', result)

    def test_private_network_blocked(self):
        """Calls to private network addresses are refused by default (SSRF protection).

        Uses real connections (no mocked transport), so that the network guard is exercised.
        """
        plg = self.get_plugin()

        # The sample plugin has not opted in to local network access
        self.assertFalse(plg.API_ALLOW_PRIVATE_NETWORK)

        hosts = [
            '127.0.0.1:9',  # loopback
            'localhost:9',  # hostname resolving to loopback
            '[::1]:9',  # IPv6 loopback
            '10.0.0.1:9',  # private range
            '169.254.169.254',  # cloud metadata service (link-local)
        ]

        for host in hosts:
            with self.subTest(host=host):
                plg.set_setting('API_URL', host)
                ApiCallRecord.objects.all().delete()

                with self.assertRaises(api.ApiBlockedError) as context:
                    plg.get_external_url()

                # Existing handlers which catch requests.ConnectionError still work
                self.assertIsInstance(context.exception, requests.ConnectionError)

                # The blocked call is recorded
                record = ApiCallRecord.objects.get()
                self.assertEqual(record.plugin, 'sample-api-caller')
                self.assertEqual(record.status, ApiCallRecord.Status.BLOCKED)
                self.assertIsNone(record.status_code)
                self.assertIn(host.split(':9')[0], record.url)

                # The API token is not exposed in the record
                self.assertNotIn('reqres-free-v1', str(record.request_headers))
