---
title: Custom Barcodes
---

## Custom Barcode Functionality

With the provision of [internal](./internal.md) and [external](./external.md) barcode support, a lot of potential use-cases are already supported directly by InvenTree.

However, if further customization is required, or a bespoke barcode workflow which is not supported already, then this can easily be implemented using the [plugin system](../plugins/mixins/barcode.md).

A custom barcode plugin can be used to (for example) perform a particular action when a barcode is scanned.

### Scanning a Barcode

To scan (process) a barcode, the barcode data is sent via a `POST` request to the `/api/barcode/` API endpoint.

### Barcode Scanning Priority

When a barcode is scanned (sent to the `/api/barcode/` endpoint), each active barcode plugin is checked to see if it returns a valid result for the provided barcode data. The first plugin to return a result prevents any further plugins from being checked.

Plugins are checked in order of their [barcode priority](../plugins/mixins/barcode.md#barcode-priority) (highest first). By default, barcodes are tested as follows, in decreasing order of priority:

- [Internal Barcode Plugin](./internal.md) - which also matches [external barcodes](./external.md) which have been linked to items in the database
- [Supplier Barcode Plugins](#builtin-supplier-barcode-plugins) and [Custom Barcode Plugins](../plugins/mixins/barcode.md)
- [Manufacturer Barcode Plugin](../plugins/builtin/barcode_manufacturer.md) (fallback)

!!! tip "Plugin Loading Order"
    The first plugin to return a result "wins". Plugins with equal priority are checked in the order in which they are loaded - set the `BARCODE_PRIORITY` attribute of a custom plugin to control the order in which it is checked, and take special care if you are running multiple plugins which support barcode actions.

## Builtin Supplier Barcode Plugins

InvenTree comes with a few builtin supplier plugins, which handle their respective barcode formats.

Scanning a supplier barcode for a supplied part will link to the corresponding supplier part if the [SKU](../report/model_context.md#supplier-part) from the barcode could be matched.

The following suppliers (and barcode formats) are currently supported:

- DigiKey (2D Data Matrix code)
- Mouser (2D Data Matrix code)
- LCSC (QR code)
- TME (QR code & 2D Data Matrix code)
