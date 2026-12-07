---
title: Custom Barcodes
---

## Custom Barcode Functionality

With the provision of [internal](./internal.md) and [external](./external.md) barcode support, a lot of potential use-cases are already supported directly by InvenTree.

However, if further customization is required, or a bespoke barcode workflow which is not supported already, then this can easily be implemented using the [plugin system](../plugins/mixins/barcode.md).

A custom barcode plugin can be used to (for example) perform a particular action when a barcode is scanned.

### Scanning a Barcode

To scan (process) a barcode, send a `POST` request to the
`/api/barcode/` API endpoint with the barcode data in JSON format.

For example:

```http
POST /api/barcode/
Authorization: Token YOUR_API_TOKEN
Content-Type: application/json

{
    "barcode": "INV-SI522"
}
```

Replace `YOUR_API_TOKEN` with a valid API token and `INV-SI522`
with the barcode to be scanned.

The authenticated user must have the appropriate permissions
to access the associated item.

For more information about authentication, refer to the
[API documentation](../api/index.md).

### Barcode Scanning Priority

When a barcode is scanned (sent to the `/api/barcode/` endpoint), each available "plugin" is checked to see if it returns a valid result for the provided barcode data. The first plugin to return a result prevents any further plugins from being checked.

The barcode is tested as follows, in decreasing order of priority:

- [Internal Barcode Plugin](./internal.md)
- [External Barcode Plugin](./external.md)
- [Custom Barcode Plugins](../plugins/mixins/barcode.md)

!!! tip "Plugin Loading Order"
    The first custom plugin to return a result "wins". As the loading order of custom plugins is not defined (or configurable), take special care if you are running multiple plugins which support barcode actions.

## Builtin Supplier Barcode Plugins

InvenTree comes with a few builtin supplier plugins, which handle their respective barcode formats.

Scanning a supplier barcode for a supplied part will link to the corresponding supplier part if the [SKU](../report/model_context.md#supplier-part) from the barcode could be matched.

The following suppliers (and barcode formats) are currently supported:

- DigiKey (2D Data Matrix code)
- Mouser (2D Data Matrix code)
- LCSC (QR code)
- TME (QR code & 2D Data Matrix code)
