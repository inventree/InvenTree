"""Unit tests for the builtin InvenTreeCurrencyExchange plugin."""

from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

import requests_mock

import InvenTree.ready
from plugin import registry
from plugin.builtin.integration import currency_exchange
from plugin.builtin.integration.currency_exchange import (
    BLEND_PROVIDERS,
    FALLBACK_PROVIDERS,
    InvenTreeCurrencyExchange,
    provider_choices,
)

RATES_URL = 'https://api.frankfurter.dev/v2/rates'
CURRENCIES_URL = 'https://api.frankfurter.dev/v2/currencies'
PROVIDERS_URL = 'https://api.frankfurter.dev/v2/providers'


def rates_response(base, rates):
    """Construct a /v2/rates response."""
    return [
        {'date': '2026-12-24', 'base': base, 'quote': quote, 'rate': rate}
        for quote, rate in rates.items()
    ]


@requests_mock.Mocker()
class CurrencyExchangePluginTests(TestCase):
    """Tests for exchange rate requests."""

    def setUp(self):
        """Fetch the plugin, and reset the provider setting."""
        super().setUp()

        self.plugin = registry.get_plugin(InvenTreeCurrencyExchange.SLUG)
        self.assertIsInstance(self.plugin, InvenTreeCurrencyExchange)

        self.plugin.set_setting('PROVIDER', 'ECB')

    def query(self, m, index=-1):
        """Return the query parameters of a request."""
        return m.request_history[index].qs

    def test_rates(self, m):
        """Rates are requested from the selected provider."""
        m.get(RATES_URL, json=rates_response('AUD', {'USD': 0.65, 'EUR': 0.61}))

        rates = self.plugin.update_exchange_rates('AUD', ['USD', 'EUR'])

        self.assertEqual(rates, {'USD': 0.65, 'EUR': 0.61, 'AUD': 1.0})

        query = self.query(m)
        self.assertEqual(query['base'], ['aud'])
        self.assertEqual(query['quotes'], ['usd,eur'])
        self.assertEqual(query['providers'], ['ecb'])

        # A single request is sent (no redirect from an old API address)
        self.assertEqual(m.call_count, 1)

    def test_provider_setting(self, m):
        """The provider setting selects the provider - or blends all providers."""
        m.get(RATES_URL, json=rates_response('AUD', {'USD': 0.65}))

        self.plugin.set_setting('PROVIDER', 'RBA')
        self.plugin.update_exchange_rates('AUD', ['USD'])
        self.assertEqual(self.query(m)['providers'], ['rba'])

        self.plugin.set_setting('PROVIDER', BLEND_PROVIDERS)
        self.plugin.update_exchange_rates('AUD', ['USD'])
        self.assertNotIn('providers', self.query(m))

    def test_missing_currency(self, m):
        """Currencies which the provider does not publish are left out."""
        m.get(RATES_URL, json=rates_response('AUD', {'USD': 0.65}))

        with self.assertLogs('inventree', level='WARNING') as logs:
            rates = self.plugin.update_exchange_rates('AUD', ['USD', 'TWD'])

        self.assertEqual(rates, {'USD': 0.65, 'AUD': 1.0})
        self.assertIn('TWD', '\n'.join(logs.output))

    def test_unknown_currency(self, m):
        """An unknown currency code is dropped, and the request is sent again."""
        m.get(
            RATES_URL,
            [
                {
                    'status_code': 422,
                    'json': {'status': 422, 'message': 'invalid currency: XYZ'},
                },
                {'json': rates_response('AUD', {'USD': 0.65})},
            ],
        )
        m.get(CURRENCIES_URL, json=[{'iso_code': 'AUD'}, {'iso_code': 'USD'}])

        rates = self.plugin.update_exchange_rates('AUD', ['USD', 'XYZ'])

        self.assertEqual(rates, {'USD': 0.65, 'AUD': 1.0})
        self.assertEqual(self.query(m)['quotes'], ['usd'])
        self.assertEqual(m.call_count, 3)

    def test_unknown_base_currency(self, m):
        """An unknown base currency can not be converted."""
        m.get(RATES_URL, status_code=422, json={'message': 'invalid currency: XYZ'})
        m.get(CURRENCIES_URL, json=[{'iso_code': 'USD'}])

        self.assertEqual(self.plugin.update_exchange_rates('XYZ', ['USD']), {})

        # No second attempt
        self.assertEqual(m.call_count, 2)

    def test_unknown_currency_list_unavailable(self, m):
        """If the list of currencies can not be fetched, the update fails."""
        m.get(RATES_URL, status_code=422, json={'message': 'invalid currency: XYZ'})
        m.get(CURRENCIES_URL, status_code=500)

        self.assertEqual(self.plugin.update_exchange_rates('AUD', ['XYZ']), {})

    def test_errors(self, m):
        """Failed requests return no rates (the existing rates are kept)."""
        m.get(RATES_URL, status_code=503)
        self.assertEqual(self.plugin.update_exchange_rates('AUD', ['USD']), {})

        # Unknown provider: empty result
        m.get(RATES_URL, json=[])
        self.assertEqual(self.plugin.update_exchange_rates('AUD', ['USD']), {})

        # Malformed entries are ignored
        m.get(
            RATES_URL, json=[{'quote': 'USD'}, {'quote': 'EUR', 'rate': 'abc'}, 'junk']
        )
        self.assertEqual(self.plugin.update_exchange_rates('AUD', ['USD']), {})


@requests_mock.Mocker()
class ProviderChoicesTests(TestCase):
    """Tests for the PROVIDER setting choices."""

    def setUp(self):
        """Clear the cached list of providers."""
        super().setUp()
        cache.delete(currency_exchange.PROVIDERS_CACHE_KEY)

    def tearDown(self):
        """Clear the cached list of providers."""
        cache.delete(currency_exchange.PROVIDERS_CACHE_KEY)
        super().tearDown()

    def test_fetched(self, m):
        """Providers are fetched from the API (sorted by name) and cached."""
        m.get(
            PROVIDERS_URL,
            json=[
                {'key': 'RBA', 'name': 'Reserve Bank of Australia'},
                {'key': 'ECB', 'name': 'European Central Bank'},
            ],
        )

        with patch.object(InvenTree.ready, 'isInTestMode', return_value=False):
            choices = provider_choices()
            self.assertEqual(provider_choices(), choices)

        self.assertEqual(
            choices,
            [
                (BLEND_PROVIDERS, choices[0][1]),
                ('ECB', 'European Central Bank (ECB)'),
                ('RBA', 'Reserve Bank of Australia (RBA)'),
            ],
        )

        # Fetched once, then cached
        self.assertEqual(m.call_count, 1)

    def test_fallback(self, m):
        """If the providers can not be fetched, the fallback list is used (and not cached)."""
        m.get(PROVIDERS_URL, status_code=500)

        with patch.object(InvenTree.ready, 'isInTestMode', return_value=False):
            choices = provider_choices()

        keys = [key for key, _name in choices]
        self.assertEqual(keys[0], BLEND_PROVIDERS)
        self.assertEqual(keys[1:], [key for key, _name in FALLBACK_PROVIDERS])
        self.assertIn(currency_exchange.DEFAULT_PROVIDER, keys)

        self.assertIsNone(cache.get(currency_exchange.PROVIDERS_CACHE_KEY))

    def test_no_network_in_tests(self, m):
        """The test suite never fetches the providers."""
        choices = provider_choices()

        self.assertEqual(m.call_count, 0)
        self.assertEqual(len(choices), len(FALLBACK_PROVIDERS) + 1)
