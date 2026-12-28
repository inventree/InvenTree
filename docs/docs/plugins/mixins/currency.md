---
title: Currency Exchange Mixin
---

## CurrencyExchangeMixin

The `CurrencyExchangeMixin` class enables plugins to provide custom backends for updating [currency exchange rate](../../concepts/pricing.md#conversion-rates) information.

Any implementing classes must provide the `update_exchange_rates` method.

### Plugin Selection

Only one plugin is used to update exchange rates. The plugin is selected via the {{ globalsetting("CURRENCY_UPDATE_PLUGIN", short=True) }} setting, in the [exchange rate settings](../../settings/global.md#exchange-rates).

If the selected plugin is not available (e.g. it has been deactivated), the first active plugin which implements the `CurrencyExchangeMixin` is used instead.

### Exchange Rate Updates

Exchange rates are updated:

- Periodically, by the [background worker](../../start/processes.md#background-worker). The {{ globalsetting("CURRENCY_UPDATE_INTERVAL", short=True) }} setting determines how often (in days) the rates are updated. Set this to zero to disable periodic updates.
- When the default currency, or the list of supported currencies, is changed. This update runs immediately, within the request which changed the setting.
- When a staff user requests an update (e.g. via the `POST /api/currency/refresh/` API endpoint). This update is offloaded to the [background worker](../../start/processes.md#background-worker). If the background worker is not running, the update runs within the web request instead.

As exchange rate updates may run within a web request, the plugin should apply a timeout to any requests made to an external API.

### Updating Exchange Rates

The `update_exchange_rates` method is called with the base currency code, and a list of the currency codes which are supported by InvenTree:

::: plugin.base.integration.CurrencyExchangeMixin.CurrencyExchangeMixin.update_exchange_rates
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

The method must return a `dict` (exactly - subclasses of `dict` are rejected) which maps each currency code to its exchange rate. Each rate is the amount of that currency which is equivalent to *one* unit of the base currency. The rate for the base currency is always set to `1`, regardless of the value returned by the plugin.

When the update succeeds, *all* existing exchange rates are replaced by the returned rates - any supported currency which is not included in the returned data will no longer have an exchange rate.

!!! warning "Error Handling"
    If the method raises an exception, or returns an empty or invalid value, the error is logged and the existing exchange rates are kept.

### Builtin Plugin

The default builtin plugin for handling currency exchange rates is the `InvenTreeCurrencyExchange` class, which fetches exchange rate data from the [frankfurter](https://frankfurter.dev/) API.

::: plugin.builtin.integration.currency_exchange.InvenTreeCurrencyExchange
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### Sample Plugin

A simple example plugin, which returns randomly generated (fake) exchange rate data, is provided in the InvenTree source code:

::: plugin.samples.integration.sample_currency_exchange.SampleCurrencyExchangePlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
