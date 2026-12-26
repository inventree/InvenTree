"""Builtin plugin for requesting exchange rates from an external API."""

from typing import Optional

from django.core.cache import cache
from django.utils.translation import gettext_lazy as _

import structlog

from plugin import InvenTreePlugin
from plugin.mixins import APICallMixin, CurrencyExchangeMixin, SettingsMixin

logger = structlog.get_logger('inventree')

# Provider value which requests rates blended from all available providers
BLEND_PROVIDERS = 'BLEND'

# Default provider: the European Central Bank (as used by the original frankfurter API)
DEFAULT_PROVIDER = 'ECB'

# Cache key (and lifetime, in seconds) for the list of providers
PROVIDERS_CACHE_KEY = 'inventree-currency-exchange-providers'
PROVIDERS_CACHE_TIMEOUT = 24 * 60 * 60

# Providers offered if the list of providers can not be fetched from the API
FALLBACK_PROVIDERS = [
    ('BOC', 'Bank of Canada'),
    ('BOE', 'Bank of England'),
    ('BOJ', 'Bank of Japan'),
    ('ECB', 'European Central Bank'),
    ('FRED', 'Federal Reserve Bank of St. Louis'),
    ('HKMA', 'Hong Kong Monetary Authority'),
    ('MAS', 'Monetary Authority of Singapore'),
    ('RBA', 'Reserve Bank of Australia'),
    ('RBNZ', 'Reserve Bank of New Zealand'),
]


def provider_choices(*args, **kwargs) -> list[tuple[str, str]]:
    """Return the available exchange rate providers, as choices for the PROVIDER setting.

    The list is fetched from the frankfurter API when first needed (not when the plugin is loaded),
    and cached. If it can not be fetched, a fallback list of common providers is returned.
    """
    providers = cache.get(PROVIDERS_CACHE_KEY)

    if not providers:
        providers = fetch_providers()

        if providers:
            cache.set(PROVIDERS_CACHE_KEY, providers, PROVIDERS_CACHE_TIMEOUT)
        else:
            providers = FALLBACK_PROVIDERS

    return [
        (BLEND_PROVIDERS, str(_('Blend of all providers (widest currency coverage)'))),
        *[(key, f'{name} ({key})') for key, name in providers],
    ]


def fetch_providers() -> Optional[list[tuple[str, str]]]:
    """Fetch the list of exchange rate providers from the frankfurter API.

    Returns:
        A list of (key, name) tuples, sorted by name - or None if the list could not be fetched
    """
    import InvenTree.ready
    from plugin import registry

    # Never reach out to the network while running the test suite
    if InvenTree.ready.isInTestMode():
        return None

    plugin = registry.get_plugin(InvenTreeCurrencyExchange.SLUG)

    if not isinstance(plugin, InvenTreeCurrencyExchange):
        return None

    try:
        response = plugin.api_call('providers', simple_response=False, timeout=5)

        if response.status_code != 200:
            raise ValueError(f'Server returned status {response.status_code}')

        providers = [
            (str(item['key']), str(item.get('name') or item['key']))
            for item in response.json()
        ]
    except Exception as exc:
        logger.warning('Could not fetch exchange rate providers: %s', exc)
        return None

    return sorted(providers, key=lambda provider: provider[1].lower()) or None


class InvenTreeCurrencyExchange(
    APICallMixin, CurrencyExchangeMixin, SettingsMixin, InvenTreePlugin
):
    """Default InvenTree plugin for currency exchange rates.

    Fetches exchange rate information from the frankfurter API (https://frankfurter.dev),
    which provides rates published by central banks and other official institutions.
    """

    NAME = 'InvenTreeCurrencyExchange'
    SLUG = 'inventreecurrencyexchange'
    AUTHOR = _('InvenTree contributors')
    TITLE = _('InvenTree Currency Exchange')
    DESCRIPTION = _('Default currency exchange integration')
    VERSION = '2.0.0'

    SETTINGS = {
        'PROVIDER': {
            'name': _('Rate Provider'),
            'description': _(
                'Central bank or institution which publishes the exchange rates'
            ),
            'choices': provider_choices,
            'default': DEFAULT_PROVIDER,
        }
    }

    @property
    def api_url(self):
        """Return the API URL for this plugin."""
        return 'https://api.frankfurter.dev/v2'

    def update_exchange_rates(self, base_currency: str, symbols: list[str]) -> dict:
        """Request exchange rate data from external API.

        Currencies which the API does not support (or which the selected provider does not publish)
        are left out of the returned rates, and a warning is logged.
        """
        quotes = list(symbols)
        response = self.request_rates(base_currency, quotes)

        if response.status_code == 422:
            # The API rejects the entire request if any currency code is unknown:
            # drop the unknown codes, and try again
            known = self.known_currencies()

            if known is not None:
                unknown = [code for code in quotes if code not in known]

                if base_currency in unknown:
                    logger.warning(
                        "Exchange rate update failed: base currency '%s' is not supported by %s",
                        base_currency,
                        self.api_url,
                    )
                    return {}

                if unknown:
                    quotes = [code for code in quotes if code in known]
                    response = self.request_rates(base_currency, quotes)

        if response.status_code != 200:
            logger.warning(
                'Failed to update exchange rates from %s: Server returned status %s',
                self.api_url,
                response.status_code,
            )
            return {}

        rates = {}

        for item in response.json():
            try:
                rates[str(item['quote'])] = float(item['rate'])
            except (KeyError, TypeError, ValueError):
                continue

        if not rates:
            logger.warning(
                "No exchange rates returned from %s (provider '%s')",
                self.api_url,
                self.get_provider(),
            )
            return {}

        rates[base_currency] = 1.0

        if missing := sorted(set(symbols) - set(rates)):
            logger.warning(
                "No exchange rate available for %s from provider '%s'",
                ', '.join(missing),
                self.get_provider(),
            )

        return rates

    def get_provider(self) -> str:
        """Return the selected rate provider (or BLEND_PROVIDERS)."""
        return str(self.get_setting('PROVIDER') or DEFAULT_PROVIDER).strip().upper()

    def request_rates(self, base_currency: str, quotes: list[str]):
        """Request the latest rates for the given currencies, from the selected provider."""
        url_args = {'base': [base_currency], 'quotes': quotes}

        provider = self.get_provider()

        if provider != BLEND_PROVIDERS:
            url_args['providers'] = [provider]

        return self.api_call('rates', url_args=url_args, simple_response=False)

    def known_currencies(self) -> Optional[set[str]]:
        """Return the set of currency codes known to the API, or None if it could not be fetched."""
        try:
            response = self.api_call('currencies', simple_response=False)

            if response.status_code != 200:
                raise ValueError(f'Server returned status {response.status_code}')

            return {str(item['iso_code']) for item in response.json()}
        except Exception as exc:
            logger.warning('Could not fetch the list of supported currencies: %s', exc)
            return None
