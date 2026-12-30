---
title: Supplier Data Mixin
---

## SupplierDataMixin

The `SupplierDataMixin` class enables plugins to update existing [supplier parts](../../purchasing/supplier.md#supplier-parts) with live data from a supplier: the quantity in stock, the lead time and the price breaks.

A user triggers an update from the supplier part detail page (see [update from supplier](../../purchasing/supplier.md#update-from-supplier)). The request to the supplier runs in the [background worker](../../start/processes.md#background-worker), so a slow supplier API does not hold up the user interface.

InvenTree does not update supplier parts automatically. A plugin which needs regular updates can run them itself (see [plugin-driven updates](#plugin-driven-updates)).

!!! info "Supplier Mixin"
    The `SupplierDataMixin` is separate from the [SupplierMixin](./supplier.md), which searches for and imports *new* parts from a supplier. A plugin can use either mixin, or both.

### Update Process

When an update is requested for a supplier part:

1. Each active plugin's `supports_supplier_part` method is called, to find the plugins which can provide data for the supplier part. The first plugin which supports it is used.
2. A background task calls the plugin's `fetch_supplier_data` method, which looks up the supplier part at the supplier. It returns a `SupplierPartData` object, or `None` if the supplier does not know the part.
3. The task passes the returned data to the plugin's `update_supplier_data` method, which checks the data and writes it to the supplier part.

A plugin must implement `supports_supplier_part` and `fetch_supplier_data`. The default `update_supplier_data` method is provided by the mixin: a plugin *can* override it, but is expected to return compatible `SupplierPartData` from `fetch_supplier_data` instead.

!!! warning "Keep supports_supplier_part quick"
    `supports_supplier_part` is called for every supplier data plugin each time a supplier part is displayed, to decide whether to offer the update. It should only check local information (such as the supplier company, or the plugin's settings), and must not contact the supplier.

!!! info "Multiple Plugins"
    If more than one active plugin supports a supplier part, the order in which plugins are checked is not defined, so it is not defined which plugin is used. Make sure that only one plugin supports any given supplier part, for example by limiting each plugin to a particular supplier company.

!!! info "Settings"
    The mixin does not add any settings to the plugin. A plugin which needs settings (e.g. API credentials, or which supplier [company](../../concepts/company.md) it supports) should also use the [SettingsMixin](./settings.md), and define its own.

### Supplier Part Data

The `fetch_supplier_data` method returns the data for one supplier part as a `SupplierPartData` object. Every value except `sku` is optional: a value which is not provided leaves the existing value unchanged.

| Field | Type | Description |
| --- | --- | --- |
| `sku` | `str` | The SKU the supplier returned data for. It must match the SKU of the supplier part (ignoring case). |
| `available` | `Decimal` | The quantity the supplier has in stock. |
| `lead_time_days` | `int` | The supplier [lead time](../../purchasing/supplier.md#supplier-part-lead-time), in days. `0` means the part is available immediately. |
| `price_breaks` | `list[PriceBreak]` | The supplier's [price breaks](../../purchasing/supplier.md#supplier-part-pricing). An empty list leaves the existing price breaks unchanged. |

Each `PriceBreak` has a `quantity` (a whole number of packs), a `price` (the price of a single pack) and a `currency` code.

The data classes are available to plugins as `supplier_data`:

```python
from plugin.mixins import SupplierDataMixin, supplier_data

data = supplier_data.SupplierPartData(
    sku='ABC-123',
    available=Decimal(500),
    lead_time_days=14,
    price_breaks=[
        supplier_data.PriceBreak(quantity=1, price=Decimal('1.25'), currency='USD'),
        supplier_data.PriceBreak(quantity=100, price=Decimal('0.95'), currency='USD'),
    ],
)
```

### Writing Data

The default `update_supplier_data` method writes the data as follows:

| Data | Effect on the supplier part |
| --- | --- |
| `available` | Sets the available quantity, and the time the availability was last updated |
| `lead_time_days` | Sets the lead time |
| `price_breaks` | Makes the supplier part's price breaks match the supplier's: price breaks at new quantities are added, changed prices are updated, and quantities the supplier no longer lists are deleted |

The supplier part is locked and read again before anything is written, so that changes made by other users while the data was being fetched are not overwritten. Every value is checked before anything is written, and all changes are made in a single database transaction: either all of the data is written, or none of it. The data is rejected if:

- The SKU does not match the supplier part
- The available quantity is negative, or not a number
- The lead time is negative, or not a whole number
- A price break quantity is less than 1, not a whole number, or repeated
- A price is negative, or not a number
- A currency is not one of the [currencies](../../concepts/pricing.md#currency-support) supported by the server

When data is rejected, a `SupplierDataError` is raised, and the reason is logged as a warning. A successful update is logged with the values which were written.

### Error Handling

The background task is recorded as failed if:

- The supplier does not know the part (`fetch_supplier_data` returns `None`)
- The data is rejected by `update_supplier_data`
- The plugin raises an exception

The user is told only that the update failed. Exception details are written to the [error log](../../settings/logs.md), and are not stored with the task, as they may contain information such as API credentials.

The task is not retried automatically, so that a failure does not cause repeated requests to the supplier. The user can trigger the update again.

### Rate Limits

Every update sends at least one request to the supplier, and any user with permission to change supplier parts can start an update. The `SupplierDataMixin` does not limit how often updates run.

A plugin which contacts a supplier API should make its requests with the [APICallMixin](./api.md), and declare the supplier's limits in [API_RATE_LIMITS](./api.md#rate-limits). A request over a limit raises an `ApiThrottledError` without contacting the supplier, so the update fails and the supplier's quota is not exceeded. The limits apply to all requests from the plugin, whether the update was started by a user or by the plugin itself.

### Plugin-Driven Updates

A plugin can update supplier parts itself, for example on a schedule using the [ScheduleMixin](./schedule.md).

### API

The update is available via the API at `/api/supplier/update/<pk>/`, where `<pk>` is the ID of the supplier part:

- **GET** reports whether the supplier part can be updated (`can_update`), and lists the plugins which support it. This requires permission to view supplier parts.
- **POST** starts the update in the background worker, and returns the details of the background task. This requires permission to change supplier parts.

### Supplier Data Methods

::: plugin.base.supplier.data.SupplierDataMixin
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members:
        - supports_supplier_part
        - fetch_supplier_data
        - update_supplier_data
      extra:
        show_sources: True

### Sample Plugin

A sample plugin is provided in the InvenTree code base. It does not contact a supplier: it returns random stock, lead time and price break data, after a short delay to simulate a slow supplier API. Its own `SUPPLIER` and `ALL_SUPPLIERS` settings select which supplier parts it supports.

::: plugin.samples.supplier.supplier_data_sample.SampleSupplierDataPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
