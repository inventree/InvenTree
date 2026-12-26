---
title: InvenTree Currency Exchange
---

## InvenTree Currency Exchange

The **InvenTree Currency Exchange** plugin provides a default currency exchange rate provider for InvenTree.

The plugin pulls exchange rate information from the [frankfurter API](https://frankfurter.dev/), which provides exchange rates published by central banks and other official institutions.

### Activation

This plugin is a *mandatory* plugin, and is always enabled.

### Plugin Settings

| Setting | Description |
| --- | --- |
| Rate Provider | The central bank or institution which publishes the exchange rates (default: *European Central Bank*) |

Each provider publishes rates for a different set of currencies. The *European Central Bank* publishes rates for around 30 major currencies. Select the *Blend of all providers* option to combine rates from all providers, for the widest coverage of currencies - or select a specific provider (e.g. your country's central bank) if rates from an official source are required.

The list of providers is fetched from the frankfurter API when the setting is edited. If the API can not be reached, a list of common providers is offered instead.

If no rate is available for one of the configured [currencies](../../concepts/pricing.md#currency-support) from the selected provider, a warning is written to the [server log](../../start/manage.md#server-logs), and that currency is not updated.

## Usage

This plugin is the default currency exchange provider for InvenTree. It is used to convert between different currencies when displaying prices in the InvenTree user interface. An alternative currency exchange provider can be configured in the InvenTree settings, but this plugin is always available as a fallback option.
